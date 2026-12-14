"""Only temporary synthetic packages; no game assets, runtime, network or user data."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("distribution", Path(__file__).resolve().parents[1] / "scripts/prepare_spine_stage_distribution.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class DistributionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name) / "App"
        self.package = self.app / "runtime/spine-stage-preview/versions/fixture"
        self.output = self.app / "runtime/spine-stage-distribution/fixture"
        self.files = {module.RUNTIME: b"synthetic runtime" + module.WRAPPER, module.NOTICE: b"synthetic license\n",
                      "preview.json": json.dumps({"version": "fixture", "developmentOnly": True, "humanApproval": False, "publicUseAuthorized": False}).encode()}
        (self.app / "docs").mkdir(parents=True)
        (self.app.parent / "LICENSE").write_bytes(b"synthetic application license\r\n")
        (self.app / "docs/spine-stage-w6-notices.md").write_bytes(b"synthetic pending draft\n")
        for name, data in self.files.items():
            target = self.package / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        self.sums()
        for name, value in [("APP", self.app), ("RUNTIME_HASH", module.sha(b"synthetic runtime")), ("LICENSE_HASH", module.sha(self.files[module.NOTICE]))]:
            p = patch.object(module, name, value); p.start(); self.addCleanup(p.stop)

    def sums(self):
        (self.package / "SHA256SUMS").write_bytes("".join(f"{module.sha((self.package/name).read_bytes())}  {name}\n" for name in sorted(self.files)).encode())

    def test_pending_output_is_immutable_and_copies_no_art(self):
        report = module.prepare(self.package, self.output)
        self.assertFalse(report["publicUseAuthorized"])
        self.assertFalse(report["humanApproval"])
        self.assertIsNone(report["rightsConclusion"])
        self.assertEqual(report["copiedArtAssets"], 0)
        self.assertEqual((self.output / "SPINE-RUNTIMES-LICENSE-3.8.95.txt").read_bytes(), self.files[module.NOTICE])
        self.assertNotIn(b"\r", (self.output / "SHA256SUMS").read_bytes())
        before = {p.name:p.read_bytes() for p in self.output.iterdir()}
        with self.assertRaises(ValueError): module.prepare(self.package, self.output)
        self.assertEqual(before, {p.name:p.read_bytes() for p in self.output.iterdir()})

    def test_tampered_notice_fails_even_if_package_hash_is_rewritten(self):
        (self.package / module.NOTICE).write_bytes(b"altered license")
        self.sums()
        with self.assertRaisesRegex(ValueError, "upstream"): module.prepare(self.package, self.output)
        self.assertFalse(self.output.exists())

    def test_modified_runtime_and_unlisted_files_are_rejected(self):
        (self.package / module.RUNTIME).write_bytes(b"modified runtime" + module.WRAPPER); self.sums()
        with self.assertRaisesRegex(ValueError, "upstream"): module.prepare(self.package, self.output)
        (self.package / module.RUNTIME).write_bytes(self.files[module.RUNTIME]); self.sums()
        (self.package / "extra.bin").write_bytes(b"unlisted")
        with self.assertRaisesRegex(ValueError, "unmanifested"): module.prepare(self.package, self.output)

    def test_preview_cannot_masquerade_as_approval_or_write_product(self):
        data=json.loads(self.files["preview.json"]); data["humanApproval"]=True
        (self.package / "preview.json").write_text(json.dumps(data)); self.sums()
        with self.assertRaisesRegex(ValueError, "unapproved"): module.prepare(self.package, self.output)
        with self.assertRaisesRegex(ValueError, "private review"): module.prepare(self.package, self.app / "public_frontend/materials")
        self.assertFalse((self.app / "public_frontend").exists())

    def test_manifest_paths_cannot_read_outside_candidate(self):
        (self.package / "SHA256SUMS").write_text("0"*64+"  ../../secret\n")
        with self.assertRaisesRegex(ValueError, "path/hash"): module.prepare(self.package, self.output)

if __name__ == "__main__":
    unittest.main()
