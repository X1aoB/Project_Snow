"""A closed personal feed permits authenticated, cost-only reconciliation, even after an outage."""
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.snow_app.heim_circle import PREFIX
from backend.snow_app.heim_circle.contracts import Receipt
from backend.snow_app.heim_circle.store import Feed, transact
from backend.snow_app.public_main import create_app
from backend.snow_app.public_store import PublicStore, PublicStoreUnavailable
from tests.test_account_routes import Site, settings_for
from tests.test_accounts_store import sign_up


def exercise(tmp_path, engine=None, *, before_migration=False):
    settings = settings_for(tmp_path, cloud_records_v1=False, heim_circle_v1=False, enabled_providers=(),
                            **({"auto_create_schema": False, "database_url": ""} if engine is not None else {}))
    site = Site(settings, PublicStore("", engine=engine) if engine is not None else None)
    with TestClient(site.app) as client:
        proof = sign_up(site.accounts)
        owner = site.accounts.resolve(proof.token)
        headers = {"Origin": "http://testserver", "X-Snow-Record-Session": proof.session_id}
        body = {"request_id": str(uuid4())}
        path = PREFIX + "/receipt"
        assert not client.get("/public/v1/config").json()["heim_circle"]["enabled"]
        assert client.post(path, headers=headers, json=body).status_code == 401
        client.cookies.set(site.app.state.account_gate.cookie, proof.token)
        actions = {route.path for route in site.app.routes if route.path.startswith(PREFIX + "/")}
        assert actions == {path}
        missing = client.post(path, headers=headers, json=body)
        assert missing.status_code == 404 and missing.json()["detail"]["code"] == "heim_receipt_missing"
        if before_migration:
            return

        # Simulate a 0022 receipt from before character attribution existed.
        def remember(feed, payload, status):
            feed.remember(payload, "generate", status, post_id=str(uuid4()), usage={"provider_calls": 1})

        transact(site.accounts, owner, remember, Receipt(**body), "completed")
        with patch.object(Feed, "request", side_effect=PublicStoreUnavailable("interrupted")):
            assert client.post(path, headers=headers, json=body).status_code == 503
        with (patch.object(Feed, "tree", side_effect=AssertionError("read a post")),
              patch.object(Feed, "result", side_effect=AssertionError("counted notifications")),
              patch("backend.snow_app.heim_circle.routes.contribute") as model):
            for extra in ({}, {"X-Snow-Recovery-Only": "1"}):
                result = client.post(path, headers={**headers, **extra}, json=body)
                assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
                assert result.json() == dict(**body, started_ms=site.accounts.now_ms(), character_id="",
                                             status="completed", terminal_error="", idempotent_replay=True,
                                             usage={"provider_calls": 1})
            pending = {"request_id": str(uuid4())}
            transact(site.accounts, owner, remember, Receipt(**pending), "pending")
            assert client.post(path, headers=headers, json=pending).json()["status"] == "pending"
            site.clock.pass_time(minutes=4)
            assert client.post(path, headers=headers, json=pending).json()["status"] == "uncertain"
            model.assert_not_awaited()

        other = sign_up(site.accounts, "second@example.test")
        client.cookies.set(site.app.state.account_gate.cookie, other.token)
        assert client.post(path, headers=headers, json=body).status_code == 409
        headers["X-Snow-Record-Session"] = other.session_id
        assert client.post(path, headers=headers, json=body).status_code == 404
        assert client.post(path, headers=headers, json={**body, "account_id": owner.account_id}).status_code == 422


def test_receipts_only_while_account_service_is_available(tmp_path):
    exercise(tmp_path)
    app = create_app(settings_for(tmp_path, cloud_records_v1=False, accounts_v1=False, heim_circle_v1=False))
    with TestClient(app):
        assert not any(route.path.startswith(PREFIX + "/") for route in app.routes)
