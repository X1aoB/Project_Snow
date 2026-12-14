"""Package Task A's sealed poses for the product. Inputs are always read-only."""
from __future__ import annotations

import argparse
from collections import defaultdict
from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path
import re

import numpy as np
from PIL import Image
from character_webp_derivatives import ENCODING, _passes, quality_metrics

APP = Path(__file__).resolve().parents[1]
SEAL = "44ff60d3297408c9480545a1db0b3bd3ecdc1020ecd218676677445e5631adfe"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def checked(path, expected):
    raw = path.read_bytes()
    if digest(raw) != expected:
        raise ValueError(f"Input differs from its approval: {path.name}")
    return raw


def check_seal(package):
    seal = checked(package / "SHA256SUMS", SEAL)
    for line in seal.decode().splitlines():
        sha, name = line.split(maxsplit=1)
        dest = (package / name.removeprefix("*")).resolve()
        if not dest.is_relative_to(package):
            raise ValueError("Invalid seal path")
        checked(dest, sha)


def texture(raw, dims, tier):
    with Image.open(io.BytesIO(raw)) as im:
        if im.size != tuple(dims) or im.format != "PNG":
            raise ValueError("Unexpected source page")
        reference = im.convert("RGBA")
    # Accessory pages retain original detail in both tiers.
    if tier == 1024 and dims == [2048, 2048]:
        reference = reference.convert("RGBa").resize((1024, 1024), Image.Resampling.LANCZOS).convert("RGBA")
    candidate = io.BytesIO()
    reference.save(candidate, **ENCODING)
    encoded = candidate.getvalue()
    with Image.open(io.BytesIO(encoded)) as im:
        metrics = quality_metrics(np.asarray(reference), np.asarray(im.convert("RGBA")))
    if _passes(metrics):
        return encoded, "webp", metrics, reference.size
    if reference.size != tuple(dims):
        out = io.BytesIO()
        reference.save(out, "PNG")
        raw = out.getvalue()
    return raw, "png", metrics, reference.size


