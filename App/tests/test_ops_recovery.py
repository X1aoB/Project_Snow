from __future__ import annotations

from contextlib import nullcontext
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from .test_release_state import state, portable_metadata_checks, write
import maintenance
import release_state
import recovery_backup
import auto_stage


def test_candidate_reservation_prevents_overwrite_and_requires_exact_completion(state):
    manifest = state.root / "releases" / "colours" / "green-manifest.json"
    release_state.record_candidate(state, "green", manifest)
    document = json.loads(manifest.read_text())
    document["commit_sha"] = "e" * 40
    write(manifest, document)
    with pytest.raises(maintenance.MaintenanceError, match="different candidate"):
        release_state.record_candidate(state, "green", manifest)
    with pytest.raises(maintenance.MaintenanceError, match="exactly promoted"):
        release_state.discard_candidate(state, "d" * 40, promoted=True)
    with pytest.raises(maintenance.MaintenanceError, match="not the pending"):
        release_state.discard_candidate(state, "e" * 40)
    assert release_state.discard_candidate(state, "d" * 40)["status"] == "discarded"


def test_same_sha_cannot_replace_an_already_reviewable_manifest(state):
    manifest = state.root / "releases" / "colours" / "green-manifest.json"
    release_state.record_candidate(state, "green", manifest)
    document = json.loads(manifest.read_text())
    document["generated_at"] = "a different CI attempt"
    write(manifest, document)
    with pytest.raises(maintenance.MaintenanceError, match="different manifest bytes"):
        release_state.record_candidate(state, "green", manifest)


def test_unknown_baseline_anchor_disables_gc_but_is_preserved_for_backup(state):
    write(state.root / "releases" / "anchors" / "baseline-0.9.6" / "snapshot.json", {"protected": True})
    with pytest.raises(maintenance.MaintenanceError, match="Unknown recovery anchor"):
        release_state.protected_image_references(state)
    assert release_state.protected_image_references(state, strict_unknown=False)


@pytest.fixture
def backup_environment(state, monkeypatch):
    monkeypatch.setattr(recovery_backup, "postgres_container", lambda *args: "a" * 64)
    monkeypatch.setattr(recovery_backup, "require_private_staging", lambda *args: None)
    monkeypatch.setattr(recovery_backup, "host_recovery_sources", lambda: [])
    monkeypatch.setattr(recovery_backup.shutil, "disk_usage", lambda *args: SimpleNamespace(free=20 * maintenance.GIB))
    (state.root / "repo").mkdir()
    state.secrets.parent.mkdir(exist_ok=True)
    return state


def test_pinned_backup_contains_full_recovery_sources_without_pruning(backup_environment):
    state = backup_environment
    calls, consumed, captured = [], [], {}
    def execute(command):
        calls.append(command)
        if command[0] == "docker":
            return "100"
        if command[1] == "backup":
            stage = next(Path(value) for value in command if "recovery-" in value)
            captured.update(json.loads((stage / "recovery.json").read_text()))
            return json.dumps({"message_type": "summary", "snapshot_id": "f" * 64})
        return ""
    result = recovery_backup.backup(state, execute, lambda command, path: path.write_bytes(b"PGDMP-example"),
                                    lambda command, path: consumed.append(command), pin=True)
    assert result["retention"] == "pinned until explicitly retired"
    backup_call = next(command for command in calls if command[0:2] == ["restic", "backup"])
    assert "project-snow-pinned-" + "c" * 40 in backup_call
    assert str(state.root / "releases") in backup_call
    assert str(state.root / "runtime") in backup_call
    assert str(state.root / "repo") in backup_call
    assert str(state.secrets.parent) in backup_call
    assert captured["postgres_dump_sha256"] == result["dump_sha256"]
    assert "does not contain image tar" in captured["image_recovery"]
    assert calls[-1] == ["restic", "check"]
    assert not any("forget" in command or "--prune" in command for command in calls)
    assert all("--list" in command for command in consumed)
    assert not list((state.root / "backups" / "staging").iterdir())


