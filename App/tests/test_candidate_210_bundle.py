"""Local candidate bytes must come from HEAD and remain ineligible for production signing."""
import json
from dataclasses import replace
from pathlib import Path

import pytest

from backend.snow_app import public_main
from backend.snow_app.frontend_identity import FrontendIdentity, FrontendIdentityError
from scripts import prepare_candidate_210 as candidate
from scripts import prepare_public_frontend as ui
from scripts.release_manifest import read_frontend_binding
from tests.test_public_api import _settings
from tests.test_public_frontend_bundle import fixture_repo, git


def _candidate_fixture(repo):
    """Put the candidate inputs under review into the disposable clone together.

    Cloning HEAD and replacing only the selector mixed previous feature flags
    and migrations with the current probe. Never stage the actual worktree.
    """
    app = candidate.APP.resolve()
    assert repo.resolve() != app.parent and (repo / ".git").is_dir()
    inputs = ("backend/snow_app", "migrations", "public_frontend", "scripts/fingerprint_public_frontend.py",
              "ops/letter_worker/launch.py", "ops/letter_worker/candidate.toml", "ops/candidate-flags/2.1.0.env",
              "requirements-public.txt")
    changed = git(app, "diff", "--relative", "--name-only", "-z", "HEAD", "--", *inputs)
    added = git(app, "ls-files", "--others", "--exclude-standard", "-z", "--", *inputs)
    selected = {ui.CANDIDATE_210_SELECTOR, *(p for p in (changed + added).split("\0") if p)}
    names = []
    for name in sorted(selected):
        relative = Path(name)
        assert not relative.is_absolute() and ".." not in relative.parts
        if name not in inputs and name != ui.CANDIDATE_210_SELECTOR and relative.suffix not in {
            ".py", ".js", ".mjs", ".html", ".css", ".json",
        }:
            continue
        source = app / relative
        target = repo / "App" / relative
        if source.exists():
            assert source.is_file() and not source.is_symlink() and app in source.resolve().parents
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
        names.append("App/" + name)
    git(repo, "add", "--", *names)
    git(repo, "commit", "--allow-empty", "-m", "Synthetic committed candidate inputs")


def test_isolated_210_build_matches_api_assets_and_head_but_cannot_be_signed_as_current(tmp_path, monkeypatch):
    repo = fixture_repo(tmp_path)
    _candidate_fixture(repo)
    selector = repo / "App" / ui.CANDIDATE_210_SELECTOR
    monkeypatch.setattr(candidate, "APP", repo / "App")
    monkeypatch.setenv("PUBLIC_DATABASE_URL_FILE", str(tmp_path / "must-not-open"))
    monkeypatch.setenv("PUBLIC_WORLD_CIRCLE_V1", "false")
    monkeypatch.setenv("PUBLIC_WORLD_DIRECT_V1", "false")
    monkeypatch.setenv("PUBLIC_WORLD_REVIEW_V1", "true")
    monkeypatch.setenv("PUBLIC_BACKGROUND_LETTERS_ENABLED", "false")
    monkeypatch.setenv("PUBLIC_HEIM_AUTO_WORKER_V1", "false")
    monkeypatch.setenv("PUBLIC_APP_VERSION", "9.9.9")
    version = "2.1.0"
    target = tmp_path / "preview"
    summary = candidate.build(target)
    assert summary["source_commit"] == git(repo, "rev-parse", "HEAD")
    assert summary["frontend"]["version"] == summary["app_version"] == version
    assert summary["migration_head"] == "20261230_0030"
    assert summary["privacy_policy"]["version"] == version
    assert summary["privacy_policy"]["effective_at"] == "2026-12-30"
    assert summary["asset_count"] > 0 and summary["entry"].startswith("/app.")
    assert (target / "public-ui/public_frontend/ui/review.js").is_file()
    assert (target / "public-ui/public_frontend/ui/world-owner.js").is_file()
    assert not (target / "public-ui/backend").exists()
    assert {p.name for p in target.iterdir()} == {"public-ui", "ui-assets.json", "api.env", "candidate.json"}
    lines = set((target / "api.env").read_text().splitlines())
    assert "PUBLIC_APP_VERSION=2.1.0" in lines
    assert {"PUBLIC_HEIM_CIRCLE_V1=true", "PUBLIC_HEIM_AUTO_V1=true", "PUBLIC_HEIM_AUTO_WORKER_V1=true",
            "PUBLIC_WEATHER_V1=true", "PUBLIC_WORLD_CIRCLE_V1=true", "PUBLIC_WORLD_DIRECT_V1=true",
            "PUBLIC_WORLD_REVIEW_V1=false", "PUBLIC_BACKGROUND_LETTERS_ENABLED=true"} <= lines
    with pytest.raises(ValueError, match="unused"):
        candidate.build(target)
    with pytest.raises(ValueError, match="differs from the trusted source"):
        read_frontend_binding(repo / "App", commit_sha=summary["source_commit"], frontend_bundle=target / "public-ui")
    (target / "api.env").write_text("PUBLIC_APP_VERSION=9.9.9\n", encoding="ascii")
    with pytest.raises(ValueError, match="metadata differs"):
        candidate.build(target, verify=True)
    selector.write_text(json.dumps({**json.loads(selector.read_text()), "current_version": "9.9.9"}))
    git(repo, "add", "--", "App/" + ui.CANDIDATE_210_SELECTOR)
    git(repo, "commit", "-m", "Synthetic drift")
    with pytest.raises(ValueError, match="preview selector"):
        candidate.build(tmp_path / "invalid")
    assert not (tmp_path / "invalid").exists()


@pytest.mark.parametrize("api,frontend,track", [
    ("2.0.0", "2.1.0", "current"), ("2.1.0", "2.0.0", "current"), ("2.1.0", "2.1.0", "compat"),
])
def test_refuse_mixed_candidate_versions_at_startup(monkeypatch, api, frontend, track):
    identity = FrontendIdentity(track, frontend, "a" * 64)
    monkeypatch.setattr(public_main, "read_frontend_identity", lambda **kwargs: identity)
    with pytest.raises(FrontendIdentityError, match="matching"):
        public_main.create_app(replace(_settings(), app_version=api))
