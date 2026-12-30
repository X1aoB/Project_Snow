"""Round receipts and one atomic adoption, through synthetic BYOK and enrollment endpoints."""
from __future__ import annotations

from contextlib import contextmanager
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.snow_app.public_store import PublicStore
from backend.snow_app.voice_draw import routes
from tests.test_account_routes import Site, settings_for
from tests.test_voice_draw import (FakeBailian, KEY, NO_GAME_OWNER as SECOND, OPEN as FIRST,
                                   build_library, code, credential)
from tests.test_voice_draw import make_site, vendor  # noqa: F401

COLLECTION = routes.PREFIX + "/collection"
DRAW = routes.PREFIX + "/draw"
SESSION = "X-Snow-Record-Session"


@contextmanager
def hosted(tmp_path, engine=None):
    settings = settings_for(tmp_path, voice_draw_v1=True, voice_library_root=build_library(tmp_path / "library"),
                            enabled_providers=("dashscope",), **({"database_url": "", "auto_create_schema": False}
                                                                 if engine is not None else {}))
    site = Site(settings, PublicStore("", engine=engine) if engine is not None else None)
    fake = FakeBailian()
    site.app.state.voice_sockets = fake.socket
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake))

    async def connected():
        return client

    site.app.state.provider_http._for_current_loop = connected
    with TestClient(site.app):
        browser = site.browser()
        browser.sign_in()
        session = browser.get()["session_id"]
        account = site.accounts.resolve(browser.cookie("snow_session_dev")).account_id
        view = site.accounts.put_voice(account, api_key=KEY, lifetime_ms=3600000)
        browser.client.headers[SESSION] = session
        yield browser, account, view["credential"], fake


@pytest.fixture
def shelf(tmp_path):
    with hosted(tmp_path) as data:
        yield data


def add(browser, line, batch, person, **changes):
    drawn = browser.post(DRAW, credential=line, round_id=batch, character_id=person)
    card = dict(voice=drawn["voice_id"], state=drawn["state"], clip=drawn["clip"], round_id=batch, at=100)
    entry = dict(round_id=batch, hand=[card], paused=True)
    revision = browser.get(COLLECTION)["collection"]["revision"]
    view = browser.post(COLLECTION, action="save", credential=line, revision=revision, character_id=person,
                        entry={**entry, **changes})["collection"]
    assert view["voices"][person]["hand"][0]["round_id"] == batch
    return dict(character_id=person, voice_id=card["voice"])


def test_one_atomic_adoption_preserves_prior_choices_and_automatic_setting(shelf, caplog):
    browser, account, line, fake = shelf
    store = browser.site.accounts
    automatic = store.set_voice_setting(account, False, 0)
    old = browser.post(DRAW, credential=line, character_id=SECOND)
    batch = str(uuid4())
    a = add(browser, line, batch, FIRST)
    b = add(browser, line, batch, SECOND, kept=old["voice_id"], kept_clip=old["clip"], paused=False)
    before = browser.get(COLLECTION)["collection"]
    assert before["revision"] == 2
    change = dict(action="adopt", credential=line, revision=2, round_id=batch)
    approved = {**b, "previous": old["voice_id"]}
    calls = fake.calls.copy()
    for wrong in ([a, b], [a, a], [a, {**b, "previous": b["voice_id"]}]):
        assert browser.post(COLLECTION, 409, **change, choices=wrong) == "voice_conflict"
        assert browser.get(COLLECTION)["collection"] == before
    assert browser.post(COLLECTION, 403, **change, choices=[{**a, "voice_id": b["voice_id"]}]) == "voice_not_yours"
    assert browser.post(COLLECTION, 409, **{**change, "round_id": str(uuid4())}, choices=[a]) == "voice_conflict"
    result = browser.post(COLLECTION, **change, choices=[a, approved])["collection"]
    assert result["revision"] == 3
    first, second = result["voices"][FIRST], result["voices"][SECOND]
    assert first["kept"] == a["voice_id"] and not first["hand"] and not first["paused"]
    assert second["kept"] == b["voice_id"] and not second["paused"]
    restored, = second["hand"]
    assert restored["voice"] == old["voice_id"] and restored["saved"] and restored["state"] == "ready"
    assert restored["clip"] == old["clip"]
    # The POST reply was lost. A replay is refused, and the read-only refresh shows the completed batch.
    assert browser.post(COLLECTION, 409, **change, choices=[a, approved]) == "voice_conflict"
    assert browser.get(COLLECTION)["collection"] == result
    # The existing single-character picker can restore the former voice after adoption.
    restored = browser.post(COLLECTION, action="save", credential=line, revision=3, character_id=SECOND,
                            entry=dict(kept=old["voice_id"], kept_clip=old["clip"],
                                       hand=[dict(voice=b["voice_id"], state="ready", clip=second["kept_clip"],
                                                  saved=True, at=123)]))["collection"]
    assert restored["voices"][SECOND]["kept"] == old["voice_id"]
    assert store.voice_setting(account) == automatic
    assert fake.calls == calls and not fake.runs
    with store._begin() as db:
        cached = str(db.execute(text("SELECT * FROM public_request_cache")).all())
        sealed = str(db.execute(text("SELECT data_cipher FROM acct_voice")).all())
    for private in (line, KEY, batch, old["voice_id"], a["voice_id"], b["voice_id"]):
        assert private not in cached + sealed + caplog.text