def backed_up(state):
    calls = []

    def execute(command):
        calls.append(command)
        if command[0] == "docker":
            return "100"
        if command[1] == "backup":
            return json.dumps({"message_type": "summary", "snapshot_id": "d" * 64})
        return ""
    recovery_backup.backup(state, execute, lambda command, path: path.write_bytes(b"PGDMP-example"), lambda *args: None)
    assert calls[-2] == ["restic", "check"]
    assert calls[-1][:4] == ["restic", "forget", "--tag", "project-snow-production"]
    return next(command for command in calls if command[0:2] == ["restic", "backup"])


def test_the_nightly_backup_takes_the_cloud_records_once_they_exist(backup_environment):
    # 2.0.0: sealed cloud records are user files outside the database; the keys travel in /etc/project-snow.
    records = backup_environment.root / "cloud-records"
    assert str(records) not in backed_up(backup_environment)
    records.mkdir()
    (records / "synthetic-object").write_bytes(b"sealed synthetic bytes")
    with pytest.raises(maintenance.MaintenanceError, match="Account keys"):
        backed_up(backup_environment)
    write(backup_environment.secrets / "accounts/public_account_keys", "synthetic file")
    assert str(records) in backed_up(backup_environment)
    records_link = backup_environment.root / "elsewhere"
    records_link.mkdir()
    (records / "synthetic-object").unlink()
    records.rmdir()
    try:
        records.symlink_to(records_link, target_is_directory=True)
    except OSError:
        pytest.skip("Fixture link creation unavailable; Linux CI verifies the rejection")
    with pytest.raises(maintenance.MaintenanceError, match="Cloud records"):
        backed_up(backup_environment)


def test_backup_needs_enabled_cloud_and_includes_both_visual_release_roots(backup_environment):
    state = backup_environment
    public = state.root / "runtime" / "public-release.env"
    with (state.root / "runtime" / "compose.env").open("a", encoding="utf-8") as output:
        output.write(f"PUBLIC_ENV_FILE={public}\n")
    write(public, "PUBLIC_ACCOUNTS_V1=true\nPUBLIC_CLOUD_RECORDS_V1=true\n")
    write(state.secrets / "accounts/public_account_keys", "synthetic file")
    with pytest.raises(maintenance.MaintenanceError, match="Cloud records"):
        backed_up(state)
    (state.root / "cloud-records").mkdir()
    for label, relative in (("SPINE_STAGE", "spine"), ("SCENE_ART", "scene-art")):
        package = state.root / "media" / relative / "releases" / ("a" * 40)
        with public.open("a", encoding="utf-8") as output:
            output.write(f"PUBLIC_{label}_V1=true\nPUBLIC_{label}_ROOT={package}\n")
        with pytest.raises(maintenance.MaintenanceError, match="visual package"):
            backed_up(state)
        package.mkdir(parents=True)
    backed = backed_up(state)
    for name in ("spine", "scene-art"):
        assert str(state.root / "media" / name / "releases") in backed


def test_failed_integrity_check_never_retires_previous_snapshots(backup_environment):
    calls = []
    def execute(command):
        calls.append(command)
        if command[0] == "docker":
            return "100"
        if command[1] == "backup":
            return json.dumps({"message_type": "summary", "snapshot_id": "e" * 64})
        raise maintenance.MaintenanceError("injected repository check failure")
    with pytest.raises(maintenance.MaintenanceError, match="repository check"):
        recovery_backup.backup(backup_environment, execute, lambda command, path: path.write_bytes(b"PGDMP"), lambda *args: None)
    assert not any(command[0:2] == ["restic", "forget"] for command in calls)


@pytest.mark.parametrize("valid_checksum", [False, True])
def test_production_restore_is_refused_before_any_database_or_file_mutation(state, monkeypatch, valid_checksum):
    dump = state.root / "restore.dump"
    dump.write_bytes(b"PGDMP")
    consumers = []
    monkeypatch.setattr(recovery_backup, "postgres_container", lambda *args: pytest.fail("Production DB must not be located"))
    checksum = recovery_backup.hash_file(dump) if valid_checksum else "f" * 64
    with pytest.raises(maintenance.MaintenanceError, match="In-place production restore is disabled"):
        recovery_backup.restore_postgres(state, dump, checksum, lambda command: pytest.fail(str(command)),
                                         lambda *args: consumers.append(args))
    assert not consumers
    assert dump.read_bytes() == b"PGDMP"


