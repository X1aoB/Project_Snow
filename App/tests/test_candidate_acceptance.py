from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from io import BytesIO, StringIO
from pathlib import Path, PurePosixPath
from unittest.mock import patch

import pytest

OPS = Path(__file__).resolve().parents[1] / "ops"
if str(OPS) not in sys.path:
    sys.path.insert(0, str(OPS))
import candidate_acceptance as acceptance  # noqa: E402
import maintenance  # noqa: E402
import release_state  # noqa: E402

CURRENT = "a" * 40
CANDIDATE = "b" * 40
NOW = datetime(2026, 9, 7, 10, tzinfo=UTC)
PUBLIC = "ghcr.io/x1aob/project_snow-public"
EMBEDDING = "ghcr.io/x1aob/project_snow-embedding@sha256:" + "c" * 64
FRONTEND = {"track": "compat", "version": "compat-096-r1", "bundle_sha256": "6" * 64}


@pytest.fixture
def staged(tmp_path, monkeypatch):
    root = tmp_path / "snow"
    (root / "releases/colours").mkdir(parents=True)
    (root / "runtime/colours").mkdir(parents=True)

    def write(name, value):
        path = root / name
        path.write_text(value, encoding="utf-8", newline="")
        path.chmod(0o600)

    old_image = PUBLIC + "@sha256:" + "d" * 64
    new_image = PUBLIC + "@sha256:" + "e" * 64
    manifest = {
        "commit_sha": CANDIDATE,
        "app_version": "0.10.0-rc.1",
        "frontend": dict(FRONTEND),
        "application": {"image": PUBLIC, "digest": "sha256:" + "e" * 64},
        "embedding": {"image": EMBEDDING.split("@")[0], "digest": EMBEDDING.split("@")[1]},
    }
    manifest_payload = acceptance.encoded(manifest).decode()
    write("releases/active-colour", "blue\n")
    write("releases/current", f"blue {CURRENT} {old_image} {EMBEDDING}\n")
    write(
        "releases/current-manifest.json",
        json.dumps(
            {"commit_sha": CURRENT, "application": {"image": PUBLIC, "digest": old_image.split("@")[1]}}
        ),
    )
    write("releases/current-config.json", '{"configuration_sha256":{"sample":"old"}}')
    write("runtime/public-current.env", "PUBLIC_CHAT_LATENCY_V2=false\nPUBLIC_VERIFIED_BLOCK_STREAM=false\nPUBLIC_MOTION_V2=false\n")
    write("runtime/public-candidate.env", "PUBLIC_CHAT_LATENCY_V2=true\nPUBLIC_VERIFIED_BLOCK_STREAM=false\nPUBLIC_MOTION_V2=true\n")
    write("runtime/compose.env", f"PUBLIC_API_IMAGE={old_image}\nPUBLIC_ENV_FILE={root / 'runtime/public-current.env'}\n")
    write("releases/colours/green", f"green {CANDIDATE} {new_image} {EMBEDDING}\n")
    write("releases/colours/green-manifest.json", manifest_payload)
    write("releases/colours/green-config.json", '{"configuration_sha256":{"sample":"new"}}')
    write("runtime/colours/green.compose.env", f"PUBLIC_API_IMAGE={new_image}\nPUBLIC_ENV_FILE={root / 'runtime/public-candidate.env'}\n")
    write(
        "releases/colours/green-stage-receipt",
        f"project-snow-stage-receipt-1 {'f' * 64} green {CANDIDATE} {new_image} {EMBEDDING}\n",
    )
    write(
        "releases/pending-candidate.json",
        json.dumps(
            {
                "schema_version": "project-snow-pending-candidate-1",
                "colour": "green",
                "commit_sha": CANDIDATE,
                "base_commit_sha": CURRENT,
                "manifest_sha256": acceptance.sha256(manifest_payload.encode()),
                "recorded_at": NOW.isoformat(),
            }
        ),
    )

    # Ownership and ancestor policies run separately below. These portable
    # behavior cases exercise actual receipt bytes and distinct Docker states.
    monkeypatch.setattr(maintenance, "require_regular", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        acceptance,
        "directory",
        lambda path, create=False: path.mkdir(parents=True, exist_ok=True) if create else None,
    )
    if os.name == "nt":
        monkeypatch.setattr(acceptance, "sync", lambda path: None)
        monkeypatch.setattr(release_state, "sync", lambda path: None)
        monkeypatch.setattr(release_state.os, "fchmod", lambda *args: None, raising=False)

    runtime = {
        "blue": {"id": "1" * 64, "image_id": "sha256:" + "2" * 64, "image": old_image, "running": True},
        "green": {"id": "3" * 64, "image_id": "sha256:" + "4" * 64, "image": new_image, "running": True},
    }
    expected_images = {old_image: runtime["blue"]["image_id"], new_image: runtime["green"]["image_id"]}
    build = {"revision": CANDIDATE, "app_version": "0.10.0-rc.1", "frontend": dict(FRONTEND)}
    calls = []

    def execute(command):
        calls.append(command)
        if command[1] == "ps":
            colour = command[-1].rsplit("-", 1)[1]
            return runtime[colour]["id"]
        if command[1] == "inspect":
            return json.dumps(next(row for row in runtime.values() if row["id"] == command[-1]))
        if command[1:3] == ["image", "inspect"]:
            return expected_images[command[-1]]
        if command[1] == "exec":
            return json.dumps(build)
        raise AssertionError(command)

    evidence = {
        "schema_version": "project-snow-candidate-evidence-1",
        "commit_sha": CANDIDATE,
        "expected_current": CURRENT,
        "checks": dict.fromkeys(acceptance.CHECKS, True),
    }
    return maintenance.Paths(root=root), execute, runtime, build, evidence, calls, write


