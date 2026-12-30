"""Cross-device letter authorization and rolling-window tests. Synthetic ASGI and PostgreSQL only."""

import asyncio
import os
from unittest.mock import patch
from uuid import uuid4

import pytest

from backend.snow_app.accounts.android_letters import PATH
from tests import test_accounts_sync_postgres as fixtures
from tests import test_device_letters as device
from tests.test_hosted_letters_postgres import exercise

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")
database, engine = fixtures.database, fixtures.engine
LOCAL = "phone-local-cost-1"


async def authorize(scene, *, local=True):
    headers = {key: value for key, value in scene.letters.items() if key != "X-Snow-Phone-Letters"}
    line = {key: scene.local[key] for key in ("credential", "provider", "model")}
    request = {
        **line,
        "model_session_id": str(uuid4()),
        "notice_version": LOCAL if local else "proactive-cost-3",
    }
    confirmation = {}
    if local:
        challenge = await scene.client.post(
            PATH + "/challenge",
            headers=headers,
            json={**line, "installation_id": request["model_session_id"]},
        )
        assert challenge.status_code == 200
        confirmation = {"local_nonce": challenge.json()["nonce"]}
    issued = await scene.client.post(
        "/public/v2/rendezvous/consent",
        headers=headers,
        json={**request, **confirmation, "accepted_cost_notice": True, "duration": "30d" if local else "7d"},
    )
    assert issued.status_code == 200
    return headers, {**scene.body(issued.json()), **request}


async def toggle(scene, enabled):
    result = await scene.client.post(
        "/public/v2/proactive/preference",
        headers=scene.headers,
        json={"channel": "letter", "enabled": enabled},
    )
    assert result.status_code == 200


def test_explicit_android_revoke_preserves_other_installations_and_the_original_receipt(engine):
    async def scenario(scene):
        ios = await scene.start()
        headers, body = await authorize(scene)
        first = await scene.client.post("/public/v2/letters", headers=headers, json=body)
        assert first.status_code == 200 and first.json()["status"] == "completed"
        assert scene.model.await_count == 1
        for _ in range(2):
            stop = await scene.client.post(
                PATH + "/revoke", headers=headers, json={"installation_id": body["model_session_id"]}
            )
            assert stop.status_code == 200 and stop.json() == {"enabled": False}
        recovered = await scene.client.post(
            "/public/v2/letters",
            headers={**headers, "X-Snow-Recovery-Only": "1"},
            json={**body, "credential": "", "consent_token": ""},
        )
        assert recovered.status_code == 200 and recovered.json()["idempotent_replay"]
        assert recovered.json()["message_id"] == first.json()["message_id"]
        scene.clock.pass_time(minutes=30)
        second = await scene.client.post(
            "/public/v2/letters",
            headers=headers,
            json={**body, "request_id": str(uuid4()), "character_id": scene.other},
        )
        assert second.status_code != 200
        assert scene.model.await_count == 1
        assert (await scene.post("send", scene.request(ios)))["delivered"]
        assert scene.model.await_count == 2

    exercise(engine, device.DeviceFixture, method=scenario)


@pytest.mark.parametrize("other", ["ios", "foreground", "legacy"])
def test_android_and_other_clients_share_one_locked_paid_slot(engine, other):
    async def scenario(scene):
        if other == "ios":
            ticket = await scene.start()
        elif other == "foreground":
            second_headers, second = await authorize(scene, local=False)
        else:
            ticket = await scene.approve()
        headers, body = await authorize(scene)
        original = scene.app.state.async_store.call
        barrier = asyncio.Barrier(2)

        async def together(operation, *args, **kwargs):
            if operation == "claim_letter":
                await asyncio.wait_for(barrier.wait(), 5)
            return await original(operation, *args, **kwargs)

        async def compete():
            if other == "ios":
                return await scene.post("send", scene.request(ticket))
            if other == "foreground":
                return await scene.client.post("/public/v2/letters", headers=second_headers, json=second)
            return await scene.send(scene.body(ticket))

        with patch.object(scene.app.state.async_store, "call", together):
            await asyncio.gather(
                scene.client.post("/public/v2/letters", headers=headers, json=body), compete()
            )
        assert scene.model.await_count == 1
        assert scene.store.letter_schedule(scene.subject)["remaining"] == 2

    exercise(engine, device.DeviceFixture, method=scenario)


async def revoke(scene, event):
    if event == "account_off_on":
        await toggle(scene, False)
        await toggle(scene, True)
    elif event == "account_model_back":
        scene.accounts.choose_model(scene.owner.account_id, "other")
        scene.accounts.choose_model(scene.owner.account_id, "synthetic")
    elif event == "close_reopen":
        scene.accounts.close(scene.owner.account_id)
        scene.accounts.reopen(scene.owner.account_id)
    elif event == "sign_out":
        scene.accounts.sign_out(scene.owner.account_id, scene.owner.session_id)
    elif event == "byok_revoke":
        result = await scene.client.post("/public/v1/byok/revoke", headers=scene.headers, json={})
        assert result.status_code == 200
    elif event == "off":
        await toggle(scene, False)
    else:
        raise AssertionError("unexpected event")


@pytest.mark.parametrize(
    "event", ["account_off_on", "account_model_back", "close_reopen", "sign_out", "off", "byok_revoke"]
)
def test_previous_android_authority_is_not_revived(engine, event):
    async def scenario(scene):
        headers, body = await authorize(scene)
        await revoke(scene, event)
        response = await scene.client.post("/public/v2/letters", headers=headers, json=body)
        assert scene.model.await_count == 0, (event, response.status_code, scene.model.await_count)
        assert not scene.query("SELECT 1 FROM public_proactive_attempt")

    exercise(engine, device.DeviceFixture, method=scenario)


@pytest.mark.parametrize("event", ["sign_out", "off", "byok_revoke"])
def test_android_authority_is_rechecked_at_claim(engine, event):
    async def scenario(scene):
        headers, body = await authorize(scene)
        original = scene.app.state.async_store.call
        paused, resume = asyncio.Event(), asyncio.Event()

        async def delay(name, *args, **kwargs):
            if name == "claim_letter":
                paused.set()
                await asyncio.wait_for(resume.wait(), 3)
            return await original(name, *args, **kwargs)

        with patch.object(scene.app.state.async_store, "call", side_effect=delay):
            sending = asyncio.create_task(scene.client.post("/public/v2/letters", headers=headers, json=body))
            await asyncio.wait_for(paused.wait(), 3)
            await revoke(scene, event)
            resume.set()
            response = await sending
        assert scene.model.await_count == 0, (event, response.status_code, scene.model.await_count)
        assert not scene.query("SELECT 1 FROM public_proactive_attempt")

    exercise(engine, device.DeviceFixture, method=scenario)
