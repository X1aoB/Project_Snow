"""Classify repository changes into CI risk tiers.

The command is intentionally dependency-free so the first CI job can run
before installing the application environment.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from collections.abc import Iterable
from fnmatch import fnmatch
from pathlib import Path

if __package__:
    from .ci_test_layout import APP, TEST_PATTERNS, TEST_ROOTS, suite_for
else:
    from ci_test_layout import APP, TEST_PATTERNS, TEST_ROOTS, suite_for

CATEGORIES = ("ui", "api", "data", "embedding", "deploy", "egress")
TEST_PREFIXES = tuple(f"App/{root}/" for root in TEST_ROOTS)

# Native source and the shared iOS bridge need the device fixtures in the
# portable job in addition to frontend and browser tests.
PHONE_PATTERNS = (
    "App/mobile/**",
    "App/ios/**",
    "App/public_frontend/modules/ios-bridge.mjs",
    "App/requirements-ios-test.txt",
)

FRONTEND_RELEASE_PATTERNS = (
    "App/config/public_frontend_release.json",
    "App/scripts/prepare_public_frontend.py",
    "App/scripts/build_output.py",
    "App/scripts/fingerprint_public_frontend.py",
    "App/compat/**",
    "App/tests/test_public_frontend_bundle*.py",
    "App/tests/test_frontend_release_contracts.py",
)

DOC_PATTERNS = (
    "*.md",
    "docs/**",
    ".github/ISSUE_TEMPLATE/**",
    ".github/PULL_REQUEST_TEMPLATE*",
    "LICENSE*",
)

UI_PATTERNS = (
    "App/public_frontend/**",
    "App/frontend/**",
    "App/public_frontend_src/**",
    "App/client/**",
    "App/package*.json",
    "App/tsconfig*.json",
    "App/tests/browser/**",
    "App/tests/test_public_frontend*.py",
    "App/scripts/build_asset_manifest.py",
    "App/scripts/measure_first_screen.py",
    "App/tests/*.test.mjs",
)

API_PATTERNS = (
    "App/backend/snow_app/**",
    "App/config/public_knowledge/**",
    "App/migrations/**",
    "App/alembic.ini",
    "App/requirements-public.txt",
    "App/requirements.txt",
    "App/requirements-ci.txt",
    "App/tests/test_public_*.py",
    "App/tests/test_application_layer.py",
    "App/tests/test_feedback_regressions.py",
    "App/tests/test_migration_secret_config.py",
)

DATA_PATTERNS = (
    "Data/**",
    "App/backend/snow_app/*media*.py",
    "App/scripts/*media*.py",
    "App/scripts/*avatar*.py",
    "App/scripts/*webp*.py",
    "App/config/*media*",
    "App/tests/test_verified_media_*.py",
    "App/pipelines/**",
    "App/config/public_knowledge/data_release.json",
    "App/config/public_knowledge/character_relationships.v1.json",
    "App/config/public_knowledge/character_identity.v1.json",
    "App/scripts/build_data_release.py",
    "App/scripts/export_publishable_graph.py",
    "App/scripts/validate_architecture.py",
    "App/scripts/verify_data_release.py",
    "App/backend/snow_app/data_loader.py",
    "App/backend/snow_app/data_release.py",
    "App/tests/test_data_*.py",
    "App/tests/test_graph_*.py",
)

EMBEDDING_PATTERNS = (
    "App/.dockerignore",
    "App/infra/embedding.Dockerfile",
    "App/infra/embedding-transformers.txt",
    "App/infra/embedding_service.py",
    "App/scripts/prepare_embedding_context.py",
    "App/tests/test_prepare_embedding_context.py",
    "App/scripts/verify_embedding_model_files.py",
    "App/tests/test_verify_embedding_model_files.py",
    "App/scripts/approved_embedding_baseline.py",
    "App/tests/test_approved_embedding_baseline.py",
    "App/scripts/compare_embedding_vectors.py",
    "App/tests/test_compare_embedding_vectors.py",
    ".github/workflows/nightly-image-security.yml",
    ".github/workflows/ci.yml",
    ".github/workflows/publish-images.yml",
)

DEPLOY_PATTERNS = (
    ".github/workflows/**",
    "App/config/origin-edge/**",
    "App/config/public_release_artifacts.json",
    "App/compose*.yml",
    "App/infra/Caddyfile",
    "App/infra/owner-access.caddy",
    "App/infra/owner-waiting.html",
    "App/scripts/open_owner_console.py",
    "App/tests/test_caddy_routing_integration.py",
    "App/tests/test_owner_deployment.py",
    "App/infra/OriginEdge.Caddyfile",
    "App/infra/egress-squid.conf",
    "App/infra/neo4j-entrypoint.sh",
    "App/infra/postgres/**",
    "App/infra/public-entrypoint.sh",
    "App/infra/public_smoke.py",
    "App/ops/**",
    "App/scripts/bootstrap-release-runner.ps1",
    "App/scripts/bootstrap_release_host.py",
    "App/scripts/cloudflare_origin_firewall.py",
    "App/scripts/deploy.ps1",
    "App/scripts/install_origin_tls.py",
    "App/scripts/install_release_archive.py",
    "App/scripts/promote.ps1",
    "App/scripts/rollback.ps1",
    "App/scripts/release_manifest.py",
    "App/scripts/compare_embedding_vectors.py",
    "App/scripts/validate_shared_design.py",
    "App/tests/test_deployment_contracts.py",
    "App/tests/test_compare_embedding_vectors.py",
    "App/tests/test_subscription_deployment.py",
    "App/tests/test_shared_design.py",
)

# The real-squid ACL check runs the compose egress-proxy service on the conf;
# the static conf test runs beside it.
EGRESS_PATTERNS = (
    "App/infra/egress-squid.conf",
    "App/compose.prod.yml",
    "App/tests/test_egress_squid_*.py",
)

APP_IMAGE_PATTERNS = (
    "App/backend/snow_app/**",
    "App/config/public_knowledge/**",
    "App/migrations/**",
    "App/alembic.ini",
    "App/public_frontend/**",
    "App/public_frontend_src/**",
    # The public image copies these shared immersive assets. A change here
    # must build and smoke-test the image, not only run browser assertions.
    "App/frontend/shared/**",
    "App/frontend/assets/immersive/**",
    "App/requirements-public.txt",
    "App/infra/public-api.Dockerfile",
    "App/infra/public-entrypoint.sh",
    "App/infra/public_smoke.py",
)


def _matches(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch(path, pattern) for pattern in patterns)


def classify(paths: Iterable[str], *, force_full: bool = False, app: Path = APP) -> dict[str, bool]:
    # Strip only an actual relative prefix, not the leading dot in .github.
    normalized = sorted({str(path).replace("\\", "/").removeprefix("./") for path in paths if path})
    result = {category: False for category in CATEGORIES}
    result.update({"docs_only": False, "app_image": False, "full": force_full,
                   "desktop": any(path.startswith("App/client/") or path == ".github/workflows/ci.yml"
                                  for path in normalized)})
    if not normalized:
        if force_full:
            result.update({category: True for category in CATEGORIES})
            result["app_image"] = True
        return result

    result["docs_only"] = all(_matches(path, DOC_PATTERNS) for path in normalized)
    test_suites = set()
    only_tests = True
    for path in normalized:
        if _matches(path, PHONE_PATTERNS) and not _matches(path, DOC_PATTERNS):
            result.update(phone=True, ui=True)
        result["ui"] |= _matches(path, UI_PATTERNS)
        result["api"] |= _matches(path, API_PATTERNS)
        result["data"] |= _matches(path, DATA_PATTERNS)
        result["embedding"] |= _matches(path, EMBEDDING_PATTERNS)
        result["deploy"] |= _matches(path, DEPLOY_PATTERNS)
        result["egress"] |= _matches(path, EGRESS_PATTERNS)
        result["app_image"] |= _matches(path, APP_IMAGE_PATTERNS)
        if _matches(path, FRONTEND_RELEASE_PATTERNS):
            # Selecting a UI changes the actual shipped application even when
            # no canonical frontend file changed.
            result.update(ui=True, app_image=True, deploy=True)

        test_path = Path(path)
        is_test = path.startswith(TEST_PREFIXES) and any(
            test_path.match(pattern) for pattern in TEST_PATTERNS
        )
        if not is_test and not _matches(path, DOC_PATTERNS):
            only_tests = False
        if is_test:
            try:
                suite = suite_for(app / Path(*test_path.parts[1:]), app)
            except FileNotFoundError:
                # The preimage of a deleted legacy test may not be available.
                result["full"] = True
            else:
                test_suites.add(suite)
                tier = {"postgres": "api", "portable": "api", "browser": "ui", "data": "data",
                        "egress": "egress"}.get(suite)
                if tier:
                    result[tier] = True
        if path.startswith(".github/workflows/") or path in {
            "App/requirements-ci.txt", "App/requirements.txt",
            "App/scripts/ci_suites.py", "App/scripts/ci_reuse.py", "App/scripts/classify_changes.py",
            "App/scripts/ci_test_layout.py", "App/scripts/run_local_checks.py", "App/tests/conftest.py", "App/pyproject.toml",
        }:
            result["full"] = True
        known = is_test or _matches(path, DOC_PATTERNS) or any(
            _matches(path, patterns)
            for patterns in (
                UI_PATTERNS,
                PHONE_PATTERNS,
                API_PATTERNS,
                DATA_PATTERNS,
                EMBEDDING_PATTERNS,
                DEPLOY_PATTERNS,
                EGRESS_PATTERNS,
                FRONTEND_RELEASE_PATTERNS,
            )
        )
        if not known:
            # Unknown source/config changes receive the conservative API and
            # application-image tier instead of silently skipping coverage.
            result["api"] = True
            result["app_image"] = True
            result["full"] = True

    # For test-only PRs the actual pytest directory is more precise than
    # the subsystem. Keep image, deploy, unknown and deleted paths conservative.
    if (only_tests and test_suites and not force_full and not result["full"]
            and not any(result[k] for k in ("deploy", "embedding", "app_image"))):
        result["tests_only"] = True
        for suite in test_suites:
            result["test_" + suite] = True
    if force_full:
        result.update({category: True for category in CATEGORIES if category != "embedding"})
        result["app_image"] = True
    return result


def suites_for(tiers: dict, full: bool = False) -> list[str]:
    if tiers.get("tests_only") and not (full or tiers["full"]):
        return [name for name in ("contracts", "portable", "postgres", "data", "browser", "egress")
                if tiers.get("test_" + name)]
    selected = []
    if not tiers["docs_only"] or tiers["full"] or full:
        selected.append("contracts")
    if tiers["api"] or tiers["deploy"] or tiers["data"] or tiers["embedding"] or tiers["full"]:
        selected.extend(["portable", "postgres"])
    elif tiers.get("phone"):
        selected.append("portable")
    if tiers["data"] or tiers["full"]:
        selected.append("data")
    if tiers["ui"] or tiers["full"]:
        selected.extend(["browser", "first-screen", "frontend"])
    if tiers["egress"] or tiers["full"]:
        selected.append("egress")
    if tiers["desktop"] or full:
        selected.append("desktop")
    return selected


def changed_files(base: str, head: str, repository: Path) -> list[str]:
    completed = subprocess.run(
        # A rename is an old-path deletion plus a new-path addition: both risk
        # tiers must run. NUL separation preserves whitespace and non-ASCII names.
        ["git", "diff", "--name-only", "--no-renames", "-z", base, head, "--"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return [path for path in completed.stdout.split("\0") if path]


def _write_github_output(values: dict[str, bool], output_path: str) -> None:
    with Path(output_path).open("a", encoding="utf-8") as handle:
        for key, value in values.items():
            handle.write(f"{key}={'true' if value else 'false'}\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--event", default=os.getenv("GITHUB_EVENT_NAME", "local"))
    parser.add_argument("--repository", type=Path, default=Path.cwd())
    parser.add_argument("--files", nargs="*")
    parser.add_argument("--github-output", default=os.getenv("GITHUB_OUTPUT", ""))
    args = parser.parse_args()

    paths = args.files
    if paths is None:
        if not args.base:
            parser.error("--base is required when --files is not provided")
        paths = changed_files(args.base, args.head, args.repository)

    # Never truncate mixed changes to GitHub's path filter limit. Only an
    # exact Git diff containing documentation alone skips release publication.
    docs_push = args.event == "push" and paths and all(_matches(p, DOC_PATTERNS) for p in paths)
    force_full = args.event in {"push", "schedule", "workflow_dispatch"} and not docs_push
    values = classify(paths, force_full=force_full, app=args.repository.resolve() / "App")
    if docs_push:
        values = dict.fromkeys(values, False) | {"docs_only": True}
    if args.event in {"schedule", "workflow_dispatch"}:
        values.update(embedding=True, desktop=True)
    for suite in suites_for(values):
        values[f"run_{suite.replace('-', '_')}"] = True
    if args.github_output:
        _write_github_output(values, args.github_output)
    print(json.dumps({"files": paths, **values}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
