"""Local change selection shares the classifier used by GitHub Actions."""
from scripts import ci_suites
from scripts.classify_changes import classify


def test_hosted_and_local_tiers_on_docs_desktop_stage_unknown_and_new_tests(monkeypatch):
    # The CLI is also directly executable from scripts/ without installing a package.
    monkeypatch.syspath_prepend(str(ci_suites.APP / "scripts"))
    import run_local_checks as local
    assert local.suites_for(classify(["README.md"]), False) == []
    assert "desktop" in local.suites_for(classify(["App/client/main.js"]), False)
    assert "desktop" not in local.suites_for(classify(["App/backend/snow_app/chat.py"]), False)
    assert {"browser", "first-screen", "frontend"} <= set(local.suites_for(classify(["App/public_frontend/modules/character-stage/deep/view.mjs"]), False))
    assert set(local.suites_for(classify(["App/tests/postgres/test_new_voice.py"]))) == {"postgres"}
    for path in ("App/tests/test_deleted_unknown_in_flat_layout.py", "new.component"):
        selected = local.suites_for(classify([path]), False)
        assert {"portable", "browser", "contracts", "postgres", "data"} <= set(selected)