class Builder:
    def __init__(self, reserve, output):
        self.reserve = reserve.resolve()
        self.root = self.reserve / "derived/spine-expr"
        self.package = self.root / "actions/20261127-final-approvals-01"
        self.output = output
        self.public = output / "public"
        self.pages = {}
        self.quality = []
        self.mapping = []
        self.objects = {}

    def put(self, data, ext, directory="objects"):
        sha = digest(data)
        name = f"{directory}/{sha}.{ext}"
        if name not in self.objects:
            dest = self.public / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            self.objects[name] = {"path": name, "bytes": len(data), "sha256": sha}
        return self.objects[name]

    def source(self, record):
        f = (self.root / record["path"]).resolve()
        if not f.is_relative_to(self.reserve):
            raise ValueError("Source outside Reserve")
        return checked(f, record["sha256"])

    @lru_cache(maxsize=1)
    def catalog(self, path, sha):
        return json.loads(self.source({"path": path, "sha256": sha}))

    def page(self, entry, tier):
        key = entry["sha256"], tier
        if key not in self.pages:
            dims = [entry["width"], entry["height"]]
            raw = self.source(entry)
            data, ext, metrics, size = texture(raw, dims, tier)
            self.pages[key] = dict(file=self.put(data, ext), sourceSize=dims, size=size)
            self.quality.append(dict(source=key[0], tier=tier, format=ext, metrics=metrics))
        return self.pages[key]

    @lru_cache(maxsize=128)
    def geometry(self, path, sha):
        # Store decoded original coordinates, including odd trim offsets, alongside both tiers.
        text = self.source(dict(path=path, sha256=sha)).decode("utf-8-sig")
        regions = {}
        for page in re.split(r"\n\s*\n", text.strip().replace("\r", "")):
            lines = page.splitlines()
            name = None
            for line in lines[1:]:
                if ":" not in line:
                    name = line.strip()
                    if name in regions:
                        raise ValueError("Duplicate atlas region " + name)
                    regions[name] = {"page": lines[0].strip()}
                elif name is not None:
                    key, value = [part.strip() for part in line.split(":", 1)]
                    if key in ("xy", "size", "orig", "offset"):
                        regions[name][key] = [int(x) for x in value.split(",")]
                    if key == "rotate":
                        deg = {"true": 90, "false": 0}.get(value, value)
                        regions[name].update(degrees=int(deg), rotate=int(deg) == 90)
        data = encode({"schema":"snow.spine.atlas-geometry/1", "units":"source_pixels","regions":regions})
        name = f"geometry/{digest(data)}/atlas-geometry.json"
        target = self.public / name
        if not target.exists():
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(data)
        return {"path":name,"bytes":len(data),"sha256":digest(data)}

    @lru_cache(maxsize=12)
    def engine(self, path, sha):
        source = self.source(dict(path=path, sha256=sha))
        # A classic script's globalThis writes are local to this module, including
        # closures used by older engines. No eval or shared global controller slot.
        module = (b"const exports = Object.create(null);\n"
                  b"const I9RetimeI5 = (...args) => exports.I9RetimeI5(...args);\n"
                  b"const I10InstallShadowTiles = (...args) => exports.I10InstallShadowTiles(...args);\n"
                  b"(function(globalThis){\n" + source + b"\n})(exports);\nexport default exports.I2Controller;\n")
        return self.put(module, "mjs", "controllers")

    def speaking_recipes(self, char):
        """Read only the native speaking tracks named for this role and expression."""
        native = self.native[char["id"]]["files"]["json"]
        skeleton = json.loads(checked(self.reserve / native["path"], native["sha256"]))
        recipe_file = self.root / "recipes" / (char["id"] + ".json")
        rows = json.loads(recipe_file.read_bytes())
        talk_bones = set()
        for bone in skeleton["bones"]:
            if "talk" in bone["name"].lower() or bone.get("parent") in talk_bones:
                talk_bones.add(bone["name"])
        rig_file = self.root / "face_rig" / (char["id"] + ".json")
        face = json.loads(rig_file.read_bytes())
        rig_hash = digest(rig_file.read_bytes())
        talk_slots = set(face["groups"]["talk"]) | {s["name"] for s in skeleton["slots"] if s["bone"] in talk_bones}
        entries = {}
        for row in rows:
            if row["source_skeleton_sha256"] != native["sha256"] or row["face_rig_sha256"] != rig_hash:
                raise ValueError("Speech recipe is bound to a different face rig")
            source = row["mouth"].get("talk_source")
            if not source:
                if char["id"] not in ("007","015"):raise ValueError("Undeclared speech source")
                entries[row["state"]] = None
                continue
            raw = skeleton["animations"][source]
            clip = {"bones":{k:v for k,v in raw.get("bones",{}).items() if k in talk_bones},
                    "slots":{k:v for k,v in raw.get("slots",{}).items() if k in talk_slots},
                    "deform":{s:{k:v for k,v in slots.items() if k in talk_slots} for s,slots in raw.get("deform",{}).items()}}
            entries[row["state"]] = {"source":source,"file":self.put(encode(clip),"json")}
        return entries

    def character(self, char):
        result = {}
        speech = self.speaking_recipes(char)
        by_rig = defaultdict(list)
        for item in char["items"]:
            by_rig[item["skeleton"]["sha256"]].append(item)
        for items in by_rig.values():
            rig = json.loads(self.source(items[0]["skeleton"]))
            animations = rig.pop("animations")
            rig_file = self.put(encode(rig), "json")
            for item in items:
                p = item["playback"]
                descriptor = p["descriptor"]
                cat = descriptor["catalog"]
                desc = self.catalog(cat["path"], cat["sha256"])[descriptor["collection"]][descriptor["index"]]
                selection = [a["name"] for a in item["animations"].values() if a]
                selection.extend(clip["name"] for clip in p["clips"].values() if isinstance(clip, dict) and clip.get("name"))
                idle = desc["base_loop"]
                selection.append(idle)
                clips = {n: self.put(encode(animations[n]), "json") for n in dict.fromkeys(selection)}
                engine = p["approved_controller"]
                recipe = dict(state=item["state"], duration=item["duration"], trigger=p["trigger_state"],
                              base=idle, speech=speech[item["state"]], neutralSpeech=speech["neutral"], rig=rig_file, clips=clips, descriptor=self.put(encode(desc), "json"),
                              controller=self.engine(engine["path"],engine["sha256"]),
                              atlas=self.put(self.source(item["atlas"]), "atlas"),
                              geometry=self.put(self.source(item["geometry"]), "json") if item["geometry"] else self.geometry(item["atlas"]["path"],item["atlas"]["sha256"]),
                              pages={str(tier): {t["atlas_page"]: self.page(t, tier) for t in item["textures"]}
                                     for tier in (1024, 2048)})
                if p.get("cancel_adapter"):
                    recipe["cancelAdapter"] = self.put(self.source(p["cancel_adapter"]), "mjs", "controllers")
                result[item["state"]] = recipe
        if len(result) != 17 or char["approved"] != 17:
            raise ValueError("Incomplete character approval")
        return result

    def build(self):
        check_seal(self.package)
        manifest = json.loads((self.package / "manifest.json").read_bytes())
        if (manifest["approved"], manifest["pending"], manifest["character_count"]) != (374, 0, 22):
            raise ValueError("Approval set incomplete")
        rows = json.loads((APP / "backend/snow_app/mvp_character_registry.json").read_bytes())["characters"]
        roster = {r["display_name"]: r for r in rows if r["selector_enabled"]}
        self.output.mkdir(parents=True, exist_ok=False)
        self.public.mkdir()
        vendor = self.reserve / "prototype/site/vendor"
        license_path = "SPINE-RUNTIMES-LICENSE-3.8.95.txt"
        # The W2 registry binds both third-party files to their reviewed upstream bytes.
        from build_spine_stage_preview import RUNTIME_HASH, LICENSE_HASH
        runtime = checked(vendor / "spine-webgl-3.8.95.js", RUNTIME_HASH)
        (self.public / license_path).write_bytes(checked(vendor / license_path, LICENSE_HASH))
        (self.public / "spine-webgl-3.8.95.mjs").write_bytes(runtime + b"\nexport default spine;\n")
        self.native={row["id"]:row for row in json.loads((self.reserve/"prototype/evidence/spine_asset_manifest_draft.json").read_bytes())["entries"]}
        recipes=[self.root/"recipes"/(game_id+".json") for game_id in sorted(self.native)]
        if digest(b"".join(f.read_bytes() for f in recipes))!="8ba0921e6577e7c4f40a8668f26fe0482580e6731705c26f39d4408b3f0afcd3":
            raise ValueError("The 22 source mouth recipes changed; review their bindings")
        characters = {}
        for entry in manifest["characters"]:
            char = json.loads((self.package / entry["path"]).read_bytes())
            row = roster.get(char["name"])
            if not row or row["character_id"] in characters:
                raise ValueError("Character identity needs independent review: " + char["name"])
            cid = row["character_id"]
            print(char["id"], char["name"], flush=True)
            self.mapping.append([char["id"],char["name"],cid,row["display_name"]])
            states = self.character(char)
            characters[cid] = self.put(encode(dict(gameId=char["id"], states=states)), "json")
        index = dict(schema="snow.spine.product/1", approvals=SEAL, characters=characters)
        (self.public / "index.json").write_bytes(encode(index))
        (self.output / "texture-quality.json").write_bytes(encode(self.quality))
        (self.output / "character-map.json").write_bytes(encode(self.mapping))
        (self.output / "KNOWN-ISSUES.md").write_bytes((self.package / "KNOWN-ISSUES.md").read_bytes())
        sums = [f"{digest(f.read_bytes())}  {f.relative_to(self.public).as_posix()}" for f in sorted(self.public.rglob("*")) if f.is_file()]
        (self.output / "SHA256SUMS").write_bytes(("\n".join(sums) + "\n").encode())
        print("374 items;",len(sums),"files;",sum(f.stat().st_size for f in self.public.rglob("*") if f.is_file()),"public bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reserve", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    Builder(args.reserve, args.output.resolve()).build()