def ready(staged, **options):
    paths, execute, _, _, evidence, _, _ = staged
    return acceptance.prepare(
        paths, "green", CANDIDATE, CURRENT, evidence, now=NOW, execute=execute, **options
    )


@pytest.fixture
def story_candidate(staged, monkeypatch):
    paths, execute, runtime, build, evidence, calls, write = staged
    version = "fixture.story.data"
    manifest_name = "releases/colours/green-manifest.json"
    manifest = json.loads((paths.root / manifest_name).read_text())
    manifest.update(app_version="1.4.1", data_version=version)
    write(manifest_name, acceptance.encoded(manifest).decode())
    pending_name = "releases/pending-candidate.json"
    pending = json.loads((paths.root / pending_name).read_text())
    pending["manifest_sha256"] = acceptance.sha256((paths.root / manifest_name).read_bytes())
    write(pending_name, json.dumps(pending))
    flags = dict.fromkeys(acceptance.STORY_FLAGS, "true")
    environment = flags | {"PUBLIC_DATA_VERSION": version}
    write("runtime/public-candidate.env", "".join(f"{key}={value}\n" for key, value in environment.items()))
    for key, value in flags.items():
        monkeypatch.setenv(key, value)
    build.update(app_version="1.4.1", data_version=version)
    evidence["story_release"] = {
        "data_version": version,
        "story_annotations_v1": True,
        "story_recall_rank_v1": True,
    }

    def run_synthetic_container(command):
        if command[1] != "exec":
            return execute(command)
        assert command[2:5] == [runtime["green"]["id"], "python", "-c"]
        output = StringIO()
        with patch("urllib.request.urlopen", return_value=BytesIO(acceptance.encoded(build))) as loopback:
            with redirect_stdout(output):
                exec(command[-1], {})
        loopback.assert_called_once_with("http://127.0.0.1:8000/public/v1/build-info", timeout=10)
        return output.getvalue()

    return paths, run_synthetic_container, runtime, build, evidence, calls, write


def test_story_forward_receipt_binds_both_flags_and_preserves_old_snapshots(story_candidate, monkeypatch):
    receipt = approved(story_candidate)
    paths, execute, _, _, evidence, _, _ = story_candidate
    document = acceptance.load_receipt(paths, receipt["receipt_id"])
    assert document["snapshot"]["story_release"] == evidence["story_release"]
    assert "story_release" not in document["snapshot"]["public_environments"]["current"]
    monkeypatch.setenv("PUBLIC_STORY_RECALL_RANK_V1", "false")
    with pytest.raises(maintenance.MaintenanceError, match="running story"):
        acceptance.verify(paths, "green", CANDIDATE, now=NOW, execute=execute)


@pytest.mark.parametrize("key", tuple(acceptance.STORY_FLAGS))
@pytest.mark.parametrize("value", (None, "false", "on"))
def test_story_forward_requires_both_strictly_enabled_in_container(story_candidate, monkeypatch, key, value):
    if value is None:
        monkeypatch.delenv(key)
    else:
        monkeypatch.setenv(key, value)
    with pytest.raises(maintenance.MaintenanceError, match="running story"):
        ready(story_candidate)


@pytest.mark.parametrize("key", (*acceptance.STORY_FLAGS, "PUBLIC_DATA_VERSION"))
def test_story_forward_rejects_incomplete_saved_compose_env(story_candidate, key):
    path = story_candidate[0].root / "runtime/public-candidate.env"
    lines = path.read_text().splitlines(True)
    path.write_text("".join(line for line in lines if not line.startswith(key + "=")))
    with pytest.raises(maintenance.MaintenanceError, match="Candidate environment"):
        ready(story_candidate)


