"""No real environment, credentials, TLS or model access."""

import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from scripts.paid_probe_budget import BudgetBlocked, PaidProbeBudget
from scripts.verify_210_models import LINES, Guard, credential, metrics, probe


def mock_guard(tmp_path, answer):
    ledger = PaidProbeBudget(tmp_path / "test.json")
    line = LINES["ds"]
    guard = Guard(
        line=line,
        case="fixture",
        request_id="test",
        expected="",
        ledger=ledger,
        transport=httpx.MockTransport(answer),
        secret="fixture-only",
    )
    body = {
        "model": line.model,
        "max_tokens": 120,
        "thinking": {"type": "disabled"},
        "messages": [{"role": "system", "content": "fixture"}, {"role": "user", "content": "fixture"}],
    }
    return guard, line.host + "/chat/completions", body


@pytest.mark.parametrize("wrong", ["host", "model", "thinking", "limit", "stream", "photo"])
def test_projection_stops_before_reservation(tmp_path, wrong):
    guard, url, body = mock_guard(tmp_path, lambda req: pytest.fail("mock should not run"))
    if wrong == "host":
        url = "https://relay.invalid/chat/completions"
    if wrong == "model":
        body["model"] = "different"
    if wrong == "thinking":
        body.pop("thinking")
    if wrong == "stream":
        body["stream"] = True
    if wrong == "limit":
        body["max_tokens"] = 9000
    if wrong == "photo":
        body["messages"][-1]["content"] = []
    with pytest.raises(ValueError):
        guard.post(url, json=body)
    assert not guard.ledger.read()["calls"]


def test_exclusively_owned_transport_and_exact_charge(tmp_path):
    seen = []

    def answer(req):
        seen.append(req)
        return httpx.Response(200, json={"usage": {"prompt_tokens": 4, "completion_tokens": 3}})

    guard, url, body = mock_guard(tmp_path, answer)
    guard.post(url, json=body, headers={"Authorization": "Bearer do-not-forward", "X-Other": "ignored"})
    with pytest.raises(httpx.ReadError):
        guard.post(url, json=body)
    assert len(seen) == 1 and seen[0].headers["Authorization"] == "Bearer fixture-only"
    assert "X-Other" not in seen[0].headers
    (entry,) = guard.ledger.read()["calls"]
    assert entry["status"] == "confirmed" and entry["completion_tokens"] == 3
    assert "fixture-only" not in json.dumps(entry) and "fixture-only" not in str(guard.stats)


@pytest.mark.parametrize("status", [302, 401, 200, None])
def test_unknown_outcome_cannot_redirect_or_retry(tmp_path, status):
    seen = []

    def answer(req):
        seen.append(req)
        if status is None:
            raise httpx.ReadTimeout("do not disclose")
        return httpx.Response(
            status, headers={"Location": "https://other.invalid"}, json={"error": "untrusted"}
        )

    guard, url, body = mock_guard(tmp_path, answer)
    with pytest.raises(httpx.ReadError):
        guard.post(url, json=body)
    assert len(seen) == 1
    assert all(text not in str(guard.stats) for text in ("do not disclose", "untrusted", "other.invalid"))
    with pytest.raises(BudgetBlocked, match="unresolved"):
        guard.ledger.reserve(case="different", request_id="req", prompt_bound=15, output_bound=10)


def test_configuration_must_match_one_official_line(tmp_path):
    config = tmp_path / "fixture"
    config.write_text("EVIDENCE_REVIEW_BASE_URL=https://example.invalid\n", encoding="utf-8")
    with pytest.raises(ValueError, match="origin"):
        credential(config, LINES["qwen"])


def test_ci_refuses_execution():
    # The CLI disables logging process-wide, even on rejection. Keep that privacy
    # guard in its own interpreter so later tests can still capture public logs.
    script = Path(__file__).resolve().parents[1] / "scripts" / "verify_210_models.py"
    env = {"CI": "true"}
    if os.name == "nt":
        env["SystemRoot"] = os.environ["SystemRoot"]
    result = subprocess.run(
        [sys.executable, "-I", str(script), "--execute", "--line", "ds", "--case", "vision"],
        env=env,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 2
    assert b"paid probes are not available in CI" in result.stderr


def test_pattern_flags_do_not_store_text():
    result = metrics(
        [{"type": "message", "text": "这话我收下了。"}, {"type": "message", "text": "synthetic-private"}]
    )
    assert result["stock_cue"] and "synthetic-private" not in json.dumps(result)


@pytest.mark.parametrize("mode", ["vision", "face", "group", "gathering"])
def test_offline_manual_probe_can_recover_without_a_second_dispatch(mode):
    result = probe(LINES["ds"], mode, "ds-210-" + mode, None, None)
    assert result["dispatches"] == 1 and not result["blocked"] and result["recovered"]
    assert result["digits_exact"] and result["done"]
    if mode in {"group", "gathering"}:
        assert result["image_count"] == 1 and result["paid_calls"] == 2
        assert result["reply"]["dispatches"] == 1 and not result["reply"]["blocked"]
