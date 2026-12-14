from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from scripts.install_origin_tls import origin_tls_bundle_sha256
from scripts.release_manifest import create_manifest


class ReleaseManifestTests(TestCase):
    def test_version_freeze_rejects_drift_on_either_side(self):
        from scripts.release_manifest import read_public_versions
        read = Path.read_text
        for filename in ("public.env.example", "public_frontend_release.json"):
            def changed(path, *args, **kwargs):
                text = read(path, *args, **kwargs)
                return text.replace("2.0.0", "2.0.1") if path.name == filename else text
            with patch.object(Path, "read_text", changed), self.assertRaisesRegex(ValueError, "frozen"):
                read_public_versions(Path(__file__).resolve().parents[1])

    def test_manifest_records_immutable_runtime_inputs(self) -> None:
        app_root = Path(__file__).resolve().parents[1]
        frontend = {"track": "compat", "version": "compat-096-r1", "bundle_sha256": "d" * 64}
        # This existing test covers real deployment configuration inputs. The
        # committed-source bundle reconstruction has separate fault tests.
        with patch("scripts.release_manifest.read_frontend_binding", return_value=frontend) as binding:
            manifest = create_manifest(
                commit_sha="a" * 40,
                public_image="ghcr.io/x1aob/project_snow-public",
                public_digest="sha256:" + "b" * 64,
                embedding_image="ghcr.io/x1aob/project_snow-embedding",
                embedding_digest="sha256:" + "c" * 64,
                app_root=app_root,
            )
        binding.assert_called_once_with(app_root, commit_sha="a" * 40, frontend_bundle=None)
        self.assertEqual(manifest["frontend"], frontend)
        self.assertEqual(manifest["schema_version"], "project-snow-release-1")
        self.assertEqual(manifest["app_version"], "2.0.0")
        self.assertEqual(manifest["data_version"], "2026.12.01.1")
        self.assertEqual(manifest["media_version"], "2026.10.18.character.webp92.2")
        self.assertEqual(manifest["sticker_version"], "2026.08.19.sticker.1")
        self.assertEqual(set(manifest["release_artifacts"]), {"data", "avatar", "sticker"})
        self.assertEqual(
            manifest["release_artifacts"]["data"]["version"],
            manifest["data_version"],
        )
        self.assertEqual(
            manifest["release_artifacts"]["avatar"]["version"],
            manifest["media_version"],
        )
        self.assertEqual(
            manifest["release_artifacts"]["sticker"]["version"],
            manifest["sticker_version"],
        )
        for kind, artifact in manifest["release_artifacts"].items():
            self.assertRegex(artifact["manifest_sha256"], r"^[0-9a-f]{64}$", kind)
            if kind != "data":
                self.assertRegex(artifact["checksums_sha256"], r"^[0-9a-f]{64}$", kind)
        self.assertEqual(manifest["migration_heads"], ["20261213_0018"])
        self.assertTrue(manifest["runtime_capabilities"]["request_blocks"])
        self.assertEqual(manifest["application"]["digest"], "sha256:" + "b" * 64)
        self.assertEqual(
            set(manifest["configuration_sha256"]),
            {
                "compose.prod.yml",
                "infra/Caddyfile",
                "infra/OriginEdge.Caddyfile",
                "config/origin-edge/origin-cert.pem",
                "config/origin-edge/aop-ca.pem",
                "scripts/install_origin_tls.py",
                "scripts/cloudflare_origin_firewall.py",
                "ops/project-snow-origin-firewall.service",
                "ops/project-snow-origin-firewall.timer",
                "infra/egress-squid.conf",
                "infra/neo4j-entrypoint.sh",
                "infra/postgres/postgresql.conf",
                "infra/public-api.Dockerfile",
                "requirements-public.txt",
            },
        )
        for relative_path, recorded_digest in manifest["configuration_sha256"].items():
            actual_digest = sha256((app_root / relative_path).read_bytes()).hexdigest()
            self.assertEqual(recorded_digest, actual_digest, relative_path)
        self.assertEqual(
            set(manifest["release_control_sha256"]),
            {"ops/project-snow-release", "ops/project-snow-release.sudoers"},
        )
        for relative_path, recorded_digest in manifest["release_control_sha256"].items():
            actual_digest = sha256((app_root / relative_path).read_bytes()).hexdigest()
            self.assertEqual(recorded_digest, actual_digest, relative_path)
        tls_binding = manifest["direct_origin_tls"]
        self.assertEqual(
            set(tls_binding),
            {
                "schema_version",
                "hostname",
                "bundle_sha256",
                "origin_certificate_sha256",
                "aop_ca_sha256",
            },
        )
        self.assertEqual(tls_binding["schema_version"], "project-snow-origin-tls-1")
        self.assertEqual(tls_binding["hostname"], "snow.xiaob.dev")
        for field in (
            "bundle_sha256",
            "origin_certificate_sha256",
            "aop_ca_sha256",
        ):
            self.assertRegex(tls_binding[field], r"^[0-9a-f]{64}$", field)
        self.assertEqual(
            tls_binding["origin_certificate_sha256"],
            sha256((app_root / "config/origin-edge/origin-cert.pem").read_bytes()).hexdigest(),
        )
        self.assertEqual(
            tls_binding["aop_ca_sha256"],
            sha256((app_root / "config/origin-edge/aop-ca.pem").read_bytes()).hexdigest(),
        )
        expected_bundle_identity = sha256(
            (
                "project-snow-origin-tls-1\n"
                "snow.xiaob.dev\n"
                f"{tls_binding['origin_certificate_sha256']}\n"
                f"{tls_binding['aop_ca_sha256']}\n"
            ).encode("ascii")
        ).hexdigest()
        self.assertEqual(tls_binding["bundle_sha256"], expected_bundle_identity)
        self.assertEqual(
            tls_binding["bundle_sha256"],
            origin_tls_bundle_sha256(tls_binding["origin_certificate_sha256"], tls_binding["aop_ca_sha256"]),
        )