def test_story_forward_rechecks_build_info_data_version(story_candidate):
    receipt = ready(story_candidate)
    paths, execute, _, build, _, _, _ = story_candidate
    build["data_version"] = "fixture.old"
    with pytest.raises(maintenance.MaintenanceError, match="data version"):
        acceptance.approve(paths, receipt["receipt_id"], CURRENT, now=NOW, execute=execute)


@pytest.mark.parametrize("change", ("missing", "wrong-version", "missing-flag", "non-boolean"))
def test_story_forward_requires_exact_operator_evidence(story_candidate, change):
    evidence = story_candidate[4]
    if change == "missing":
        del evidence["story_release"]
    elif change == "wrong-version":
        evidence["story_release"]["data_version"] = "other"
    elif change == "missing-flag":
        del evidence["story_release"]["story_annotations_v1"]
    else:
        evidence["story_release"]["story_annotations_v1"] = 1
    with pytest.raises(maintenance.MaintenanceError, match="Candidate evidence"):
        ready(story_candidate)


@pytest.mark.parametrize("enabled", (False, True))
def test_interface_receipt_names_exact_feature_flags(staged, enabled):
    paths, _, _, _, evidence, _, write = staged
    values = dict.fromkeys(acceptance.INTERFACE_FLAGS.values(), enabled)
    write(
        "runtime/public-candidate.env",
        "".join(f"{key}={str(enabled).lower()}\n" for key in acceptance.INTERFACE_FLAGS),
    )
    evidence["interface_features"] = values
    receipt = ready(staged)
    document = acceptance.load_receipt(paths, receipt["receipt_id"])
    assert document["evidence"]["interface_features"] == values
    assert document["snapshot"]["public_environments"]["candidate"]["interface_features"] == values
    assert "interface_features" not in document["snapshot"]["public_environments"]["current"]
    write(
        "runtime/public-candidate.env",
        "".join(f"{key}={str(not enabled).lower()}\n" for key in acceptance.INTERFACE_FLAGS),
    )
    with pytest.raises(maintenance.MaintenanceError):
        acceptance.approve(paths, receipt["receipt_id"], CURRENT, now=NOW, execute=staged[1])


@pytest.mark.parametrize(
    "expected",
    (None, {}, {"proactive_messages_enabled": True}, {"byok_retention_enabled": 1}),
)
def test_interface_receipt_rejects_missing_or_inexact_feature_flags(staged, expected):
    write = staged[-1]
    write(
        "runtime/public-candidate.env",
        "".join(f"{key}=true\n" for key in acceptance.INTERFACE_FLAGS),
    )
    if expected is not None:
        staged[4]["interface_features"] = expected
    with pytest.raises(maintenance.MaintenanceError):
        ready(staged)


@pytest.mark.parametrize("flag", tuple(acceptance.INTERFACE_FLAGS))
def test_interface_receipt_rejects_non_boolean_feature_values(staged, flag):
    _, _, _, _, evidence, _, write = staged
    write("runtime/public-candidate.env", f"{flag}=yes\n")
    evidence["interface_features"] = {acceptance.INTERFACE_FLAGS[flag]: True}
    with pytest.raises(maintenance.MaintenanceError):
        ready(staged)


@pytest.mark.parametrize("enabled", (False, True))
def test_dialogue_rollout_receipt_names_exact_candidate_flags(staged, enabled):
    paths, _, _, _, evidence, _, write = staged
    values = dict.fromkeys(acceptance.DIALOGUE_FLAGS.values(), enabled)
    write("runtime/public-candidate.env", "".join(f"{key}={str(enabled).lower()}\n" for key in acceptance.DIALOGUE_FLAGS))
    evidence["rollout_features"] = values
    receipt = ready(staged)
    document = acceptance.load_receipt(paths, receipt["receipt_id"])
    assert document["evidence"]["rollout_features"] == values
    assert document["snapshot"]["public_environments"]["candidate"]["rollout_features"] == values
    assert "rollout_features" not in document["snapshot"]["public_environments"]["current"]
    write("runtime/public-candidate.env", "".join(f"{key}={str(not enabled).lower()}\n" for key in acceptance.DIALOGUE_FLAGS))
    with pytest.raises(maintenance.MaintenanceError):
        acceptance.approve(paths, receipt["receipt_id"], CURRENT, now=NOW, execute=staged[1])


@pytest.mark.parametrize("expected", (None, {}, {"scene_actions_v2": True},
    {"dialogue_domains_v2": 1, "scene_actions_v2": True, "session_memory_v2": True}))
