"""Only an exact read of a completed group error can retire the local round."""
import asyncio
from copy import deepcopy
from uuid import uuid4

import httpx
import pytest

from backend.snow_app.group_contracts import request_hash
from backend.snow_app.group_delivery import receipt
from backend.snow_app.group_routes import failure
from backend.snow_app.public_usage import group_usage
from tests.group_fixtures import Harness, IDS, envelope, events, output, utterance
from tests.test_group_extended_protocol import extended


PATH = "/public/v2/group/chat/stream"
REVIEW = {"X-Snow-Recovery-Only": "1", "X-Snow-Group-Terminal": "1"}


@pytest.mark.parametrize("v2", [False, True])
@pytest.mark.parametrize("meeting", [False, True])
@pytest.mark.parametrize("adapter,code,http_status", [
    ("on", "provider_unavailable", 503), ("off", "provider_request_failed", 502), ("off", "provider_timeout", 504),
])
def test_completed_failure_is_explicit_only_on_the_original_read_only_lookup(monkeypatch, v2, meeting, adapter, code, http_status):
    monkeypatch.setenv("PUBLIC_OPENAI_PARAMETER_ADAPTER", adapter)

    async def scenario():
        h = Harness()
        attempts = []

        async def unavailable(url, **kwargs):
            attempts.append(1)
            if http_status == 504:
                raise httpx.ReadTimeout("synthetic timeout")
            return httpx.Response(503, json={"error": "synthetic"}, request=httpx.Request("POST", url))

        h.provider.post = unavailable
        try:
            value = envelope(meeting)
            if v2:
                value["protocol"] = extended(h, "mentions")["protocol"]
            chat = value["chat"]
            first = await h.post(value)
            error = dict(events(first))["error"]
            assert error["code"] == code and "group_terminal" not in error
            key = "group-chat:" + chat["request_id"]
            lookup = (key, "synthetic-subject", request_hash(value))
            status, original = h.store.lookup_request(*lookup)
            assert status == "completed" and original["usage"]["provider_calls"] == 1
            read = deepcopy(value)
            del read["chat"]["credential"]
            # An old reader and an ordinary POST still see their original error.
            old = await h.post(read, recovery=True)
            repeated = await h.client.post(PATH, json=value, headers={"X-Snow-Group-Terminal": "1"})
            assert old.status_code == repeated.status_code == http_status
            assert "group_terminal" not in old.json()["detail"]
            assert old.json() == repeated.json()
            for _ in range(2):
                answer = await h.client.post(PATH, json=read, headers=REVIEW)
                assert answer.status_code == http_status
                assert answer.headers["cache-control"] == "no-store"
                detail = answer.json()["detail"]
                assert detail["group_terminal"] == {
                    "protocol": value["protocol"], "group_id": chat["group_id"],
                    "communication_channel": chat["communication_channel"],
                    "gathering_id": chat.get("gathering_id"),
                }
                assert detail["request_id"] == chat["request_id"] and detail["stage"] == "provider"
                assert detail["retryable"] is False and detail["code"] == code
                assert detail["usage"]["provider_calls"] == 1
                assert detail["usage"]["accounting_status"] == "unknown"
                assert detail["usage"]["kind"] == ("gathering" if meeting else "group_chat")
                if v2:
                    assert detail["usage"]["calls"] == original["usage"]["calls"]
            assert h.store.lookup_request(*lookup) == (status, original)
            changed = deepcopy(read)
            changed["chat"]["round_seq"] += 1
            for request, headers, expected in [
                (value, REVIEW, http_status),
                (read, {**REVIEW, "X-Test-Subject": "another-synthetic-subject"}, 409),
                (changed, REVIEW, 409),
            ]:
                result = await h.client.post(PATH, json=request, headers=headers)
                assert result.status_code == expected and "group_terminal" not in result.json()["detail"]
            assert len(attempts) == h.opened == 1
        finally:
            await h.close()

    asyncio.run(scenario())


def test_unsettled_missing_and_non_provider_receipts_never_offer_acknowledgement():
    async def scenario():
        h = Harness()
        try:
            for variant in ("database", "missing_usage", "empty_usage", "partial", "wrong_id"):
                read = envelope(False)
                chat = read["chat"]
                del chat["credential"]
                rid = chat["request_id"] = str(uuid4())
                lookup = ("group-chat:" + rid, "synthetic-subject", request_hash(read))
                missing = await h.client.post(PATH, json=read, headers=REVIEW)
                assert missing.status_code == 410 and "group_terminal" not in missing.json()["detail"]
                assert h.store.claim_request(*lookup)[0] == "claimed"
                pending = await h.client.post(PATH, json=read, headers=REVIEW)
                assert pending.status_code == 409 and "group_terminal" not in pending.json()["detail"]
                saved = (failure("public_database_unavailable", 503, request_id=rid) if variant == "database"
                         else failure("provider_unavailable", 503, "provider", rid))
                if variant != "missing_usage":
                    saved["usage"] = {"provider_calls": 0 if variant == "empty_usage" else 1,
                                      "accounting_status": "unknown"}
                if variant == "partial":
                    saved["disposition"] = "partial"
                if variant == "wrong_id":
                    saved["error"]["request_id"] = "mismatch"
                h.store.complete_request(lookup[0], saved)
                response = await h.client.post(PATH, json=read, headers=REVIEW)
                assert response.status_code == 503 and "group_terminal" not in response.json()["detail"]
            assert h.opened == 0
        finally:
            await h.close()

    asyncio.run(scenario())


