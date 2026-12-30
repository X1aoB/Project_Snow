"""Run the exact workflow steps with a shell fixture and no Docker daemon."""
from io import BytesIO
from pathlib import Path
import re
import subprocess
from unittest.mock import patch

import pytest
import yaml

from scripts import check_public_liveness as probe

ROOT = Path(__file__).resolve().parents[2]


def test_nightly_embedding_reads_the_pinned_ghcr_base_without_publication_permissions():
    workflows = ROOT / ".github/workflows"
    # BaseLoader keeps the Actions event key "on" and all scalar values as strings.
    nightly = yaml.load((workflows / "nightly-image-security.yml").read_text(encoding="utf8"), Loader=yaml.BaseLoader)
    ci = yaml.load((workflows / "ci.yml").read_text(encoding="utf8"), Loader=yaml.BaseLoader)
    assert set(nightly["on"]) == {"schedule", "workflow_dispatch"}
    assert nightly["permissions"] == {"contents": "read"}
    public = nightly["jobs"]["public-image"]
    for job in nightly["jobs"].values():
        assert 5 <= int(job["timeout-minutes"]) <= 60
    assert public.get("permissions", nightly["permissions"]) == {"contents": "read"}
    assert "docker/login-action" not in str(public)
    job = nightly["jobs"]["embedding-image"]
    assert job["permissions"] == {"contents": "read", "packages": "read"}
    login = next(step for step in ci["jobs"]["embedding-image"]["steps"]
                 if step.get("uses", "").startswith("docker/login-action@"))
    assert re.fullmatch(r"docker/login-action@[0-9a-f]{40}", login["uses"])
    assert login["with"] == {"registry": "ghcr.io", "username": "${{ github.actor }}",
                             "password": "${{ secrets.GITHUB_TOKEN }}"}
    steps = job["steps"]
    build = next(step for step in steps if step.get("id") == "embedding-build")
    plan = next(step for step in ci["jobs"]["embedding-image"]["steps"] if step.get("id") == "embedding-plan")
    assert steps.index(login) < steps.index(plan) < steps.index(build)
    assert "if" not in build and "if" not in plan
    assert build["with"]["pull"] == build["with"]["no-cache"] == build["with"]["load"] == "true"
    assert build["with"]["push"] == "false"
    scan = next(step for step in steps if step.get("id") == "embedding-scan")
    gate = next(step for step in steps if "report_trivy_findings.py" in step.get("run", ""))
    assert steps.index(build) < steps.index(scan) < steps.index(gate)
    assert scan["with"]["image-ref"] == build["with"]["tags"]
    assert scan["with"]["output"] == "trivy-embedding.json"
    assert "always() && !cancelled() && steps.embedding-scan.outcome == 'success'" in gate["if"]
    assert gate["run"] == "python App/scripts/report_trivy_findings.py trivy-embedding.json"


def test_nightly_embedding_probes_only_its_own_offline_container():
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/nightly-image-security.yml").read_text(encoding="utf8")
    )
    steps = workflow["jobs"]["embedding-image"]["steps"]
    step = next(s for s in steps if "compare_embedding_vectors.py" in s.get("run", ""))
    assert "always() && !cancelled() && steps.embedding-build.outcome == 'success'" in step["if"]
    script = step["run"]
    assert "docker create --pull never --network none project-snow-embedding:nightly-security" in script
    assert "< App/scripts/compare_embedding_vectors.py" in script
    # Isolate the workflow shell. Only the synthetic container ID may be used, including on error.
    fixture = """
set -eu
PATH=''
mode=$1
exec 3>&1
sleep() { :; }
docker() {
  case "$1" in
    create) [ "$mode" != create ] || return 31; echo owned; return ;;
    exec)
      if [ "$2" = -i ]; then
        [ "$*" = "exec -i owned python -I -B - probe" ] || exit 32
        op=probe
      else
        [ "$2" = owned ] || exit 33
        op=health
      fi ;;
    *) op="$*" ;;
  esac
  echo "$op" >&3
  [ "$mode" != "$op" ]
}
"""
    windows = Path("C:/Program Files/Git/bin/bash.exe")
    shell = str(windows) if windows.is_file() else "bash"
    start, cleanup = "start owned", "rm -f owned"
    for mode, status, calls in [
        ("ok", 0, [start, "health", "probe", cleanup]),
        ("create", 31, []),
        (start, 1, [start, cleanup]),
        (
            "health",
            1,
            [start, *(["health"] * 120), "::error::Embedding container did not become ready", cleanup],
        ),
        ("probe", 1, [start, "health", "probe", cleanup]),
    ]:
        run = subprocess.run([shell, "--noprofile", "--norc", "-c", fixture + script, "fixture", mode],
                             cwd=ROOT, capture_output=True, text=True, timeout=10)
        assert (run.returncode, run.stdout.splitlines()) == (status, calls), mode


@pytest.mark.parametrize(("code", "body", "healthy"), [
    (200, b'{"status":"ok","version":"fixture"}', True), (200, b'{"status":"starting"}', False),
    (200, b'[]', False), (302, b'{"status":"ok"}', False), (503, b'unavailable', False),
])
def test_image_probe_requires_healthy_json_on_container_loopback(code, body, healthy):
    with patch.object(probe, "HTTPConnection") as create:
        reply = BytesIO(body)
        reply.status = code
        create.return_value.getresponse.return_value = reply
        assert probe.live() is healthy
        create.assert_called_once_with("127.0.0.1", 8000, timeout=2)
        create.return_value.request.assert_called_once_with("GET", "/public/v1/health/live")
        create.return_value.close.assert_called_once()


@pytest.mark.parametrize(("file", "job", "tag"), [
    ("ci.yml", "app-image", "ci"), ("nightly-image-security.yml", "public-image", "nightly-security"),
])
def test_public_image_stays_offline_and_only_its_container_is_removed(file, job, tag):
    workflow = yaml.safe_load((ROOT / ".github/workflows" / file).read_text(encoding="utf8"))
    step = next(s for s in workflow["jobs"][job]["steps"] if s.get("name", "").startswith("Public container live"))
    assert "steps.public-build.outcome == 'success'" in step["if"]
    script = step["run"]
    assert "docker create --pull never --network none" in script and " -p " not in script and "--publish" not in script
    assert "project-snow-public:" + tag in script
    assert "< App/scripts/check_public_liveness.py" in script
    # Only builtins and these two functions are available. Trace cleanup even if stdout is redirected.
    fixture = """
set -eu
PATH=''
mode=$1
exec 3>&1
sleep() { :; }
docker() {
  if [ "$1" = create ]; then
    [ "$mode" != create ] || return 31
    echo disposable
    return
  fi
  echo "$*" >&3
  [ "$mode" != "$1" ]
}
"""
    windows = Path("C:/Program Files/Git/bin/bash.exe")
    shell = str(windows) if windows.is_file() else "bash"
    start, check, cleanup = "start disposable", "exec -i disposable python -I -B -", "rm -f disposable"
    for mode, status, calls in [
        ("ok", 0, [start, check, cleanup]), ("create", 31, []), ("start", 1, [start, cleanup]),
        ("exec", 1, [start, *([check] * 30), "logs disposable", cleanup]),
    ]:
        run = subprocess.run([shell, "--noprofile", "--norc", "-c", fixture + script, "fixture", mode],
                             cwd=ROOT, capture_output=True, text=True, timeout=10)
        assert (run.returncode, run.stdout.splitlines()) == (status, calls), mode