def test_dialogue_receipt_rejects_missing_or_inexact_expected_flags(staged, expected):
    write = staged[-1]
    write("runtime/public-candidate.env", "".join(f"{key}=true\n" for key in acceptance.DIALOGUE_FLAGS))
    if expected is not None:
        staged[4]["rollout_features"] = expected
    with pytest.raises(maintenance.MaintenanceError):
        ready(staged)


def approved(staged):
    receipt = ready(staged)
    acceptance.approve(staged[0], receipt["receipt_id"], CURRENT, now=NOW, execute=staged[1])
    return receipt


def test_preparation_does_not_authorize_promotion_and_explicit_exact_approval_does(staged):
    receipt = ready(staged)
    assert receipt["status"] == "ready_for_review"
    with pytest.raises(FileNotFoundError):
        acceptance.verify(staged[0], "green", CANDIDATE, now=NOW, execute=staged[1])
    acceptance.approve(staged[0], receipt["receipt_id"], CURRENT, now=NOW, execute=staged[1])
    result = acceptance.verify(staged[0], "green", CANDIDATE, now=NOW, execute=staged[1])
    assert result["receipt_id"] == receipt["receipt_id"] and result["expected_current"] == CURRENT
    assert all(".Config.Env" not in str(command) for command in staged[5])


@pytest.mark.parametrize("check", acceptance.CHECKS)
def test_every_incomplete_acceptance_check_blocks_receipt(staged, check):
    staged[4]["checks"][check] = False
    with pytest.raises(maintenance.MaintenanceError, match="every required check"):
        ready(staged)
    assert not (staged[0].root / "releases/acceptance").exists()


@pytest.mark.parametrize("release", ["current", "candidate"])
@pytest.mark.parametrize("flag", ["PUBLIC_CHAT_LATENCY_V2", "PUBLIC_VERIFIED_BLOCK_STREAM", "PUBLIC_MOTION_V2"])
def test_referenced_public_flag_change_invalidates_receipt_without_container_restart(staged, release, flag):
    approved(staged)
    source = staged[0].root / "runtime" / f"public-{release}.env"
    before = source.read_text()
    old_value = next(line.split("=", 1)[1] for line in before.splitlines() if line.startswith(flag + "="))
    source.write_text(before.replace(f"{flag}={old_value}", f"{flag}={'false' if old_value == 'true' else 'true'}"))
    with pytest.raises(maintenance.MaintenanceError, match="runtime changed"):
        acceptance.verify(staged[0], "green", CANDIDATE, now=NOW, execute=staged[1])


def test_public_environment_receipt_contains_hashes_without_private_values(staged):
    source = staged[0].root / "runtime/public-candidate.env"
    source.write_text(source.read_text() + "PRIVATE_FIXTURE_VALUE=synthetic-private-content\n")
    receipt = ready(staged)
    document = acceptance.load_receipt(staged[0], receipt["receipt_id"])
    assert document["snapshot"]["public_environments"]["candidate"] == {
        "path": str(source), "sha256": acceptance.sha256(source.read_bytes()),
    }
    assert set(document["snapshot"]["public_environments"]) == {"current", "candidate"}
    assert "synthetic-private-content" not in json.dumps(document)
    assert all(".Config.Env" not in str(command) for command in staged[5])


def test_receipt_without_referenced_environment_hashes_requires_fresh_acceptance(staged):
    receipt = ready(staged)
    document = acceptance.load_receipt(staged[0], receipt["receipt_id"])
    del document["snapshot"]["public_environments"]
    with pytest.raises(maintenance.MaintenanceError, match="runtime changed"):
        acceptance.validate_receipt(staged[0], document, CURRENT, now=NOW, execute=staged[1])


@pytest.mark.parametrize("environment", [{}, {"PUBLIC_ENV_FILE": ""}])
def test_legacy_compose_default_public_environment_is_bound(monkeypatch, environment):
    # The controller runs on Linux; model its paths without touching host /etc.
    source = PurePosixPath("/etc/project-snow/public.env")
    checked = []
    monkeypatch.setattr(acceptance, "Path", PurePosixPath)
    monkeypatch.setattr(acceptance, "read_environment", lambda path: environment)
    monkeypatch.setattr(acceptance, "directory", lambda path: checked.append(path))

    def read(path):
        assert path == source
        return b"PUBLIC_MOTION_V2=false\n"

    monkeypatch.setattr(acceptance, "read_payload", read)
    result = acceptance.public_environment_identity(
        maintenance.Paths(root=PurePosixPath("/srv/project-snow")),
        PurePosixPath("/srv/project-snow/runtime/compose.env"),
    )
    assert result == {"path": str(source), "sha256": acceptance.sha256(read(source))}
    assert checked == [source.parent]