def test_decline_inconsistent_journal_without_synthesizing_replacement_usage():
    async def scenario():
        h = Harness()
        try:
            for variant in ("index", "speaker", "status", "kind", "model", "provider", "tokens", "blocks"):
                read = extended(h, "mentions")
                chat = read["chat"]
                del chat["credential"]
                rid = chat["request_id"] = str(uuid4())
                lookup = ("group-chat:" + rid, "synthetic-subject", request_hash(read))
                call = {"call_index": 0, "purpose": "speaker", "character_id": chat["members"][0],
                        "accounting_status": "unknown", "input_tokens": None, "output_tokens": None, "total_tokens": None}
                usage = group_usage(receipt([call]), chat, "chat")
                saved = dict(failure("provider_unavailable", 503, "provider", rid), delivery_version=2, usage=usage)
                if variant == "index":
                    call["call_index"] = 1
                elif variant == "speaker":
                    call["character_id"] = "000000000099"
                elif variant == "status":
                    call["accounting_status"] = "confirmed"
                elif variant == "tokens":
                    usage["total_tokens"] = 9
                elif variant == "blocks":
                    saved["_group_blocks"] = [{"sequence": 0}]
                else:
                    usage[variant] = "unrelated"
                assert h.store.claim_request(*lookup)[0] == "claimed"
                h.store.complete_request(lookup[0], saved)
                response = await h.client.post(PATH, json=read, headers=REVIEW)
                assert response.status_code == 503 and "group_terminal" not in response.json()["detail"], variant
                assert h.store.lookup_request(*lookup) == ("completed", saved)
            assert not h.provider.calls and h.opened == 0
        finally:
            await h.close()

    asyncio.run(scenario())


def test_unfinished_and_partial_speaker_delivery_remain_normal_credential_free_replay():
    async def scenario():
        h = Harness([output(utterance()), httpx.ReadTimeout("synthetic timeout")])
        value = extended(h, "mentions")
        value["chat"].update(members=IDS[:2], mentions=IDS[:2], mention=IDS[0])
        read = deepcopy(value)
        del read["chat"]["credential"]
        h.provider.wait = asyncio.Event()
        task = asyncio.create_task(h.post(value))
        try:
            await asyncio.wait_for(h.provider.entered.wait(), 5)
            pending = dict(events(await h.client.post(PATH, json=read, headers=REVIEW)))["state"]
            assert pending["in_progress"] and "group_terminal" not in pending and not pending["utterances"]
            h.provider.wait.set()
            first = dict(events(await task))["state"]
            replay = dict(events(await h.client.post(PATH, json=read, headers=REVIEW)))["state"]
            assert replay["disposition"] == "partial" and replay["idempotent_replay"] and "group_terminal" not in replay
            assert first["utterances"] == replay["utterances"] and len(replay["utterances"]) == 1
            assert replay["usage"]["provider_calls"] == len(h.provider.calls) == 2 and h.opened == 1
        finally:
            h.provider.wait.set()
            await task
            await h.close()

    asyncio.run(scenario())


def test_failed_repair_keeps_both_confirmed_usage_rows(monkeypatch):
    monkeypatch.setenv("PUBLIC_OPENAI_PARAMETER_ADAPTER", "off")

    async def scenario():
        h = Harness(["{}"])
        post = h.provider.post
        attempts = []

        async def fail_repair(url, **kwargs):
            attempts.append(1)
            if len(attempts) == 1:
                return await post(url, **kwargs)
            return httpx.Response(503, json={"usage": {"prompt_tokens": 8, "completion_tokens": 1, "total_tokens": 9}},
                                  request=httpx.Request("POST", url))

        h.provider.post = fail_repair
        try:
            value = extended(h, "mentions")
            value["chat"].update(members=IDS[:2], mentions=IDS[:2], mention=IDS[0])
            error = dict(events(await h.post(value)))["error"]
            assert "group_terminal" not in error
            del value["chat"]["credential"]
            response = await h.client.post(PATH, json=value, headers=REVIEW)
            assert response.status_code == 502
            detail = response.json()["detail"]
            assert detail["group_terminal"]["group_id"] == value["chat"]["group_id"]
            usage = detail["usage"]
            assert usage == error["usage"] and usage["provider_calls"] == len(attempts) == 2
            assert [row["purpose"] for row in usage["calls"]] == ["speaker", "repair"]
            assert usage["total_tokens"] == 24 and usage["accounting_status"] == "confirmed"
            assert h.opened == 1
        finally:
            await h.close()

    asyncio.run(scenario())
