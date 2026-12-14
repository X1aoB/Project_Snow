from __future__ import annotations

import copy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from scripts import build_output
from scripts import build_spine_stage_assets as assets


ATLAS = """source.png
size: 2048,2048
format: RGBA8888
filter: Linear,Linear
repeat: none
face
  rotate: true
  xy: 3, 7
  size: 35, 41
  orig: 39, 47
  offset: 3, 5
  index: -1
"""


def png(size=2048):
    stream = io.BytesIO()
    Image.new("RGBA", (size, size), (40, 80, 160, 255)).save(stream, format="PNG")
    return stream.getvalue()


def fixture(root):
    entries = []
    texture = png()
    skeleton = assets.json_bytes({"skeleton": {"spine": "3.8.86"},
        "skins": [{"name": "default", "attachments": {"face": {
            "face": {"type": "mesh", "path": "face ", "vertices": [1, 3, 5, 7]}}}}],
        "animations": {"idle": {}}})
    for gid in assets.GAME_IDS:
        suffix = "02" if gid == "007" else "01"
        directory, base = f"Girl{gid}_{suffix}", f"sp_girl{gid}_{suffix}"
        buffers = {"json": (f"output/spine_data/Hero/{directory}/{base}.json", skeleton),
                   "atlas": (f"output/spine_data/Hero/{directory}/{base}.atlas",
                             ATLAS.replace("source.png", base + ".png").encode()),
                   "texture": (f"output/art_spine/Hero/{directory}/Textures/{base}.png", texture)}
        files = {}
        for key, (relative, raw) in buffers.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
            files[key] = {"path": relative, "sha256": assets.digest(raw)}
        entries.append({"id": gid, "name": f"Synthetic {gid}", "files": files,
                        "sourcePaks": {"skeleton": "fixture.pak", "texture": "fixture.pak"},
                        "review": {"visualApproval": "pending_human"}})
    manifest = root / "source-manifest.json"
    manifest.write_bytes(assets.json_bytes({"schema": assets.SOURCE_SCHEMA, "entries": entries}))
    return manifest


