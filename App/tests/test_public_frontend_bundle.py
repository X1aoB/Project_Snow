from __future__ import annotations

import difflib
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.prepare_public_frontend import IDENTITY_FILE, MANIFEST_FILE, prepare, verify_bundle

APP_ROOT = Path(__file__).resolve().parents[1]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "user.name=Bundle Fixture",
            "-c",
            "user.email=bundle@invalid.local",
            *args,
        ],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
    ).stdout.strip()


def fixture_repo(directory: Path) -> Path:
    """Isolated Git index/commits; real immutable baseline objects, no shared edits."""
    repo = directory / "source"
    git(directory, "clone", "--shared", "--no-checkout", str(APP_ROOT.parent), str(repo))
    git(repo, "read-tree", "HEAD")
    # New review inputs can be tested before their integration commit. Remaining
    # source trees deliberately need not exist in this clone's working tree.
    names = [
        "config/public_frontend_release.json",
        "compat/public-0.9.6-r1.patch",
        "compat/public-0.9.6-r1.manifest.json",
        "public_frontend/robots.txt",
    ]
    for name in names:
        target = repo / "App" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((APP_ROOT / name).read_bytes())
    git(repo, "add", "--", *["App/" + name for name in names])
    git(repo, "commit", "--allow-empty", "-m", "Synthetic committed frontend selector")
    return repo


def select(repo: Path, edition: str) -> None:
    path = repo / "App/config/public_frontend_release.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["edition"] = edition
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")
    git(repo, "add", "--", "App/config/public_frontend_release.json")
    git(repo, "commit", "--allow-empty", "-m", "Synthetic selector change")


class PublicFrontendBundleTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.repo = fixture_repo(cls.root)
        select(cls.repo, "compat-096")
        cls.compat = cls.root / "compat"
        cls.compat_identity = prepare(cls.repo / "App", cls.compat)
        cls.compat_sha = git(cls.repo, "rev-parse", "HEAD")
        select(cls.repo, "current")
        cls.current = cls.root / "current"
        cls.current_identity = prepare(cls.repo / "App", cls.current)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_compat_full_tree_is_fingerprinted_and_original_patch_is_unchanged(self):
        original = (APP_ROOT / "compat/public-0.9.6.patch").read_bytes()
        self.assertEqual(
            hashlib.sha256(original).hexdigest(),
            "351c868c4b047f1775664ac964f6abb624caeba5df7b720c4af1641a66887d2d",
        )
        self.assertEqual(self.compat_identity["track"], "compat")
        self.assertEqual(self.compat_identity["version"], "compat-096-r1")
        self.assertEqual(
            verify_bundle(self.compat, expected_source_commit=self.compat_sha), self.compat_identity
        )
        self.assertIn(
            "composerDraftKey", (self.compat / "public_frontend/app.js").read_text(encoding="utf-8")
        )
        self.assertTrue((self.compat / "public_frontend/privacy/index.html").is_file())
        self.assertTrue((self.compat / "frontend/shared/immersive.css").is_file())
        self.assertTrue((self.compat / "frontend/assets/immersive/scenes/generic.svg").is_file())
        html = (self.compat / "public_frontend/index.html").read_text(encoding="utf-8")
        self.assertRegex(html, r"/app\.[0-9a-f]{16}\.js")
        self.assertRegex(html, r"/shared/immersive\.[0-9a-f]{16}\.css")
        self.assertNotIn("小吉终端", html)

    def test_current_and_compat_are_distinct_single_bundles(self):
        self.assertEqual(self.current_identity["track"], "current")
        self.assertNotEqual(self.current_identity["bundle_sha256"], self.compat_identity["bundle_sha256"])
        self.assertIn("小吉终端", (self.current / "public_frontend/index.html").read_text(encoding="utf-8"))
        self.assertEqual(
            {path.name for path in self.current.iterdir()},
            {"public_frontend", "frontend", IDENTITY_FILE, MANIFEST_FILE},
        )

    def test_current_bundle_preserves_crawler_render_exceptions(self):
        self.assertEqual(
            (self.current / "public_frontend/robots.txt").read_text(encoding="utf-8"),
            (APP_ROOT / "public_frontend/robots.txt").read_text(encoding="utf-8"),
        )
        self.assertTrue((self.current / "public_frontend/sitemap.xml").is_file())

    def test_build_is_deterministic_and_ignores_uncommitted_static_and_selector(self):
        source = self.repo / "App/public_frontend"
        source.mkdir(parents=True, exist_ok=True)
        (source / "app.js").write_text("uncommitted poison", encoding="utf-8")
        selector = self.repo / "App/config/public_frontend_release.json"
        original = selector.read_bytes()
        try:
            selector.write_text("not valid JSON", encoding="utf-8")
            again = self.root / "again"
            self.assertEqual(prepare(self.repo / "App", again), self.current_identity)
            self.assertEqual(
                (again / MANIFEST_FILE).read_bytes(), (self.current / MANIFEST_FILE).read_bytes()
            )
        finally:
            selector.write_bytes(original)

    def test_verify_rejects_tamper_missing_extra_and_wrong_source(self):
        for kind in ("tamper", "missing", "extra", "identity"):
            with self.subTest(kind=kind), TemporaryDirectory() as temporary:
                bundle = Path(temporary) / "bundle"
                shutil.copytree(self.compat, bundle)
                target = bundle / "public_frontend/app.js"
                if kind == "tamper":
                    target.write_bytes(target.read_bytes() + b"\nchanged")
                elif kind == "missing":
                    target.unlink()
                elif kind == "extra":
                    (bundle / "public_frontend/extra.js").write_bytes(b"unexpected")
                else:
                    value = json.loads((bundle / IDENTITY_FILE).read_bytes())
                    value["track"] = "current"
                    (bundle / IDENTITY_FILE).write_text(json.dumps(value), encoding="utf-8")
                with self.assertRaises(ValueError):
                    verify_bundle(bundle)
        with self.assertRaisesRegex(ValueError, "another source commit"):
            verify_bundle(self.compat, expected_source_commit="f" * 40)

    def test_verify_works_with_backend_files_but_rejects_overwrite(self):
        with TemporaryDirectory() as temporary:
            bundle = Path(temporary) / "app"
            shutil.copytree(self.compat, bundle)
            (bundle / "backend").mkdir()
            (bundle / "backend/main.py").write_text("# unrelated image code", encoding="utf-8")
            self.assertEqual(verify_bundle(bundle), self.compat_identity)
            with self.assertRaisesRegex(ValueError, "already exists"):
                prepare(self.repo / "App", bundle)

    def test_committed_delta_tampering_fails_before_output_publication(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = fixture_repo(root)
            select(repo, "compat-096")
            delta = repo / "App/compat/public-0.9.6-r1.patch"
            delta.write_bytes(delta.read_bytes() + b"\nunreviewed change\n")
            git(repo, "add", "--", "App/compat/public-0.9.6-r1.patch")
            git(repo, "commit", "-m", "Synthetic corrupted patch")
            with self.assertRaisesRegex(ValueError, "patch hash mismatch"):
                prepare(repo / "App", root / "rejected")
            self.assertFalse((root / "rejected").exists())

    def test_valid_patch_digest_cannot_hide_an_undeclared_file_change(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = fixture_repo(root)
            select(repo, "compat-096")
            target = "App/frontend/shared/immersive.css"
            before = git(repo, "show", "502ec99412bef843c37e4b31a53df8fa9faeb33c:" + target) + "\n"
            extra = "".join(
                difflib.unified_diff(
                    before.splitlines(True),
                    (before + "/* undeclared */\n").splitlines(True),
                    fromfile="a/" + target,
                    tofile="b/" + target,
                )
            )
            patch = repo / "App/compat/public-0.9.6-r1.patch"
            patch.write_bytes(patch.read_bytes() + extra.encode("utf-8"))
            manifest_path = repo / "App/compat/public-0.9.6-r1.manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            manifest["patch_sha256"] = hashlib.sha256(patch.read_bytes()).hexdigest()
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            git(
                repo,
                "add",
                "--",
                "App/compat/public-0.9.6-r1.patch",
                "App/compat/public-0.9.6-r1.manifest.json",
            )
            git(repo, "commit", "-m", "Synthetic undeclared patch target")
            with self.assertRaisesRegex(ValueError, "paths differ"):
                prepare(repo / "App", root / "rejected")
            self.assertFalse((root / "rejected").exists())