def test_adoption_uses_only_ready_verified_members_and_can_apply_a_subset(shelf):
    browser, account, line, fake = shelf
    batch = str(uuid4())
    a = add(browser, line, batch, FIRST)
    fake.query_unavailable = True
    b = add(browser, line, batch, SECOND)
    data = dict(action="adopt", credential=line, round_id=batch, revision=2)
    assert browser.post(COLLECTION, 409, **data, choices=[a, b]) == "voice_conflict"
    view = browser.post(COLLECTION, **data, choices=[a])["collection"]
    assert view["voices"][FIRST]["kept"] == a["voice_id"]
    entry = view["voices"][SECOND]
    assert not entry["kept"] and entry["hand"][0]["state"] == "reviewing"
    # A stale or malformed client declaring success cannot replace the provider's reply.
    entry["hand"][0]["state"] = "ready"
    browser.post(COLLECTION, action="save", credential=line, character_id=SECOND, revision=3, entry=entry)
    data.update(revision=4, choices=[b])
    assert browser.post(COLLECTION, 409, **data) == "voice_conflict"
    fake.query_unavailable = False
    assert browser.post(routes.PREFIX + "/state", credential=line, round_id=batch, **b)["state"] == "ready"
    assert browser.post(COLLECTION, **data)["collection"]["voices"][SECOND]["kept"] == b["voice_id"]
    assert fake.made == 2 and not fake.runs


def test_stale_session_foreign_line_and_pending_selections_are_ineligible(shelf):
    browser, account, line, fake = shelf
    other = browser.site.browser()
    other.sign_in("other@example.test")
    stale = {SESSION: other.get()["session_id"]}
    batch = str(uuid4())
    body = dict(credential=line, round_id=batch, character_id=FIRST)
    assert browser.post(DRAW, 409, headers=stale, **body) == "voice_conflict"
    assert other.post(DRAW, 401, headers=stale, **body) == "line_expired"
    assert not fake.calls
    a = add(browser, line, batch, FIRST, pending=True)
    change = dict(action="adopt", credential=line, round_id=batch, revision=1, choices=[a])
    assert browser.post(COLLECTION, 409, **change) == "voice_conflict"
    assert browser.post(COLLECTION, 409, action="save", credential=line, character_id=FIRST,
                        revision=1, entry={"pending": True, "round_id": str(uuid4())}) == "voice_conflict"
    assert browser.post(COLLECTION, 409, headers=stale, **change) == "voice_conflict"
    assert other.post(COLLECTION, 401, headers=stale, **change) == "line_expired"
    assert browser.client.get(COLLECTION, headers=stale).status_code == 409
    assert not browser.get(COLLECTION)["collection"]["voices"][FIRST]["kept"]
    del browser.client.headers[SESSION]
    assert browser.post(COLLECTION, 409, **change) == "voice_conflict"
    assert browser.post(DRAW, 409, **body) == "voice_conflict"
    assert fake.made == 1


def test_guest_replay_of_a_lost_draw_never_contacts_vendor_twice(make_site, vendor):
    browser = make_site()
    line = credential(browser)
    body = dict(credential=line, character_id=FIRST, round_id=str(uuid4()))
    assert browser.post(DRAW, json=body).status_code == 200
    duplicate = browser.post(DRAW, json={**body, "skip": ["a2"]})
    assert duplicate.status_code == 409 and code(duplicate) == "voice_receipt_unknown"
    assert vendor.made == 1 and not vendor.runs
    body.update(round_id=str(uuid4()))
    vendor.answer = httpx.Response(503, json={"code": "NoReceipt"})
    assert browser.post(DRAW, json=body).status_code == 502
    vendor.answer = None
    assert code(browser.post(DRAW, json=body)) == "voice_receipt_unknown"
    assert vendor.made == 1
    # Read-only reconciliation is still possible. The service never retries automatically.
    assert len(browser.post(routes.PREFIX + "/mine", json={"credential": line}).json()["voices"]) == 1