def test_referenced_public_environment_newline_change_is_not_normalized_away(staged):
    approved(staged)
    source = staged[0].root / "runtime/public-candidate.env"
    source.write_bytes(source.read_bytes().replace(b"\n", b"\r\n"))
    with pytest.raises(maintenance.MaintenanceError, match="runtime changed"):
        acceptance.verify(staged[0], "green", CANDIDATE, now=NOW, execute=staged[1])


@pytest.mark.parametrize("fault", ["outside", "relative", "traversal", "missing", "oversized"])
def test_unsafe_or_unbounded_referenced_public_environment_blocks_acceptance(staged, fault):
    paths = staged[0]
    source = paths.root / "runtime/public-candidate.env"
    if fault == "outside":
        source = paths.root.parent / "outside.env"
        source.write_text("PUBLIC_MOTION_V2=true\n")
    elif fault == "relative":
        source = Path("runtime/public-candidate.env")
    elif fault == "traversal":
        source = paths.root / "runtime" / ".." / "runtime/public-candidate.env"
    elif fault == "missing":
        source.unlink()
    elif fault == "oversized":
        source.write_bytes(b"X" * (1024 * 1024 + 1))
    compose = paths.root / "runtime/colours/green.compose.env"
    compose.write_text(compose.read_text().split("PUBLIC_ENV_FILE=", 1)[0] + f"PUBLIC_ENV_FILE={source}\n")
    with pytest.raises((maintenance.MaintenanceError, FileNotFoundError)):
        ready(staged)


def test_public_environment_uses_regular_file_and_ancestor_validation(staged, monkeypatch):
    source = staged[0].root / "runtime/public-candidate.env"
    checked = []
    monkeypatch.setattr(acceptance, "directory", lambda path: checked.append(path))

    def reject_source(path, **kwargs):
        if path == source:
            raise maintenance.MaintenanceError("Expected a root-controlled file")

    monkeypatch.setattr(maintenance, "require_regular", reject_source)
    with pytest.raises(maintenance.MaintenanceError, match="root-controlled"):
        acceptance.public_environment_identity(staged[0], staged[0].root / "runtime/colours/green.compose.env")
    assert source.parent in checked


@pytest.mark.parametrize("seconds", [59, 86401])
def test_unbounded_or_too_short_receipt_lifetimes_are_rejected(staged, seconds):
    with pytest.raises(maintenance.MaintenanceError, match="lifetime"):
        ready(staged, ttl_seconds=seconds)


def test_expired_or_wrong_base_approval_cannot_promote(staged):
    receipt = approved(staged)
    with pytest.raises(maintenance.MaintenanceError, match="expired"):
        acceptance.verify(staged[0], "green", CANDIDATE, now=NOW + timedelta(days=1), execute=staged[1])
    with pytest.raises(maintenance.MaintenanceError, match="different current"):
        acceptance.approve(staged[0], receipt["receipt_id"], "0" * 40, now=NOW, execute=staged[1])


@pytest.mark.parametrize(
    "changed", ["current", "candidate-config", "stage-nonce", "pending-reservation", "current-config"]
)
def test_receipt_is_invalidated_by_exact_release_or_restaging_changes(staged, changed):
    approved(staged)
    paths, _, _, _, _, _, write = staged
    names = {
        "candidate-config": "releases/colours/green-config.json",
        "current-config": "releases/current-config.json",
        "stage-nonce": "releases/colours/green-stage-receipt",
        "pending-reservation": "releases/pending-candidate.json",
    }
    if changed == "current":
        marker = paths.root / "releases/current"
        write("releases/current", marker.read_text().replace(CURRENT, "0" * 40))
    elif changed == "stage-nonce":
        write(names[changed], (paths.root / names[changed]).read_text().replace("f" * 64, "0" * 64))
    else:
        write(names[changed], (paths.root / names[changed]).read_text() + " \n")
    with pytest.raises(maintenance.MaintenanceError):
        acceptance.verify(paths, "green", CANDIDATE, now=NOW, execute=staged[1])


@pytest.mark.parametrize(
    "fault", ["candidate-image", "candidate-restart", "current-restart", "revision", "version"]
)
def test_runtime_image_identity_and_build_are_rechecked_at_promotion(staged, fault):
    approved(staged)
    if fault == "candidate-image":
        staged[2]["green"]["image_id"] = "sha256:" + "9" * 64
    elif fault in {"candidate-restart", "current-restart"}:
        staged[2]["green" if fault.startswith("candidate") else "blue"]["id"] = "9" * 64
    else:
        staged[3]["revision" if fault == "revision" else "app_version"] = "wrong"
    with pytest.raises(maintenance.MaintenanceError):
        acceptance.verify(staged[0], "green", CANDIDATE, now=NOW, execute=staged[1])


