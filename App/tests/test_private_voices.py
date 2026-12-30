"""An imported administrator collection stays private even with public speech features switched off."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from uuid import uuid4

from fastapi import Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from backend.snow_app.accounts.store import AccountError
from backend.snow_app.public_main import create_app
from backend.snow_app.voice_draw.private import PREFIX, SAMPLE
from backend.snow_app.voice_marks import mark
from tests.test_account_routes import Site, settings_for
from tests.test_public_api import _settings
from tests.test_voice_draw import FakeBailian, KEY, MODEL

FIRST, SECOND = "a" * 12, "b" * 12
A, B, C = ("v" + s * 32 for s in "abc")
SECRET_PREFIX = MODEL + "-fixture-"
ADMIN = "fixture-owner@example.test"
OTHER = "fixture-member@example.test"


def put_shelf(store, uid, first=FIRST, second=SECOND):
    now = store.now_ms()
    line = str(uuid4())
    voices = {first: dict(kept=A, paused=False, pending=False, hand=[dict(voice=B, state="ready", at=now)]),
              second: dict(kept=C, paused=False, pending=False, hand=[])}
    catalog = {alias: dict(voice=SECRET_PREFIX + alias, character=character, source=source)
               for alias, character, source in [(A, first, "selected"), (B, first, "variant"), (C, second, "selected")]}
    data = dict(api_key=KEY, voices=voices, private_import=dict(schema=1, model=MODEL, catalog=catalog,
                origin="https://fixture-only.cn-beijing.maas.aliyuncs.com"))
    with store._begin() as db:
        cipher = store.keys.seal("voice", uid + ":" + line, json.dumps(data).encode())
        db.execute(text("INSERT INTO acct_voice (account_id, voice_line_id, linked_line, data_cipher, key_id,"
                        "revision, expires_ms) VALUES (:a,:v,'',:c,:k,0,:t)"),
                   dict(a=uid, v=line, c=cipher, k=store.keys.current, t=now + 86400000))


@pytest.fixture
def private(tmp_path):
    settings = settings_for(tmp_path, voice_draw_v1=False)
    site = Site(settings)
    vendor = FakeBailian()
    site.app.state.voice_sockets = vendor.socket

    def reply(request: Request):
        rid = str(uuid4())
        blocks = [{"type": "speech", "text": "今天有空吗？"}]
        return {"proof": mark(settings, request.state.subject_hash, FIRST, rid, blocks), "request_id": rid,
                "text": blocks[0]["text"]}

    site.app.router.routes.insert(0, APIRoute("/public/v2/test-line", reply, methods=["POST"]))
    with TestClient(site.app):
        owner, user = site.browser(), site.browser()
        owner.sign_in(ADMIN)
        user.sign_in(OTHER)
        store = site.accounts
        store.appoint(ADMIN)
        with store._begin() as db:
            uid = store._identity(db, "email", ADMIN)["account_id"]
        put_shelf(store, uid)
        yield owner, user, store, uid, vendor


def choice(view, alias=A):
    return dict(credential=view["credential"], revision=view["revision"], character_id=FIRST, voice_id=alias)


def test_only_admin_receives_local_aliases_and_can_select(private, caplog):
    owner, user, store, uid, vendor = private
    assert "private_voice" not in user.get()
    assert "voice_draw" not in owner.get("/public/v1/config")
    view = owner.get()["private_voice"]
    assert view["voices"][FIRST]["choices"] == [{"voice": A, "source": "selected"}, {"voice": B, "source": "variant"}]
    for raw in (KEY, SECRET_PREFIX, "fixture-only", "private_import", "api_key"):
        assert raw not in json.dumps(view) and raw not in caplog.text
    assert store.voice(uid) is None
    for method, args in [(store.voice_key, (uid, view["credential"])),
                         (store.change_voice, (uid, view["credential"], 0, FIRST, None))]:
        with pytest.raises(AccountError):
            method(*args)
    with pytest.raises(AccountError):
        store.put_voice(uid, api_key=KEY, lifetime_ms=1000)
    assert user.post(PREFIX + "/select", 404, **choice(view, B)) == "voice_unavailable"
    assert owner.post(PREFIX + "/select", 409, **choice(view, C)) == "voice_not_kept"
    updated = owner.post(PREFIX + "/select", **choice(view, B))["collection"]
    assert updated["revision"] == 1 and updated["voices"][FIRST]["kept"] == B
    assert {item["voice"] for item in updated["voices"][FIRST]["choices"]} == {A, B}
    assert owner.post(PREFIX + "/select", 409, **choice(view)) == "voice_conflict"
    assert owner.get()["private_voice"] == updated and not vendor.calls
    store.appoint(OTHER)
    assert "private_voice" not in owner.get() and "private_voice" not in user.get()
    assert owner.post(PREFIX + "/preview", 404, **choice(updated), accepted_cost=True) == "voice_unavailable"
    assert not vendor.calls


def test_pinned_and_current_voices_are_protected_and_removals_are_reversible(private):
    owner, user, store, uid, vendor = private
    view = owner.get()["private_voice"]
    route = PREFIX + "/manage"
    assert user.post(route, 404, **choice(view, B), action="save") == "voice_unavailable"
    assert owner.post(route, 409, **choice(view, A), action="remove") == "voice_not_kept"
    pinned = owner.post(route, **choice(view, B), action="save")["collection"]
    assert pinned["voices"][FIRST]["choices"][1]["saved"] is True
    assert owner.post(route, 409, **choice(pinned, B), action="remove") == "voice_not_kept"
    assert owner.post(route, 409, **choice(view, B), action="unpin") == "voice_conflict"
    unpinned = owner.post(route, **choice(pinned, B), action="unpin")["collection"]
    hidden = owner.post(route, **choice(unpinned, B), action="remove")["collection"]
    assert [r["voice"] for r in hidden["voices"][FIRST]["choices"]] == [A]
    assert hidden["voices"][FIRST]["removed"] == [{"voice": B, "source": "variant"}]
    assert owner.get()["private_voice"] == hidden
    assert owner.post(PREFIX + "/preview", 409, **choice(hidden, B), accepted_cost=True) == "voice_not_kept"
    assert owner.post(PREFIX + "/select", 409, **choice(hidden, B)) == "voice_not_kept"
    restored = owner.post(route, **choice(hidden, B), action="restore")["collection"]
    assert restored["voices"] == view["voices"] and restored["expires_ms"] == view["expires_ms"]
    assert SECRET_PREFIX not in json.dumps(hidden) and not vendor.calls
    for index in (0, 1):
        result = owner.client.post(PREFIX + "/preview", headers={"Origin": owner.origin},
                                   json={**choice(restored, B), "line": index, "accepted_cost": True})
        assert result.status_code == 200 and int(result.headers["X-Snow-Voice-Characters"]) > 0
        assert int(result.headers["X-Snow-Voice-Estimated-Characters"]) > int(result.headers["X-Snow-Voice-Characters"])
    assert len(vendor.calls) == 2 and vendor.calls[0] != vendor.calls[1]


def test_proof_cost_opt_in_and_cipher_expiry(private, caplog):
    owner, user, store, uid, vendor = private
    view = owner.get()["private_voice"]
    marked = owner.post("/public/v2/test-line")
    assert marked["proof"] and not user.post("/public/v2/test-line")["proof"]
    assert user.post(PREFIX + "/speak", 404, **choice(view), **marked, accepted_cost=True) == "voice_unavailable"
    assert owner.post(PREFIX + "/speak", 403, **choice(view), **marked, accepted_cost=False) == "agreement_required"
    assert owner.post(PREFIX + "/speak", 409, **choice(view, B), **marked, accepted_cost=True) == "voice_not_kept"
    assert owner.post(PREFIX + "/speak", 403, **choice(view), **{**marked, "text": "改写"}, accepted_cost=True) == "line_not_hers"
    assert not vendor.calls
    for path, body in [("/preview", choice(view, B)), ("/speak", {**choice(view), **marked})]:
        reply = owner.client.post(PREFIX + path, json={**body, "accepted_cost": True}, headers={"Origin": owner.origin})
        assert reply.status_code == 200 and reply.content.startswith(b"RIFF")
        assert "no-store" in reply.headers["Cache-Control"]
    assert vendor.calls == [("speak", SECRET_PREFIX + B, SAMPLE), ("speak", SECRET_PREFIX + A, marked["text"])]
    assert SECRET_PREFIX not in caplog.text and KEY not in caplog.text and marked["text"] not in caplog.text
    with store._begin() as db:
        db.execute(text("UPDATE acct_voice SET expires_ms=:t WHERE account_id=:a"), dict(t=store.now_ms()-1, a=uid))
    assert "private_voice" not in owner.get()
    assert owner.post(PREFIX + "/preview", 401, **choice(view), accepted_cost=True) == "line_expired"
    assert len(vendor.calls) == 2


def test_public_entry_point_and_container_exclude_private_audio():
    origin = "https://product.example.test"
    app = create_app(replace(_settings(), public_origin=origin, development_origins=(), allow_insecure_dev=False))
    with TestClient(app, base_url=origin) as client:
        home = client.get("/")
        assert home.status_code == 200 and "/local/voice/ui.mjs" not in home.text
        for path in ("status", "ui.mjs"):
            assert client.get("/local/voice/" + path).status_code == 404
        render = client.post("/local/voice/render", headers={"Origin": origin}, json={})
        assert 400 <= render.status_code < 500 and render.headers.get("content-type") != "audio/wav"
    app_root = Path(__file__).resolve().parents[1]
    assert "/scripts/local_communicator_voice/" in (app_root / ".dockerignore").read_text(encoding="utf8").splitlines()
    assert "local_communicator_voice" not in (app_root / "ops/candidate-flags/2.0.0.env").read_text(encoding="utf8")
