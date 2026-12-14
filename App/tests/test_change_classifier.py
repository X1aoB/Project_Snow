from __future__ import annotations

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.classify_changes import changed_files, classify


class ChangeClassifierTests(TestCase):
    def test_changes_to_shared_dependencies_run_full_validation(self):
        for path in ("App/requirements.txt", "App/requirements-ci.txt"):
            tiers = classify([path])
            self.assertTrue(tiers["api"] and tiers["full"])
            self.assertFalse(tiers.get("tests_only"))

    def test_desktop_and_novel_test_only_changes_are_not_inferred_from_full_push_coverage(self):
        self.assertFalse(classify(["README.md"], force_full=True)["desktop"])
        self.assertTrue(classify(["App/client/main.js"])["desktop"])
        for path in ("App/tests/postgres/test_voice_balance.py", "App/tests/test_public_api.py"):
            tiers = classify([path])
            self.assertTrue(tiers["api"])
            self.assertFalse(tiers["full"])
            self.assertFalse(tiers["ui"])
            self.assertFalse(tiers["app_image"])

    def test_embedding_context_and_workflow_changes_validate_the_actual_image(self):
        for path in ('App/.dockerignore', 'App/scripts/prepare_embedding_context.py',
                     'App/tests/test_prepare_embedding_context.py',
                     'App/scripts/approved_embedding_baseline.py',
                     'App/tests/test_approved_embedding_baseline.py',
                     '.github/workflows/ci.yml', '.github/workflows/publish-images.yml'):
            with self.subTest(path=path):
                self.assertTrue(classify([path])['embedding'])

    def test_frontend_selection_builder_and_compatibility_changes_run_release_checks(self):
        for path in (
            "App/config/public_frontend_release.json",
            "App/scripts/prepare_public_frontend.py",
            "App/scripts/build_output.py",
            "App/scripts/fingerprint_public_frontend.py",
            "App/compat/public-0.9.6-r1.patch",
            "App/compat/public-0.9.6-r1.manifest.json",
            "App/tests/test_public_frontend_bundle.py",
        ):
            with self.subTest(path=path):
                tiers = classify([path])
                self.assertTrue(all(tiers[key] for key in ("ui", "app_image", "deploy")))
                self.assertFalse(tiers["embedding"])

    def test_typescript_source_changes_also_build_the_shipped_application(self):
        self.assertTrue(classify(["App/public_frontend_src/src/runtime.ts"])["app_image"])

    def test_browser_reliability_only_change_runs_browser_tier(self):
        for path in ("App/tests/browser/test_conversation.py", "App/tests/browser/site.py", "App/tests/test_snow_feature_logic.py"):
            with self.subTest(path=path):
                self.assertTrue(classify([path])["ui"])

    def test_dot_github_and_real_data_paths_are_classified(self):
        self.assertTrue(classify([".github/workflows/ci.yml"])["deploy"])
        for path in (
            "App/pipelines/build_graph.py",
            "App/config/public_knowledge/character_relationships.v1.json",
            "App/config/public_knowledge/character_identity.v1.json",
        ):
            self.assertTrue(classify([path])["data"])

    def test_deleted_and_renamed_paths_keep_both_risk_tiers(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args):
                return subprocess.run(
                    [
                        "git",
                        "-c",
                        "commit.gpgsign=false",
                        "-c",
                        "user.name=CI",
                        "-c",
                        "user.email=ci@example.test",
                        *args,
                    ],
                    cwd=root,
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()

            git("init")
            old = root / "App/infra/embedding_service.py"
            old.parent.mkdir(parents=True)
            old.write_text("example", encoding="utf-8")
            git("add", ".")
            git("commit", "-m", "initial")
            base = git("rev-parse", "HEAD")
            new = root / "App/public_frontend/改名 file.js"
            new.parent.mkdir(parents=True)
            old.rename(new)
            git("add", "-A")
            git("commit", "-m", "rename")
            paths = changed_files(base, "HEAD", root)
            self.assertIn("App/infra/embedding_service.py", paths)
            self.assertIn("App/public_frontend/改名 file.js", paths)
            tiers = classify(paths)
            self.assertTrue(tiers["embedding"])
            self.assertTrue(tiers["ui"])

    def test_docs_only_does_not_build_runtime_images(self) -> None:
        result = classify(["README.md", "docs/deployment.md"])
        self.assertTrue(result["docs_only"])
        self.assertFalse(result["app_image"])
        self.assertFalse(result["embedding"])

    def test_public_ui_builds_only_the_application_image(self) -> None:
        result = classify(["App/public_frontend/app.js"])
        self.assertTrue(result["ui"])
        self.assertTrue(result["app_image"])
        self.assertFalse(result["embedding"])

    def test_shared_immersive_assets_build_the_application_image(self) -> None:
        result = classify(
            [
                "App/frontend/shared/immersive.css",
                "App/frontend/assets/immersive/scenes/generic.svg",
            ]
        )
        self.assertTrue(result["ui"])
        self.assertTrue(result["app_image"])

    def test_embedding_isolated_from_application_image(self) -> None:
        result = classify(["App/infra/embedding_service.py"])
        self.assertTrue(result["embedding"])
        self.assertFalse(result["app_image"])

    def test_deployment_change_runs_deploy_contracts(self) -> None:
        for path in ("App/ops/deploy.sh", "App/tests/test_subscription_deployment.py"):
            with self.subTest(path=path):
                result = classify([path])
                self.assertTrue(result["deploy"])
                self.assertFalse(result["app_image"])

    def test_egress_proxy_inputs_run_the_real_squid_check(self) -> None:
        for path in (
            "App/infra/egress-squid.conf",
            "App/compose.prod.yml",
            "App/tests/test_egress_squid_conf.py",
            "App/tests/test_egress_squid_acl.py",
        ):
            with self.subTest(path=path):
                result = classify([path])
                self.assertTrue(result["egress"])
                self.assertFalse(result["full"])
                self.assertFalse(result["app_image"])
        self.assertTrue(classify(["App/infra/egress-squid.conf"])["deploy"])
        self.assertFalse(classify(["App/ops/deploy.sh"])["egress"])

    def test_release_artifact_digest_index_is_a_deployment_change(self) -> None:
        result = classify(["App/config/public_release_artifacts.json"])
        self.assertTrue(result["deploy"])
        self.assertFalse(result["app_image"])

    def test_root_release_helpers_are_deployment_changes(self) -> None:
        for path in (
            "App/scripts/bootstrap-release-runner.ps1",
            "App/scripts/bootstrap_release_host.py",
            "App/scripts/cloudflare_origin_firewall.py",
            "App/scripts/install_origin_tls.py",
            "App/scripts/install_release_archive.py",
            "App/config/origin-edge/origin-cert.pem",
            "App/config/origin-edge/aop-ca.pem",
            "App/infra/OriginEdge.Caddyfile",
            "App/ops/project-snow-origin-firewall.service",
            "App/ops/project-snow-origin-firewall.timer",
        ):
            with self.subTest(path=path):
                result = classify([path])
                self.assertTrue(result["deploy"])
                self.assertFalse(result["app_image"])

    def test_promotion_script_is_a_deployment_change(self) -> None:
        result = classify(["App/scripts/promote.ps1"])
        self.assertTrue(result["deploy"])
        self.assertFalse(result["app_image"])

    def test_unknown_source_change_is_conservative(self) -> None:
        result = classify(["App/new_runtime_component.py"])
        self.assertTrue(result["api"])
        self.assertTrue(result["app_image"])

    def test_main_full_gate_does_not_force_embedding_rebuild(self) -> None:
        result = classify(["App/public_frontend/sky.css"], force_full=True)
        self.assertTrue(result["full"])
        self.assertTrue(result["api"])
        self.assertTrue(result["data"])
        self.assertTrue(result["egress"])
        self.assertFalse(result["embedding"])