class AtlasGeometryTests(TestCase):
    def test_half_pixel_rotated_trim_preserves_uv_and_world_shape(self):
        source = assets.parse_atlas(ATLAS)
        text, geom = assets.derive_atlas(source, 1024, "texture.png")
        region = geom["regions"]["face"]
        self.assertEqual(region["xy"], [1.5, 3.5])
        self.assertEqual(region["size"], [17.5, 20.5])
        self.assertEqual(region["orig"], [19.5, 23.5])
        self.assertEqual(region["offset"], [1.5, 2.5])
        self.assertTrue(region["rotate"])
        self.assertIn(b"size: 1024,1024", text)
        self.assertTrue(geom["required_before_attachment_loading"])
        self.assertEqual(geom["skeleton_scale"], 1)
        original = source["regions"]["face"]
        # Rotation swaps packed axes, not the stored original-space axes.
        for region_axis, packed_axis in ((0, 1), (1, 0)):
            self.assertEqual((region["xy"][region_axis] + region["size"][packed_axis]) / 1024,
                             (original["xy"][region_axis] + original["size"][packed_axis]) / 2048)
        for axis in (0, 1):
            width = 123.5
            self.assertEqual(region["offset"][axis] * width / region["orig"][axis],
                             original["offset"][axis] * width / original["orig"][axis])
            self.assertEqual(region["size"][axis] * width / region["orig"][axis],
                             original["size"][axis] * width / original["orig"][axis])

    def test_full_resolution_geometry_is_unchanged(self):
        atlas = assets.parse_atlas(ATLAS)
        _, geom = assets.derive_atlas(atlas, 2048, "texture.webp")
        for key in ("xy", "size", "orig", "offset"):
            self.assertEqual(geom["regions"]["face"][key], atlas["regions"]["face"][key])

    def test_numeric_rotation_is_preserved_not_coerced_to_boolean(self):
        for degrees in (0, 90, 180, 270):
            atlas = assets.parse_atlas(ATLAS.replace("rotate: true", f"rotate: {degrees}"))
            text, geom = assets.derive_atlas(atlas, 1024, "texture.png")
            self.assertIn(f"rotate: {degrees}".encode(), text)
            self.assertEqual(geom["regions"]["face"]["degrees"], degrees)
            self.assertEqual(geom["regions"]["face"]["rotate"], degrees == 90)

    def test_reject_out_of_bounds_rotation_and_bad_trim(self):
        for text in (ATLAS.replace("xy: 3, 7", "xy: 2020, 7"),
                     ATLAS.replace("offset: 3, 5", "offset: 8, 5"),
                     ATLAS.replace("size: 35, 41", "size: 0, 41")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                assets.parse_atlas(text)

    def test_missing_attachment_region_rejected(self):
        skeleton = {"skeleton": {"spine": "3.8.86"}, "skins": [{"attachments": {
            "head": {"other": {"type": "mesh"}}}}], "animations": {"idle": {}}}
        with self.assertRaisesRegex(ValueError, "missing atlas"):
            assets.validate_skeleton(skeleton, assets.parse_atlas(ATLAS))

    def test_sidecar_rejects_nonfinite_bounds_trim_and_rotation(self):
        _, valid = assets.derive_atlas(assets.parse_atlas(ATLAS), 1024, "texture.png")
        assets.validate_geometry(valid)
        for mutate in (lambda r: r.update(xy=[float("nan"), 1]),
                       lambda r: r.update(xy=[float("inf"), 1]),
                       lambda r: r.update(xy=[1020, 1020]),
                       lambda r: r.update(offset=[19, 0]),
                       lambda r: r.update(rotate=False),
                       lambda r: r.update(size=[0, 1]),
                       lambda r: r.update(orig=[True, 1])):
            geom = copy.deepcopy(valid)
            mutate(geom["regions"]["face"])
            with self.assertRaises(ValueError):
                assets.validate_geometry(geom)


class TextureTests(TestCase):
    def test_failed_webp_uses_original_png_at_2048(self):
        raw = png()
        with patch.object(assets, "_passes", return_value=False):
            content, extension, report = assets.texture_derivative(raw, 2048)
        self.assertEqual(content, raw)
        self.assertEqual(extension, "png")
        self.assertFalse(report["webp_passed"])
        self.assertFalse(report["browser_render_verified"])

    def test_mobile_png_fallback_has_exact_dimensions_and_alpha(self):
        with patch.object(assets, "_passes", return_value=False):
            raw, extension, report = assets.texture_derivative(png(), 1024)
        with Image.open(io.BytesIO(raw)) as image:
            self.assertEqual(image.size, (1024, 1024))
            self.assertEqual(image.getpixel((500, 500)), (40, 80, 160, 255))
        self.assertEqual(extension, "png")
        self.assertFalse(report["human_approval"])

    def test_alpha_or_visible_colour_errors_fail_gate(self):
        passing = {"alpha_max_delta": 0, "premultiplied_rgb_mae": 0,
                   "premultiplied_rgb_p99": 0, "luminance_ssim": 1}
        self.assertTrue(assets._passes(passing))
        for key, value in (("alpha_max_delta", 1), ("premultiplied_rgb_mae", 2.01),
                           ("premultiplied_rgb_p99", 10.01), ("luminance_ssim", .9899)):
            self.assertFalse(assets._passes({**passing, key: value}))


class BuildTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.source = self.base / "source"
        self.source.mkdir()
        self.source_manifest = fixture(self.source)
        self.output = self.base / "output"
        self.pngs = {size: png(size) for size in (1024, 2048)}
        self.codec = patch.object(assets, "texture_derivative", side_effect=lambda raw, size:
            (self.pngs[size], "png", {"webp_passed": False, "human_approval": False,
                                      "browser_render_verified": False}))
        self.codec.start()
        self.addCleanup(self.codec.stop)

    def build(self, version="fixture-1"):
        return assets.build(self.source, self.source_manifest, self.output, version)

    def test_full_build_immutable_no_runtime_and_source_unchanged(self):
        before = {p.relative_to(self.source): assets.digest(p.read_bytes()) for p in self.source.rglob("*") if p.is_file()}
        result = self.build()
        report = assets.verify(result)
        self.assertEqual(report["characters"], 22)
        self.assertEqual(report["variants"], 44)
        self.assertFalse(report["human_approval"])
        manifest = json.loads((result / "manifest.json").read_bytes())
        self.assertFalse(manifest["public_use_authorized"])
        self.assertFalse(manifest["runtime_included"])
        self.assertTrue(manifest["requires_exact_atlas_geometry"])
        self.assertEqual(before, {p.relative_to(self.source): assets.digest(p.read_bytes())
                                 for p in self.source.rglob("*") if p.is_file()})
        with self.assertRaisesRegex(ValueError, "version already exists"):
            self.build()

    def test_source_hash_change_rejected_before_output(self):
        target = next(self.source.rglob("sp_girl001_01.json"))
        target.write_bytes(target.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_persistent_windows_lock_preserves_the_verified_incomplete_build(self):
        locked = PermissionError("synthetic directory lock")
        locked.winerror = 5
        with patch.object(Path, "rename", side_effect=locked) as rename, patch.object(build_output, "sleep") as pause:
            with self.assertRaises(PermissionError):
                self.build()
        self.assertEqual(rename.call_count, 6)
        self.assertEqual(pause.call_count, 5)
        self.assertFalse((self.output / "fixture-1").exists())
        incomplete = self.output / "fixture-1.incomplete"
        reason = json.loads((incomplete / "BUILD_FAILED.json").read_bytes())
        self.assertEqual(reason["status"], "failed_not_a_candidate")
        self.assertEqual(reason["exception_type"], "PermissionError")
        self.assertTrue((incomplete / "SHA256SUMS").is_file())
        with self.assertRaisesRegex(ValueError, "version already exists"):
            self.build()

    def test_concurrent_version_is_untouched_when_a_short_lock_ends(self):
        target = self.output / "fixture-1"
        original = target / "keep"

        def finish_other_build(_delay):
            target.mkdir()
            original.write_bytes(b"existing version")

        locked = PermissionError("synthetic directory lock")
        locked.winerror = 32
        with patch.object(Path, "rename", side_effect=locked) as rename, patch.object(
                build_output, "sleep", side_effect=finish_other_build):
            with self.assertRaisesRegex(ValueError, "target appeared"):
                self.build()
        self.assertEqual(rename.call_count, 1)
        self.assertEqual(original.read_bytes(), b"existing version")
        self.assertTrue((self.output / "fixture-1.incomplete" / "BUILD_FAILED.json").is_file())

    def test_changed_source_during_build_preserves_failed_candidate(self):
        target = next(self.source.rglob("sp_girl001_01.json"))
        changed = False
        def change_source(raw, size):
            nonlocal changed
            if not changed:
                target.write_bytes(target.read_bytes() + b" ")
                changed = True
            return self.pngs[size], "png", {"webp_passed": False}
        with patch.object(assets, "texture_derivative", side_effect=change_source):
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                self.build()
        self.assertFalse((self.output / "fixture-1").exists())
        self.assertTrue((self.output / "fixture-1.incomplete" / "BUILD_FAILED.json").is_file())
        with self.assertRaisesRegex(ValueError, "version already exists"):
            self.build()

    def test_escape_wrong_roster_and_variant_rejected(self):
        original = json.loads(self.source_manifest.read_bytes())
        for mutation in (lambda d: d["entries"].pop(),
                         lambda d: d["entries"][0]["files"]["json"].update(path="../outside.json"),
                         lambda d: d["entries"][0]["files"]["json"].update(
                             path="output/spine_data/Hero/Girl001_01/sp_girl001_01_a.json")):
            d = copy.deepcopy(original)
            mutation(d)
            self.source_manifest.write_bytes(assets.json_bytes(d))
            with self.assertRaises(ValueError):
                self.build()
        self.assertFalse(self.output.exists())

    def test_output_cannot_overlap_readonly_source(self):
        with self.assertRaisesRegex(ValueError, "overlaps"):
            assets.build(self.source, self.source_manifest, self.source / "derived", "fixture-1")

    def test_unlisted_file_or_corrupt_content_rejected(self):
        result = self.build()
        extra = result / "extra.txt"
        extra.write_text("extra")
        with self.assertRaisesRegex(ValueError, "unlisted"):
            assets.verify(result)
        extra.unlink()
        item = result / "characters/001/skeleton.json"
        item.write_bytes(item.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            assets.verify(result)

    def test_safe_path_rejects_absolute_and_encoded_windows_paths(self):
        for path in ("../escape", "/escape", "C:/escape", "a\\b", "a/./b", "a//b"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                assets.safe_path(self.source, path)

    def test_rehashed_malformed_or_inconsistent_atlas_is_rejected(self):
        result = self.build()
        manifest_path = result / "manifest.json"
        original = json.loads(manifest_path.read_bytes())
        relative = original["characters"][0]["variants"][0]["assets"]["skeleton.atlas"]["path"]
        atlas_path = result / relative
        original_atlas = atlas_path.read_bytes()
        corruptions = (b"not a Spine atlas\n",
                       original_atlas.replace(b"texture.png", b"wrong.png"),
                       original_atlas.replace(b"size: 1024,1024", b"size: 2048,2048"),
                       original_atlas.replace(b"\nface\n", b"\nunknown-region\n"),
                       original_atlas.replace(b"xy: 2, 4", b"xy: 3, 4"),
                       original_atlas.replace(b"rotate: 90", b"rotate: 270"))
        for raw in corruptions:
            with self.subTest(raw=raw[:80]):
                changed = copy.deepcopy(original)
                atlas_path.write_bytes(raw)
                spec = changed["characters"][0]["variants"][0]["assets"]["skeleton.atlas"]
                spec.update(sha256=assets.digest(raw), bytes=len(raw))
                manifest_path.write_bytes(assets.json_bytes(changed))
                sums = [f"{assets.digest(p.read_bytes())}  {p.relative_to(result).as_posix()}\n"
                        for p in sorted(result.rglob("*")) if p.is_file() and p.name != "SHA256SUMS"]
                (result / "SHA256SUMS").write_text("".join(sums), encoding="utf8")
                with self.assertRaises(ValueError):
                    assets.verify(result)
