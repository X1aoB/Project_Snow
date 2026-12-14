"""Test environment routing shared by Git change classification and pytest discovery."""
import fnmatch
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
SUITES = ("contracts", "portable", "data", "browser", "postgres", "egress")
DATA_PREFIXES = ("test_data_", "test_story_", "test_style_", "test_full_build_", "test_review_state_",
                 "test_character_identity_supplement", "test_mvp_22_product", "test_verified_media_")
CONTRACT_PATTERNS = ("test_*_deployment.py", "test_*_contracts.py", "test_release_*", "test_origin_*",
                     "test_install_*", "test_candidate_acceptance.py", "test_change_classifier.py",
                     "test_ci_*", "test_shared_design.py", "test_prepare_ci_runtime.py")


def suite_for(path: Path, app: Path = APP) -> str:
    relative = path.relative_to(app)
    if len(relative.parts) > 2 and relative.parts[0] == "tests" and relative.parts[1] in SUITES:
        return relative.parts[1]
    if any(fnmatch.fnmatchcase(path.name, pattern) for pattern in CONTRACT_PATTERNS):
        return "contracts"
    # Existing flat-layout tests already declare these environment contracts.
    # New tests can instead opt in by directory (tests/browser, tests/postgres).
    if path.name.startswith("test_egress_squid_"):
        return "egress"
    source = path.read_text(encoding="utf-8")
    legacy_database_fixture = any(
        line.lstrip().startswith(("from tests.test_postgres_integration import", "from tests.test_group_postgres import"))
        and "database" in line for line in source.splitlines()
    )
    if "TEST_POSTGRES_URL" in source or legacy_database_fixture:
        return "postgres"
    if "RUN_PUBLIC_E2E" in source or path.name.startswith(("test_ui_", "test_character_layered_", "test_character_webp_")):
        return "browser"
    if path.name.startswith(DATA_PREFIXES):
        return "data"
    return "portable"