def test_modified_immutable_receipt_and_path_traversal_are_rejected(staged):
    receipt = approved(staged)
    path = staged[0].root / "releases/acceptance" / (receipt["receipt_id"] + ".json")
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(maintenance.MaintenanceError, match="modified"):
        acceptance.verify(staged[0], "green", CANDIDATE, now=NOW, execute=staged[1])
    with pytest.raises(maintenance.MaintenanceError, match="exact acceptance"):
        acceptance.load_receipt(staged[0], "../outside")


def test_same_commit_manifest_tampering_is_not_accepted(staged):
    path = staged[0].root / "releases/colours/green-manifest.json"
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(maintenance.MaintenanceError, match="disagree"):
        ready(staged)


@pytest.mark.parametrize(
    "field,value", [("track", "current"), ("version", "0.10.0-rc.1"), ("bundle_sha256", "7" * 64)]
)
def test_promote_rechecks_the_running_selected_frontend(staged, field, value):
    approved(staged)
    staged[3]["frontend"][field] = value
    with pytest.raises(maintenance.MaintenanceError, match="frontend differs"):
        acceptance.verify(staged[0], "green", CANDIDATE, now=NOW, execute=staged[1])


@pytest.mark.parametrize(
    "frontend",
    [
        None,
        {},
        [],
        {**FRONTEND, "extra": "override"},
        {**FRONTEND, "track": ["compat"]},
        {**FRONTEND, "version": "../current"},
        {**FRONTEND, "bundle_sha256": "sha256:" + "6" * 64},
    ],
)
def test_missing_or_malformed_runtime_frontend_cannot_be_approved(staged, frontend):
    staged[3]["frontend"] = frontend
    with pytest.raises(maintenance.MaintenanceError, match="selected frontend identity"):
        ready(staged)


def test_old_current_release_remains_readable_but_candidate_requires_frontend(staged):
    paths = staged[0]
    assert "frontend" not in json.loads((paths.root / "releases/current-manifest.json").read_text())
    receipt = ready(staged)
    assert acceptance.load_receipt(paths, receipt["receipt_id"])["snapshot"]["frontend"] == FRONTEND
    manifest_path = paths.root / "releases/colours/green-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    del manifest["frontend"]
    manifest_path.write_bytes(acceptance.encoded(manifest))
    with pytest.raises(maintenance.MaintenanceError, match="selected frontend identity"):
        ready(staged)


def test_newline_only_receipt_tampering_cannot_hide_behind_text_normalization(staged):
    receipt = approved(staged)
    path = staged[0].root / "releases/acceptance" / (receipt["receipt_id"] + ".json")
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    with pytest.raises(maintenance.MaintenanceError, match="modified"):
        acceptance.verify(staged[0], "green", CANDIDATE, now=NOW, execute=staged[1])


def test_expiry_during_runtime_probes_blocks_promotion(staged, monkeypatch):
    approved(staged)
    ticks = iter([0.0, 31.0])
    monkeypatch.setattr(acceptance.time, "monotonic", lambda: next(ticks))
    with pytest.raises(maintenance.MaintenanceError, match="expired while checking"):
        acceptance.verify(
            staged[0], "green", CANDIDATE, now=NOW + timedelta(days=1, seconds=-30), execute=staged[1]
        )


def test_forward_promotion_checks_receipt_before_any_compose_start():
    script = (OPS / "promote.sh").read_text()
    gate = script.index('candidate_acceptance.py" verify --lock-held')
    assert script.index('if [ "$rollback_mode" = 0 ]; then', script.index("read -r marker_colour")) < gate
    assert gate < script.index("compose up -d")


def test_runtime_probe_timeout_fails_closed_without_exposing_docker_diagnostics(monkeypatch):
    def fail(*args, **kwargs):
        assert 0 < kwargs["timeout"] <= 20
        raise subprocess.TimeoutExpired("docker private-diagnostic", kwargs["timeout"])

    monkeypatch.setattr(acceptance.subprocess, "run", fail)
    with pytest.raises(maintenance.MaintenanceError, match="exceeded its deadline") as error:
        acceptance.DeadlineCommands()(["docker", "ps"])
    assert "private-diagnostic" not in str(error.value)


