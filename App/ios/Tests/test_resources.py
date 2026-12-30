"""Resource preparation tests use private temporary directories only."""
from __future__ import annotations

import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import prepare as pack  # noqa: E402

from scripts import candidate_assets_210 as candidate  # noqa: E402


class ResourcePackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / "Prepared"
        self.base, self.spec = pack.development()

    def stage(self):
        pack.stage(self.base, self.spec, self.folder, False)

    def test_debug_is_reproducible_and_not_accepted_for_release(self):
        self.stage()
        self.stage()
        pack.check(self.folder, False)
        with self.assertRaisesRegex(ValueError, "reviewed release pack required"):
            pack.check(self.folder, True)

    def test_candidate_exports_only_supported_images_and_requires_the_same_preview(self):
        folder = Path(self.temp.name) / "candidate"
        icon = "/shared/brand/xiaoji-icon.1d1b97af9da1b7d7.png"
        logo = "/shared/brand/xiaoji-icon-192.ea68067c7e1e2c0f.png"
        files = {
            icon: (self.base / "xiaoji-icon.png").read_bytes(),
            logo: (self.base / "xiaoji-icon-192.png").read_bytes(),
            "/assets/immersive/scenes/s.0000000000000000.svg": b"svg",
            "/shared/brand/x.0000000000000000.ico": b"ico",
            "/app.0000000000000000.js": b"javascript",
        }
        for url in (icon, logo):
            path = folder / "public-ui" / candidate.asset_path(url)
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(files[url])
        source = "a" * 40
        preview = candidate.CandidateUI({"source_commit": source, "entry": "/app.0000000000000000.js"}, files)
        with patch.object(candidate, "load", return_value=preview) as load:
            base, spec = pack.candidate_210(folder, source)
            load.assert_called_once_with(folder, source)
        self.assertEqual({item["public_url"] for item in spec["assets"]}, {icon, logo})
        with self.assertRaises(ValueError):
            pack.stage(base, spec, self.folder, False, check_only=True)
        self.assertFalse(self.folder.exists())
        pack.stage(base, spec, self.folder, False)
        pack.stage(base, spec, self.folder, False, check_only=True)
        with self.assertRaisesRegex(ValueError, "debug-only"):
            pack.check(self.folder, True)
        with self.assertRaisesRegex(ValueError, "debug-only"):
            pack.stage(base, spec, self.folder, True)
        spec["candidate"]["source_commit"] = "b" * 40
        with self.assertRaisesRegex(ValueError, "different pack"):
            pack.stage(base, spec, self.folder, False, check_only=True)

    def test_corruption_and_extra_files_fail_closed(self):
        self.stage()
        path = self.folder / "Resident" / self.spec["assets"][0]["sha256"]
        original = path.read_bytes()
        path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        with self.assertRaisesRegex(ValueError, "resource mismatch"):
            pack.check(self.folder, False)
        path.write_bytes(original)
        (self.folder / "Resident/extra.js").write_text("fixture", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unexpected file"):
            pack.check(self.folder, False)

    def test_source_and_path_allowlists_apply_before_staging(self):
        for field, value in [
            ("source", "../outside.png"), ("source", "a/../../x.png"), ("source", "C:\\outside.png"),
            ("public_url", "/media//x.webp"), ("public_url", "/assets/file.png?query"),
            ("public_url", "/assets/%2e.png"), ("public_url", "/public/v2/account"),
            ("public_url", "/assets/file.js"), ("public_url", "/wardrobe/../x.json"),
            ("bytes", pack.LIMIT + 1), ("sha256", "a" * 64),
        ]:
            with self.subTest(field=field, value=value):
                sample = deepcopy(self.spec)
                sample["assets"][0][field] = value
                with self.assertRaises(ValueError):
                    pack.stage(self.base, sample, self.folder, False)
                self.assertFalse(self.folder.exists())

    def test_duplicate_paths_are_not_merged(self):
        self.spec["assets"] *= 2
        with self.assertRaisesRegex(ValueError, "duplicate path"):
            self.stage()
        self.assertFalse(self.folder.exists())

    def test_review_reference_is_not_permission_to_ship_a_development_icon(self):
        self.spec.update({"pack_version": "synthetic", "review_ref": "fixture"})
        with self.assertRaisesRegex(ValueError, "RGB icon"):
            pack.stage(self.base, self.spec, self.folder, True)
        self.assertFalse(self.folder.exists())


if __name__ == "__main__":
    unittest.main()
