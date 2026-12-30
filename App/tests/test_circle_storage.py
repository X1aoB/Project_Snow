"""Storage model checks. The optional end-to-end check creates its own isolated cluster."""
import json
import os
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.heim_circle.sealing import unseal
from scripts import measure_circle_storage as sizing


def test_check_rejects_a_different_cluster_before_use(tmp_path, monkeypatch):
    monkeypatch.setattr(sizing, "APP", tmp_path)
    root = tmp_path / "runtime" / "circle-storage-synthetic"
    root.mkdir(parents=True)
    data = root / "cluster"
    marker = root / "cluster-owner.json"
    proof = {"app": str(tmp_path), "data": str(data), "tool_root": str(tmp_path),
             "host": "127.0.0.1", "port": sizing.PORT}
    marker.write_text(json.dumps(proof), encoding="utf-8")
    expected = [str(data), "127.0.0.1", sizing.PORT, sizing.USER, "postgres", "off"]
    sizing._check_isolated(root, tmp_path, expected)
    for i, bad in enumerate((str(tmp_path), "elsewhere.invalid", 5432, "other", "unrelated", "on")):
        altered = expected.copy()
        altered[i] = bad
        with pytest.raises(RuntimeError):
            sizing._check_isolated(root, tmp_path, altered)
    marker.write_text(json.dumps({**proof, "app": "unowned"}), encoding="utf-8")
    with pytest.raises(RuntimeError):
        sizing._check_isolated(root, tmp_path, expected)
    with pytest.raises(ValueError):
        sizing.run(tmp_path, 15)
    with pytest.raises(ValueError), sizing.local_cluster(tmp_path):
        pytest.fail("must not start from a directory without the approved tool")


@pytest.mark.parametrize(("profile", "responses", "manual", "saved", "likes"), [
    ("reader", 0, 0, 0, 1290), ("weekly", 51, 35, 5, 1401),
    ("active", 219, 150, 30, 1809), ("saved", 0, 0, 180, 1290),
])
def test_monthly_rows_and_sealed_interactions_have_the_declared_shape(
        profile, responses, manual, saved, likes):
    keys = KeyRing({"synthetic": b"S" * 32})
    session = SimpleNamespace(account_id=str(uuid4()))
    timeline = sizing.Timeline(keys, session, profile)
    rows = defaultdict(list)
    for day in range(30):
        timeline.day(day, rows)
    calls = 480 + responses
    assert len(rows["auto_call"]) == calls
    assert len(rows["auto_post"]) == 180
    assert len(rows["favorite"]) == saved
    assert sum(r["player"] for r in rows["auto_call"]) == responses
    assert len(rows["entry"]) == len(rows["request"]) == calls + manual
    assert len(rows["notice"]) == responses + manual
    assert timeline.likes == likes and timeline.like_bytes > 0
    entries = {r["entry_id"]: unseal(keys, "entry", r) for r in rows["entry"]}
    assert sum(len(item["likes"]) for item in entries.values()) == timeline.likes
    assert not any(sizing.prose(5) in str(row) for row in rows["entry"])
    notices = Counter(unseal(keys, "notice", r)["kind"] for r in rows["notice"])
    assert notices["like"] == manual
    assert notices["reply"] + notices["comment"] == responses
    for row in rows["request"]:
        item = unseal(keys, "request", row)
        if row["operation"] == "generate":
            assert item["automatic"] and item["usage"]["provider_calls"] == 1
            assert item["post_id"] in entries
        else:
            assert not entries[item["entry_id"]]["character_id"]


def test_relation_delta_excludes_empty_overhead_and_does_not_add_row_bytes_twice():
    before = {"a": dict(rows=0, row_bytes=0, table_bytes=0, index_bytes=8192, total_bytes=8192)}
    after = {"a": dict(rows=1, row_bytes=1024, table_bytes=8192, index_bytes=16384, total_bytes=24576)}
    result = sizing.delta(before, after, 2, 60)
    assert result["bytes_per_account"] == 8192 and result["bytes_per_account_month"] == 4096
    assert result["total"]["total_bytes"] == 16384 and result["total"]["row_bytes"] == 1024


@pytest.mark.skipif(not os.environ.get("SNOW_CIRCLE_STORAGE_PG_BIN"),
                    reason="explicit local test bin required")
def test_storage_on_a_fresh_local_cluster():
    report = sizing.run(Path(os.environ["SNOW_CIRCLE_STORAGE_PG_BIN"]), 16)
    assert report["revision"] == "20261230_0030" and report["accounts_per_profile"] == 16
    world = report["world"]
    assert report["reader"]["day30"]["bytes_per_account"] < report["active"]["day30"]["bytes_per_account"]
    for profile in ("reader", "weekly", "active", "saved", "world"):
        day = report[profile]["day30"]
        assert 0 < day["dump_bytes_per_account"] < day["bytes_per_account"]
    for profile, favorites, players, kept in (
        ("reader", 0, 0, 42), ("weekly", 13, 4, 54), ("active", 90, 30, 125), ("saved", 540, 0, 540)
    ):
        mode = report[profile]
        assert mode["day90_compact"]["total"]["rows"] == mode["day90"]["total"]["rows"]
        assert mode["day30"]["tables"]["acct_heim_schedule"]["rows"] in (224, 240)
        assert mode["day30"]["total"]["index_bytes"] > 0
        retained, idle = mode["day90"]["tables"], mode["day121_idle"]["tables"]
        assert retained["acct_heim_request"]["rows"] == idle["acct_heim_request"]["rows"]
        assert retained["acct_heim_auto_post"]["rows"] == kept * 16
        assert retained["acct_heim_player_post"]["rows"] == players * 16
        assert retained["acct_heim_favorite"]["rows"] == favorites * 16
        assert idle["acct_heim_auto_post"]["rows"] == favorites * 16
        assert idle["acct_heim_player_post"]["rows"] == 0
        assert idle["acct_heim_favorite"]["rows"] == favorites * 16
    assert world["day90"]["tables"]["acct_world_entry"]["rows"] == 384
    assert world["day121_idle"]["tables"]["acct_world_entry"]["rows"] == 0
    contents = world["day30"]["tables"]
    assert contents["acct_world_entry"]["rows"] == 384 and contents["acct_world_title"]["rows"] == 64
    assert contents["acct_world_like"]["rows"] == 640 and contents["acct_world_notice"]["rows"] == 960
    assert contents["acct_world_report"]["rows"] == contents["acct_world_case"]["rows"] == 4
    assert contents["acct_world_penalty"]["rows"] == 2 and contents["acct_world_category"]["rows"] == 3
    assert contents["acct_world_email_outbox"]["rows"] == 0
    assert world["day30_queued"]["tables"]["acct_world_email_outbox"]["rows"] == 5
    assert all(key not in json.dumps(report) for key in ("postgresql://", "payload_cipher", sizing.prose(5)))