def test_total_runtime_deadline_prevents_another_docker_call(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(acceptance.time, "monotonic", lambda: clock[0])
    execute = acceptance.DeadlineCommands()
    clock[0] += 91
    with pytest.raises(maintenance.MaintenanceError, match="total runtime"):
        execute(["docker", "ps"])


@pytest.mark.skipif(os.name != "posix", reason="Linux root ownership and symlink policy")
def test_acceptance_directory_rejects_symlink_and_writable_parent(tmp_path):
    if os.geteuid() != 0:
        pytest.skip("root metadata policy requires an isolated root test")
    # /tmp itself is writable, so even a private child must fail. Production
    # receipts use /srv/project-snow, never system temporary storage.
    with pytest.raises(maintenance.MaintenanceError, match="root-controlled"):
        acceptance.directory(tmp_path)


@pytest.mark.parametrize("release", ["2.0.0", "2.1.0"])
def test_communicator_candidate_matches_running_bundle_saved_flags_and_spine(staged, monkeypatch, release):
    paths, execute, runtime, build, evidence, calls, write = staged
    flags, release_pin = acceptance.communicator_settings(release)
    assert acceptance.HASH.fullmatch(release_pin)
    seal = acceptance.sha256(b"sealed-fixture")
    monkeypatch.setattr(acceptance, "communicator_settings", lambda version: (flags, seal) if version == release else None)
    pinned = "/srv/project-snow/media/spine/releases/" + CANDIDATE + "/public"
    def verify_assets(root, expected):
        assert root == Path(pinned).parent and expected == seal

    monkeypatch.setattr(acceptance, "verify_spine_release", verify_assets)
    monkeypatch.setattr(acceptance, "verify_wardrobe", lambda root: "d" * 64)
    scenes, scene_seal, checked = "/srv/project-snow/media/scene-art/releases/" + CANDIDATE, acceptance.scene_art_seal(), []
    assert flags["PUBLIC_SCENE_ART_V1"] == "true" and acceptance.HASH.fullmatch(scene_seal)
    monkeypatch.setattr(acceptance, "verify_scene_art_release", lambda root, expected: checked.append((root, expected)))
    manifest_file = "releases/colours/green-manifest.json"
    manifest = json.loads((paths.root / manifest_file).read_text(encoding="utf-8"))
    manifest.update(app_version=release, data_version="fixture.story")
    write(manifest_file, acceptance.encoded(manifest).decode())
    pending_file = "releases/pending-candidate.json"
    pending = json.loads((paths.root / pending_file).read_text(encoding="utf-8"))
    pending["manifest_sha256"] = acceptance.sha256((paths.root / manifest_file).read_bytes())
    write(pending_file, json.dumps(pending))
    build.update(app_version=release, data_version=manifest["data_version"])
    assert flags["PUBLIC_ACCOUNTS_V1"] == flags["PUBLIC_CLOUD_RECORDS_V1"] == "true"
    saved = dict(flags, PUBLIC_SPINE_STAGE_ROOT=pinned, PUBLIC_SCENE_ART_ROOT=scenes, PUBLIC_ACCOUNT_EMAIL_FROM="admin@xiaob.dev",
                 PUBLIC_CLOUD_OBJECT_ROOT="/srv/project-snow/cloud-records", PUBLIC_DATA_VERSION=manifest["data_version"])
    if release == "2.1.0":
        assert acceptance.PROFILE_210.items() <= flags.items()
        assert flags["PUBLIC_BACKGROUND_LETTERS_ENABLED"] == "true"
        assert flags["PUBLIC_HEIM_AUTO_WORKER_V1"] == "true"
        saved.update(PUBLIC_PRIVACY_POLICY_VERSION=release, PUBLIC_PRIVACY_EFFECTIVE_AT="2026-12-30")
    public_file = "runtime/public-candidate.env"
    write(public_file, "".join(f"{k}={v}\n" for k, v in saved.items()))
    for key, value in saved.items():
        monkeypatch.setenv(key, value)
    evidence["rollout_features"] = dict.fromkeys(acceptance.DIALOGUE_FLAGS.values(), True)
    evidence["interface_features"] = {name: flags[key] == "true" for key, name in acceptance.INTERFACE_FLAGS.items()}
    evidence["communicator_release"] = {"flags_sha256": acceptance.sha256(acceptance.encoded(flags)), "spine_sha256": seal,
                                        "wardrobe_sha256": "d" * 64, "scene_art_sha256": scene_seal}
    evidence["story_release"] = {"data_version": manifest["data_version"],
                                 **dict.fromkeys(acceptance.STORY_FLAGS.values(), True)}

    def probe(command):
        if command[1] != "exec":
            return execute(command)
        payload = {"characters": dict.fromkeys([str(i) for i in range(22)]),
                   "approvals": "44ff60d3297408c9480545a1db0b3bd3ecdc1020ecd218676677445e5631adfe"}
        def urlopen(url, *, timeout):
            assert timeout == 10 and url.startswith("http://127.0.0.1:8000/")
            return BytesIO(acceptance.encoded(payload if url.endswith("index.json") else build))
        with patch("urllib.request.urlopen", side_effect=urlopen), patch("pathlib.Path.read_bytes", return_value=b'sealed-fixture'), redirect_stdout(StringIO()) as out:
            exec(command[-1], {})
        doc = json.loads(out.getvalue())
        assert doc["communicator"][1] == acceptance.sha256(b'sealed-fixture')
        return json.dumps(doc)

    args = (paths, "green", CANDIDATE, CURRENT, evidence)
    acceptance.prepare(*args, now=NOW, execute=probe)
    if release == "2.1.0":
        old_flags = dict(flags, PUBLIC_BACKGROUND_LETTERS_ENABLED="false", PUBLIC_HEIM_AUTO_WORKER_V1="false")
        old_receipt = dict(evidence["communicator_release"], flags_sha256=acceptance.sha256(acceptance.encoded(old_flags)))
        with pytest.raises(maintenance.MaintenanceError, match="Candidate evidence differs from the verified communicator"):
            acceptance.prepare(*args[:-1], dict(evidence, communicator_release=old_receipt), now=NOW, execute=probe)
        for key in ("PUBLIC_BACKGROUND_LETTERS_ENABLED", "PUBLIC_HEIM_AUTO_WORKER_V1"):
            prior = {**saved, key: "false"}
            write(public_file, "".join(f"{k}={v}\n" for k, v in prior.items()))
            with pytest.raises(maintenance.MaintenanceError, match="Saved communicator settings"):
                acceptance.prepare(*args, now=NOW, execute=probe)
        write(public_file, "".join(f"{k}={v}\n" for k, v in saved.items()))
        for key in (*acceptance.PROFILE_210, "PUBLIC_PRIVACY_POLICY_VERSION", "PUBLIC_PRIVACY_EFFECTIVE_AT"):
            with monkeypatch.context() as altered:
                altered.setenv(key, "true" if saved[key] == "false" else "false")
                with pytest.raises(maintenance.MaintenanceError, match="Running communicator settings"):
                    acceptance.prepare(*args, now=NOW, execute=probe)
    build["data_version"] = "stale.story"
    with pytest.raises(maintenance.MaintenanceError, match="data version"):
        acceptance.prepare(*args, now=NOW, execute=probe)
    build["data_version"] = manifest["data_version"]
    monkeypatch.setenv("PUBLIC_GROUP_TOPIC_V1", "false")
    with pytest.raises(maintenance.MaintenanceError, match="Running communicator settings"):
        acceptance.prepare(*args, now=NOW, execute=probe)
    monkeypatch.setenv("PUBLIC_GROUP_TOPIC_V1", "true")
    write(public_file, "".join(f"{k}={v}\n" for k,v in saved.items() if k != "PUBLIC_SPINE_STAGE_ROOT"))
    with pytest.raises(maintenance.MaintenanceError, match="Saved communicator settings"):
        acceptance.prepare(*args, now=NOW, execute=probe)
    def changed_art(root, expected):
        raise ValueError("modified object")

    monkeypatch.setattr(acceptance, "verify_spine_release", changed_art)
    with pytest.raises(maintenance.MaintenanceError, match="Spine distribution"):
        acceptance.prepare(*args, now=NOW, execute=probe)
    # The painted backgrounds: their folder is checked file by file, and the colour must point at it.
    monkeypatch.setattr(acceptance, "verify_spine_release", verify_assets)
    assert checked and set(checked) == {(Path(scenes), scene_seal)}
    write(public_file, "".join(f"{k}={v}\n" for k, v in saved.items()))
    monkeypatch.setenv("PUBLIC_SCENE_ART_ROOT", "/srv/project-snow/media/scene-art/releases/" + CURRENT)  # last release's folder
    with pytest.raises(maintenance.MaintenanceError, match="Running communicator settings"):
        acceptance.prepare(*args, now=NOW, execute=probe)
    monkeypatch.setenv("PUBLIC_SCENE_ART_ROOT", scenes)
    # Accounts: a colour that sends from another address, or keeps records elsewhere, is not this release.
    for key, other in (("PUBLIC_ACCOUNT_EMAIL_FROM", "someone@example.test"), ("PUBLIC_CLOUD_OBJECT_ROOT", "/srv/elsewhere")):
        monkeypatch.setenv(key, other)
        with pytest.raises(maintenance.MaintenanceError, match="Running communicator settings"):
            acceptance.prepare(*args, now=NOW, execute=probe)
        monkeypatch.setenv(key, saved[key])
    monkeypatch.setattr(acceptance, "verify_scene_art_release", changed_art)
    with pytest.raises(maintenance.MaintenanceError, match="scene art differs"):
        acceptance.prepare(*args, now=NOW, execute=probe)