@pytest.fixture
def auto_environment(state, monkeypatch, tmp_path):
    monkeypatch.setattr(auto_stage, "release_lock", lambda *args: nullcontext())
    real_temporary = auto_stage.tempfile.TemporaryDirectory
    monkeypatch.setattr(auto_stage.tempfile, "TemporaryDirectory", lambda **kwargs: real_temporary(dir=tmp_path))
    return state


def candidate_fetch(url, *, optional=False):
    if url == auto_stage.MAIN_URL:
        return json.dumps({"ref": "refs/heads/main", "object": {"sha": "d" * 40}}).encode()
    return json.dumps({"commit_sha": "d" * 40}).encode()


def test_freeze_stops_auto_stage_before_network_or_inbox_even_on_retry(auto_environment):
    path = auto_environment.root / "releases" / "forward-freeze-2.0.0"
    path.write_bytes(b"held")
    fail = lambda *a, **kw: pytest.fail("frozen release must not contact a service or write an inbox")
    assert auto_stage.auto_stage(auto_environment, fetch=fail, execute=fail, publish=fail,
                                 retry=True) == {"status": "frozen", "version": "2.0.0"}


def test_auto_stage_verifies_installed_verifier_before_inbox_and_never_promotes(auto_environment):
    calls = []
    def execute(command):
        calls.append(("execute", command))
        return ""
    def publish(paths, name, payload):
        calls.append(("publish", name))
    result = auto_stage.auto_stage(auto_environment, fetch=candidate_fetch, execute=execute, publish=publish)
    assert result["status"] == "staged"
    assert calls[0][1][1] == auto_stage.VERIFIER
    assert [kind for kind, command in calls] == ["execute", "publish", "publish", "execute"]
    assert calls[-1][1] == [auto_stage.RUNNER, "stage", "green", "d" * 40]
    assert all("promote" not in command for kind, command in calls)


def test_auto_stage_waits_for_manual_review_and_does_not_overwrite(auto_environment):
    state = auto_environment
    release_state.record_candidate(state, "green", state.root / "releases" / "colours" / "green-manifest.json")
    def fetch(url, **kwargs):
        assert url == auto_stage.MAIN_URL
        return json.dumps({"ref": "refs/heads/main", "object": {"sha": "e" * 40}}).encode()
    result = auto_stage.auto_stage(state, fetch=fetch, execute=lambda command: pytest.fail(str(command)))
    assert result["status"] == "awaiting-review"
    assert result["commit_sha"] == "d" * 40


def test_auto_stage_missing_signed_metadata_is_quiet_and_does_not_invoke_runner(auto_environment):
    def fetch(url, **kwargs):
        return candidate_fetch(url) if url == auto_stage.MAIN_URL else None
    result = auto_stage.auto_stage(auto_environment, fetch=fetch, execute=lambda command: pytest.fail(str(command)))
    assert result["status"] == "awaiting-signed-candidate"


def test_auto_stage_failed_materials_need_explicit_retry(auto_environment):
    def execute(command):
        if command[0] == auto_stage.RUNNER:
            raise maintenance.MaintenanceError("missing exact data version")
        return ""
    with pytest.raises(maintenance.MaintenanceError, match="explicitly retry"):
        auto_stage.auto_stage(auto_environment, fetch=candidate_fetch, execute=execute, publish=lambda *args: None)
    result = auto_stage.auto_stage(auto_environment, fetch=candidate_fetch, execute=lambda command: pytest.fail(str(command)))
    assert result["status"] == "retry-required"
    assert (auto_environment.root / "releases" / "current").read_text().split()[1] == "c" * 40


@pytest.mark.parametrize("url", ["http://github.com/release", "https://evil.example/release", "https://github.com@evil.example/a",
                                 "https://github.com:444/a", "file:///etc/shadow"])
def test_candidate_download_rejects_untrusted_redirects(url):
    with pytest.raises(maintenance.MaintenanceError):
        auto_stage.validate_url(url)
