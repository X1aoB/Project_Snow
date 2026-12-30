"""Bind manual promotion to a reviewed, expiring candidate and current release."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from maintenance import (
    SHA,
    MaintenanceError,
    Paths,
    active_release,
    read_environment,
    read_text,
    release_lock,
    require_inherited_release_lock,
)
from release_state import atomic_write, pending_candidate, sync
from verify_scene_art_release import verify as verify_scene_art_release
from verify_spine_release import verify as verify_spine_release, verify_wardrobe

RECEIPT_SCHEMA = "project-snow-candidate-acceptance-1"
APPROVAL_SCHEMA = "project-snow-candidate-approval-1"
CHECKS = ("api_health", "build_identity", "data_media", "browser_smoke", "rollback_baseline")
DIALOGUE_FLAGS = {
    "PUBLIC_DIALOGUE_DOMAINS_V2": "dialogue_domains_v2",
    "PUBLIC_SCENE_ACTIONS_V2": "scene_actions_v2",
    "PUBLIC_SESSION_MEMORY_V2": "session_memory_v2",
}
# Presentation-only switches. Recorded (and required in the evidence) only when
# the candidate environment carries them, so older environments stay valid.
INTERFACE_FLAGS = {
    "PUBLIC_UI_SNOW_ADV": "ui_snow_adv",
    "PUBLIC_PROACTIVE_MESSAGES_ENABLED": "proactive_messages_enabled",
    "PUBLIC_BYOK_RETENTION_ENABLED": "byok_retention_enabled",
    "PUBLIC_VOICE_SURVEY_V1": "voice_survey_v1",
}
STORY_FLAGS = {
    "PUBLIC_STORY_RECALL_RANK_V1": "story_recall_rank_v1",
    "PUBLIC_STORY_ANNOTATIONS_V1": "story_annotations_v1",
}
HASH = re.compile(r"^[0-9a-f]{64}$")
FRONTEND_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def frontend_identity(value: object) -> dict:
    if (
        not isinstance(value, dict)
        or set(value) != {"track", "version", "bundle_sha256"}
        or value.get("track") not in ("compat", "current")
        or not isinstance(value.get("version"), str)
        or not FRONTEND_VERSION.fullmatch(value["version"])
        or not isinstance(value.get("bundle_sha256"), str)
        or not HASH.fullmatch(value["bundle_sha256"])
    ):
        raise MaintenanceError("Forward promotion requires an immutable selected frontend identity")
    return value


def run(command: list[str], *, timeout: float = 20) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MaintenanceError("Candidate runtime probe failed or exceeded its deadline") from error
    if result.returncode or len(result.stdout) > 1024 * 1024:
        raise MaintenanceError("Candidate runtime probe failed or returned oversized metadata")
    return result.stdout


class DeadlineCommands:
    def __init__(self):
        self.deadline = time.monotonic() + 90

    def __call__(self, command: list[str]) -> str:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise MaintenanceError("Candidate acceptance exceeded its total runtime probe deadline")
        return run(command, timeout=min(20, remaining))


def encoded(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def read_payload(path: Path) -> bytes:
    read_text(path)  # Reuse ownership, regular-file and size validation.
    payload = path.read_bytes()
    if len(payload) > 1024 * 1024:
        raise MaintenanceError("Acceptance metadata exceeds its size limit")
    return payload


def directory(path: Path, *, create: bool = False) -> None:
    for parent in reversed((path, *path.parents)):
        if create and not parent.exists() and not parent.is_symlink():
            parent.mkdir(mode=0o700)
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_gid or info.st_mode & 0o022:
            raise MaintenanceError("Acceptance storage must be root-controlled")


def container_identity(colour: str, image: str, execute: Callable = run) -> dict:
    identifiers = execute(
        [
            "docker",
            "ps",
            "--quiet",
            "--no-trunc",
            "--filter",
            "label=com.docker.compose.project=project-snow-public",
            "--filter",
            f"label=com.docker.compose.service=public-api-{colour}",
        ]
    ).split()
    if len(identifiers) != 1 or not HASH.fullmatch(identifiers[0]):
        raise MaintenanceError("Acceptance requires exactly one running API for each colour")
    template = (
        '{"id":{{json .Id}},"image_id":{{json .Image}},'
        '"image":{{json .Config.Image}},"running":{{json .State.Running}}}'
    )
    actual = json.loads(execute(["docker", "inspect", "--format", template, identifiers[0]]))
    expected_id = execute(["docker", "image", "inspect", "--format", "{{.Id}}", image]).strip()
    if (
        actual.get("id") != identifiers[0]
        or actual.get("image") != image
        or actual.get("running") is not True
        or actual.get("image_id") != expected_id
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", expected_id)
    ):
        raise MaintenanceError("Acceptance API image differs from its immutable release")
    return actual


PROFILE_210 = {
    "PUBLIC_BACKGROUND_LETTERS_ENABLED": "false",
    "PUBLIC_HEIM_CIRCLE_V1": "true", "PUBLIC_HEIM_AUTO_V1": "true",
    "PUBLIC_HEIM_AUTO_WORKER_V1": "false", "PUBLIC_WEATHER_V1": "true",
    "PUBLIC_WORLD_CIRCLE_V1": "true", "PUBLIC_WORLD_DIRECT_V1": "true",
    "PUBLIC_WORLD_REVIEW_V1": "false",
    "PUBLIC_IMAGE_INPUT_V1": "true", "PUBLIC_IMAGE_CHECK_V1": "true",
}


def communicator_settings(version="2.0.0"):
    if version not in ("2.0.0", "2.1.0"):
        raise MaintenanceError("Unknown communicator release")
    directory = Path(__file__).with_name("candidate-flags")
    lines = (directory / f"{version}.env").read_text(encoding="ascii").splitlines()
    values = dict(line.split("=", 1) for line in lines)
    if len(values) != len(lines):
        raise MaintenanceError("Duplicate communicator release setting")
    # Only report allowlisted boolean comparisons and hashes from a running
    # API. Never expose the environment or read credentials into a receipt.
    permitted = set(DIALOGUE_FLAGS) | set(INTERFACE_FLAGS) | set(STORY_FLAGS) | {
        "PUBLIC_GATHERING_V1", "PUBLIC_SPINE_STAGE_V1", "PUBLIC_SCENE_ART_V1", "PUBLIC_OPENAI_PARAMETER_ADAPTER",
        "PUBLIC_ACCOUNTS_V1", "PUBLIC_CLOUD_RECORDS_V1"}
    if version == "2.1.0":
        permitted.update(PROFILE_210)
        if any(values.get(key) != value for key, value in PROFILE_210.items()):
            raise MaintenanceError("Unreviewed 2.1.0 activation settings")
    if any(key not in permitted and not re.fullmatch(r"PUBLIC_GROUP_[A-Z_]+_V1|PROJECT_SNOW_STYLE_[A-Z_]+", key)
           for key in values):
        raise MaintenanceError("Unexpected communicator release setting")
    seal = (directory / "2.0.0-spine.sha256").read_text(encoding="ascii").strip()
    if not HASH.fullmatch(seal):
        raise MaintenanceError("Missing pinned Spine distribution")
    return values, seal


def scene_art_seal() -> str:
    """The digest of the reviewed 108-image background distribution."""
    seal = Path(__file__).with_name("candidate-flags").joinpath("2.0.0-scene-art.sha256").read_text(encoding="ascii").strip()
    if not HASH.fullmatch(seal):
        raise MaintenanceError("Missing pinned scene art")
    return seal


def public_environment_identity(
    paths: Paths, compose_environment: Path, *, story_data_version: str | None = None, release_settings=None
) -> dict:
    # Compose reads the referenced file again when promoting/recreating an API.
    # Bind its bytes as well as the pointer; never include credential-bearing
    # environment values in receipts or Docker diagnostics.
    environment = read_environment(compose_environment)
    source = Path(environment.get("PUBLIC_ENV_FILE") or "/etc/project-snow/public.env")
    allowed = (paths.root / "runtime", Path("/etc/project-snow"), paths.root / "releases" / "anchors")
    if (
        not source.is_absolute()
        or ".." in source.parts
        or not any(source.is_relative_to(parent) for parent in allowed)
    ):
        raise MaintenanceError("Acceptance public environment is outside trusted roots")
    directory(source.parent)
    payload = read_payload(source)
    identity = {"path": str(source), "sha256": sha256(payload)}
    values = read_environment(source)
    if release_settings and any(values.get(key) != expected for key, expected in release_settings.items()):
        raise MaintenanceError("Saved communicator settings differ from this release")
    if story_data_version is not None and (
        values.get("PUBLIC_DATA_VERSION") != story_data_version
        or any(values.get(key) != "true" for key in STORY_FLAGS)
    ):
        raise MaintenanceError("Candidate environment differs from the story flags or signed data version")
    if any(key in values for key in DIALOGUE_FLAGS):
        if any(values.get(key) not in {"true", "false"} for key in DIALOGUE_FLAGS):
            raise MaintenanceError("Acceptance requires all dialogue rollout flags as strict booleans")
        identity["rollout_features"] = {name: values[key] == "true" for key, name in DIALOGUE_FLAGS.items()}
    present = {key: name for key, name in INTERFACE_FLAGS.items() if key in values}
    if present:
        if any(values[key] not in {"true", "false"} for key in present):
            raise MaintenanceError("Acceptance requires interface flags as strict booleans")
        identity["interface_features"] = {name: values[key] == "true" for key, name in present.items()}
    return identity


def snapshot(paths: Paths, colour: str, commit: str, expected_current: str, execute: Callable = run) -> dict:
    if colour not in {"blue", "green"} or not SHA.fullmatch(commit) or not SHA.fullmatch(expected_current):
        raise MaintenanceError("Acceptance requires exact candidate and current commit identities")
    directory(paths.root)
    active = active_release(paths)
    pending = pending_candidate(paths)
    if (
        active["colour"] == colour
        or active["commit_sha"] != expected_current
        or not pending
        or pending["colour"] != colour
        or pending["commit_sha"] != commit
        or pending["base_commit_sha"] != expected_current
    ):
        raise MaintenanceError("Candidate reservation or expected current release changed")
    relative_paths = (
        "releases/active-colour",
        "releases/current",
        "releases/current-manifest.json",
        "releases/current-config.json",
        "runtime/compose.env",
        "releases/pending-candidate.json",
        f"releases/colours/{colour}",
        f"releases/colours/{colour}-manifest.json",
        f"releases/colours/{colour}-config.json",
        f"releases/colours/{colour}-stage-receipt",
        f"runtime/colours/{colour}.compose.env",
    )
    payloads = {}
    for name in relative_paths:
        path = paths.root / name
        directory(path.parent)
        payloads[name] = read_payload(path)
    marker = payloads[f"releases/colours/{colour}"].decode().split()
    manifest_bytes = payloads[f"releases/colours/{colour}-manifest.json"]
    manifest = json.loads(manifest_bytes)
    frontend = frontend_identity(manifest.get("frontend"))
    application = manifest.get("application", {})
    public_image = f"{application.get('image', '')}@{application.get('digest', '')}"
    embedding_image = (
        f"{manifest.get('embedding', {}).get('image', '')}@{manifest.get('embedding', {}).get('digest', '')}"
    )
    stage = payloads[f"releases/colours/{colour}-stage-receipt"].decode().split()
    if (
        marker != [colour, commit, public_image, embedding_image]
        or manifest.get("commit_sha") != commit
        or sha256(manifest_bytes) != pending["manifest_sha256"]
        or len(stage) != 6
        or stage[0] != "project-snow-stage-receipt-1"
        or not HASH.fullmatch(stage[1])
        or stage[2:] != marker
    ):
        raise MaintenanceError("Candidate manifest, stage receipt and reservation disagree")
    candidate = container_identity(colour, public_image, execute)
    probe = (
        "import json, os, urllib.request; "
        "r=urllib.request.urlopen('http://127.0.0.1:8000/public/v1/build-info', timeout=10); "
        "build=json.load(r); "
    )
    story_release = manifest.get("app_version") in {"1.4.1", "2.0.0", "2.1.0"}
    release_settings = None
    communicator_receipt = None
    if manifest.get("app_version") in ("2.0.0", "2.1.0"):
        expected, seal = communicator_settings(manifest["app_version"])
        pinned = "/srv/project-snow/media/spine/releases/" + commit + "/public"
        try:
            verify_spine_release(Path(pinned).parent, seal)
            wardrobe_seal = verify_wardrobe(Path(pinned).parent)
        except (OSError, ValueError, TypeError, KeyError) as error:
            raise MaintenanceError("Candidate Spine distribution differs from release") from error
        scenes = {}
        if expected.get("PUBLIC_SCENE_ART_V1") == "true":
            # The painted backgrounds: every file against the pinned manifest. The API checks them again on start.
            scenes = {"PUBLIC_SCENE_ART_ROOT": "/srv/project-snow/media/scene-art/releases/" + commit}
            try:
                verify_scene_art_release(Path(scenes["PUBLIC_SCENE_ART_ROOT"]), scene_art_seal())
            except (OSError, ValueError, TypeError, KeyError) as error:
                raise MaintenanceError("Candidate scene art differs from release") from error
        # The fixed companions deploy.sh writes beside accounts and cloud records.
        accounts = {**({"PUBLIC_ACCOUNT_EMAIL_FROM": "admin@xiaob.dev"} if expected.get("PUBLIC_ACCOUNTS_V1") == "true" else {}),
                    **({"PUBLIC_CLOUD_OBJECT_ROOT": "/srv/project-snow/cloud-records"}
                       if expected.get("PUBLIC_CLOUD_RECORDS_V1") == "true" else {})}
        release_settings = {**expected, "PUBLIC_SPINE_STAGE_ROOT": pinned, **scenes, **accounts}
        if manifest["app_version"] == "2.1.0":
            release_settings.update(PUBLIC_PRIVACY_POLICY_VERSION="2.1.0",
                                    PUBLIC_PRIVACY_EFFECTIVE_AT="2026-12-30")
        # Read the already-verified immutable asset manifest digest again,
        # and confirm the selected product route actually serves its index.
        probe += (
            "from pathlib import Path; import hashlib; "
            f"match=all(os.getenv(k)==v for k,v in {release_settings!r}.items()); "
            f"seal=hashlib.sha256((Path({pinned!r}).parent/'SHA256SUMS').read_bytes()).hexdigest(); "
            "idx=json.load(urllib.request.urlopen('http://127.0.0.1:8000/spine-stage/index.json',timeout=10)); "
            "build['communicator']=[match,seal,idx.get('approvals'),len(idx.get('characters',{}))]; "
        )
        communicator_receipt = {"flags_sha256": sha256(encoded(expected)), "spine_sha256": seal,
                                "wardrobe_sha256": wardrobe_seal,
                                **({"scene_art_sha256": scene_art_seal()} if scenes else {})}
    if story_release:
        # Inspect only these two allowlisted variables in the running container.
        probe += (
            "build['story_features']={name: os.getenv(key) == 'true' "
            f"for key, name in {STORY_FLAGS!r}.items()}}; "
        )
    probe += "print(json.dumps(build))"
    build = json.loads(execute(["docker", "exec", candidate["id"], "python", "-c", probe]))
    if build.get("revision") != commit or build.get("app_version") != manifest.get("app_version"):
        raise MaintenanceError("Running candidate build identity differs from the signed release")
    if frontend_identity(build.get("frontend")) != frontend:
        raise MaintenanceError("Running candidate frontend differs from the signed release")
    story_data_version = None
    if story_release:
        story_data_version = manifest.get("data_version")
        if (
            not isinstance(story_data_version, str)
            or not story_data_version
            or build.get("data_version") != story_data_version
        ):
            raise MaintenanceError("Running story candidate data version differs from the signed release")
        expected = dict.fromkeys(STORY_FLAGS.values(), True)
        if encoded(build.get("story_features")) != encoded(expected):
            raise MaintenanceError("Both running story candidate flags must be enabled")
    if communicator_receipt and build.get("communicator") != [
        True, communicator_receipt["spine_sha256"],
        "44ff60d3297408c9480545a1db0b3bd3ecdc1020ecd218676677445e5631adfe", 22
    ]:
        raise MaintenanceError("Running communicator settings or Spine distribution differ from release")
    observed = {
        "files": {name: sha256(payload) for name, payload in payloads.items()},
        "public_environments": {
            "current": public_environment_identity(paths, paths.root / "runtime" / "compose.env"),
            "candidate": public_environment_identity(
                paths,
                paths.root / "runtime" / "colours" / f"{colour}.compose.env",
                story_data_version=story_data_version, release_settings=release_settings,
            ),
        },
        "candidate_container": candidate,
        "current_container": container_identity(active["colour"], active["image"], execute),
        "frontend": frontend,
    }
    if communicator_receipt:
        observed["communicator_release"] = communicator_receipt
    if story_release:
        observed["story_release"] = {"data_version": build["data_version"], **build["story_features"]}
    return observed


def load_receipt(paths: Paths, identifier: str) -> dict:
    if not HASH.fullmatch(identifier):
        raise MaintenanceError("An exact acceptance receipt SHA256 is required")
    root = paths.root / "releases" / "acceptance"
    directory(root)
    payload = read_payload(root / (identifier + ".json"))
    if sha256(payload) != identifier:
        raise MaintenanceError("Acceptance receipt was modified")
    document = json.loads(payload)
    if document.get("schema_version") != RECEIPT_SCHEMA:
        raise MaintenanceError("Unknown acceptance receipt schema")
    return document


def validate_receipt(
    paths: Paths, receipt: dict, expected_current: str, *, now: datetime, execute: Callable = run
) -> None:
    probe_started = time.monotonic()
    issued = datetime.fromisoformat(receipt["prepared_at"])
    expires = datetime.fromisoformat(receipt["expires_at"])
    if (
        issued.tzinfo is None
        or expires.tzinfo is None
        or not issued <= now < expires
        or not timedelta(seconds=60) <= expires - issued <= timedelta(hours=24)
        or receipt.get("expected_current") != expected_current
    ):
        raise MaintenanceError("Acceptance receipt expired or targets a different current release")
    if receipt["snapshot"] != snapshot(
        paths, receipt["colour"], receipt["commit_sha"], expected_current, execute
    ):
        raise MaintenanceError("Candidate or current runtime changed after acceptance checks")
    if now + timedelta(seconds=max(0, time.monotonic() - probe_started)) >= expires:
        raise MaintenanceError("Acceptance receipt expired while checking the running candidate")


def prepare(
    paths: Paths,
    colour: str,
    commit: str,
    expected_current: str,
    evidence: dict,
    *,
    now: datetime,
    ttl_seconds: int = 86400,
    execute: Callable = run,
) -> dict:
    if not 60 <= ttl_seconds <= 86400:
        raise MaintenanceError("Acceptance lifetime must be between one minute and 24 hours")
    if (
        evidence.get("schema_version") != "project-snow-candidate-evidence-1"
        or evidence.get("commit_sha") != commit
        or evidence.get("expected_current") != expected_current
        or any((evidence.get("checks") or {}).get(name) is not True for name in CHECKS)
    ):
        raise MaintenanceError("Candidate evidence must identify this release and pass every required check")
    observed = snapshot(paths, colour, commit, expected_current, execute)
    if "story_release" in observed and encoded(evidence.get("story_release")) != encoded(
        observed["story_release"]
    ):
        raise MaintenanceError("Candidate evidence differs from the running story flags or data version")
    if "communicator_release" in observed and evidence.get("communicator_release") != observed["communicator_release"]:
        raise MaintenanceError("Candidate evidence differs from the verified communicator and Spine release")
    rollout = observed["public_environments"]["candidate"].get("rollout_features")
    if rollout is not None and (evidence.get("rollout_features") != rollout
                                or any(type(value) is not bool for value in (evidence.get("rollout_features") or {}).values())):
        raise MaintenanceError("Candidate evidence must name the exact observed dialogue rollout flags")
    interface = observed["public_environments"]["candidate"].get("interface_features")
    if interface is not None and (evidence.get("interface_features") != interface
                                  or any(type(value) is not bool for value in (evidence.get("interface_features") or {}).values())):
        raise MaintenanceError("Candidate evidence must name the exact observed interface flags")
    document = {
        "schema_version": RECEIPT_SCHEMA,
        "colour": colour,
        "commit_sha": commit,
        "expected_current": expected_current,
        "prepared_at": now.isoformat(),
        "expires_at": (now + timedelta(seconds=ttl_seconds)).isoformat(),
        "snapshot": observed,
        "evidence": evidence,
    }
    payload = encoded(document)
    if len(payload) > 128 * 1024:
        raise MaintenanceError("Acceptance evidence exceeds the bounded receipt size")
    identifier = sha256(payload)
    root = paths.root / "releases" / "acceptance"
    directory(root, create=True)
    target = root / (identifier + ".json")
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(payload)
        output.flush()
        os.fsync(output.fileno())
    sync(root)
    return {
        "status": "ready_for_review",
        "receipt_id": identifier,
        "commit_sha": commit,
        "expected_current": expected_current,
        "expires_at": document["expires_at"],
    }


def approve(
    paths: Paths, identifier: str, expected_current: str, *, now: datetime, execute: Callable = run
) -> dict:
    receipt = load_receipt(paths, identifier)
    validate_receipt(paths, receipt, expected_current, now=now, execute=execute)
    # This explicit root operation records the operator's decision. Preparation
    # and automatic stage never invoke it; there is no automatic approval flag.
    approval = {
        "schema_version": APPROVAL_SCHEMA,
        "receipt_id": identifier,
        "commit_sha": receipt["commit_sha"],
        "colour": receipt["colour"],
        "expected_current": expected_current,
        "approved_at": now.isoformat(),
    }
    root = paths.root / "releases" / "acceptance"
    atomic_write(root / f"{receipt['colour']}-{receipt['commit_sha']}.approval.json", encoded(approval))
    return {"status": "approved", **approval}


def verify(paths: Paths, colour: str, commit: str, *, now: datetime, execute: Callable = run) -> dict:
    if colour not in {"blue", "green"} or not SHA.fullmatch(commit):
        raise MaintenanceError("Invalid promotion candidate identity")
    root = paths.root / "releases" / "acceptance"
    directory(root)
    approval = json.loads(read_text(root / f"{colour}-{commit}.approval.json"))
    if (
        approval.get("schema_version") != APPROVAL_SCHEMA
        or approval.get("colour") != colour
        or approval.get("commit_sha") != commit
    ):
        raise MaintenanceError("No matching manual candidate approval exists")
    receipt = load_receipt(paths, approval["receipt_id"])
    if receipt.get("colour") != colour or receipt.get("commit_sha") != commit:
        raise MaintenanceError("Approval and acceptance receipt identify different candidates")
    validate_receipt(paths, receipt, approval["expected_current"], now=now, execute=execute)
    approved = datetime.fromisoformat(approval["approved_at"])
    if approved.tzinfo is None or not datetime.fromisoformat(receipt["prepared_at"]) <= approved <= now:
        raise MaintenanceError("Invalid manual approval time")
    return {
        "status": "verified",
        "receipt_id": approval["receipt_id"],
        "commit_sha": commit,
        "expected_current": approval["expected_current"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    prepare_parser = sub.add_parser("prepare")
    prepare_parser.add_argument("--colour", choices=("blue", "green"), required=True)
    prepare_parser.add_argument("--sha", required=True)
    prepare_parser.add_argument("--expected-current", required=True)
    prepare_parser.add_argument("--evidence", type=Path, required=True)
    prepare_parser.add_argument("--ttl-seconds", type=int, default=86400)
    approve_parser = sub.add_parser("approve")
    approve_parser.add_argument("--receipt-id", required=True)
    approve_parser.add_argument("--expected-current", required=True)
    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument("--colour", choices=("blue", "green"), required=True)
    verify_parser.add_argument("--sha", required=True)
    verify_parser.add_argument("--lock-held", action="store_true")
    args = parser.parse_args()
    try:
        if os.geteuid() != 0:
            raise MaintenanceError("Candidate acceptance requires root")
        paths = Paths()
        execute = DeadlineCommands()

        def perform():
            now = datetime.now(UTC)
            if args.operation == "prepare":
                directory(args.evidence.parent)
                evidence = json.loads(read_text(args.evidence))
                return prepare(
                    paths,
                    args.colour,
                    args.sha,
                    args.expected_current,
                    evidence,
                    now=now,
                    ttl_seconds=args.ttl_seconds,
                    execute=execute,
                )
            if args.operation == "approve":
                return approve(paths, args.receipt_id, args.expected_current, now=now, execute=execute)
            return verify(paths, args.colour, args.sha, now=now, execute=execute)

        if getattr(args, "lock_held", False):
            require_inherited_release_lock(paths.lock)
            result = perform()
        else:
            with release_lock(paths.lock):
                result = perform()
        print(json.dumps(result, sort_keys=True))
        return 0
    except (MaintenanceError, OSError, ValueError, KeyError, TypeError) as error:
        message = str(error) if isinstance(error, MaintenanceError) else type(error).__name__
        print(json.dumps({"status": "error", "error": message}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
