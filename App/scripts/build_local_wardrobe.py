"""Offline derivatives for a private wardrobe, never a product stage release.

Each input row names one specific conversational costume from the local art library.
The reference package supplies identity, facial timelines for matching meshes
of the same character and four additive cues. No image, controller module,
source directory path or approval seal is imported from another look.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
from pathlib import Path

from PIL import Image

if __package__:
    from . import build_spine_stage_assets as assets, wardrobe_face
    from .preview_wardrobe import VERSION, OBJECT
else:
    import build_spine_stage_assets as assets
    import wardrobe_face
    from preview_wardrobe import VERSION, OBJECT


APP = Path(__file__).resolve().parents[1]
ROOT = APP / "runtime" / "wardrobe"
REQUIRE = assets.require
SCHEMA = "snow.local-wardrobe/1"
STEM = re.compile(r"(?:sp_)?girl(\d{3})[abc]?(?:_\d{2})?", re.IGNORECASE)
LIMIT = 16 * 1024 * 1024


def read(root: Path, ref: dict) -> bytes:
    path = assets.safe_path(root, ref["path"])
    raw = assets.read_checked(path, ref["sha256"])
    REQUIRE(len(raw) == ref["bytes"], "descriptor size mismatch")
    return raw


def put(public: Path, raw: bytes, ext: str = "json") -> dict:
    sha = assets.digest(raw)
    name = f"objects/{sha}.{ext}"
    REQUIRE(re.fullmatch(OBJECT, name) and 0 < len(raw) <= LIMIT, "invalid wardrobe object")
    path = assets.safe_path(public, name)
    if path.exists():
        assets.read_checked(path, sha)
    else:
        assets.write_new(path, raw)
    return {"path": name, "bytes": len(raw), "sha256": sha}


def put_json(public: Path, value) -> dict:
    return put(public, assets.json_bytes(value))


def load_inputs(r: Path, row: dict) -> tuple[dict, dict, bytes, dict]:
    """Only the single-page conversation atlas for the indicated person is eligible."""
    model = row["model"]
    match = STEM.fullmatch(model)
    REQUIRE(match and match.group(1) == row["gameId"] and row["gameId"] in assets.GAME_IDS,
            "unexpected costume identity")
    directory = model.lower().removeprefix("sp_")
    gown = "02" if row["gameId"] == "007" else "01"
    REQUIRE(directory != "girl" + row["gameId"] + "_" + gown, "base gown already has its own renderer")
    source = {}
    for kind, suffix in (("skeleton", "json"), ("atlas", "atlas"), ("texture", "png")):
        parent = ("art_spine/Hero/" + directory + "/Textures" if kind == "texture"
                  else "spine_data/Hero/" + directory)
        path = assets.safe_path(r, parent + "/" + model + "." + suffix)
        source[kind] = assets.read_checked(path, row["sha256"][kind])
    rig = json.loads(source["skeleton"])
    raw = source["texture"]
    with Image.open(io.BytesIO(raw)) as image:
        REQUIRE(image.format == "PNG" and image.width == image.height and image.width in (1972, 2048),
                "unsupported page")
        size = image.width
        if size < 2048:
            # Pad only the right/bottom. Coordinates of existing attachments stay exact.
            padded = Image.new("RGBA", (2048, 2048))
            padded.paste(image.convert("RGBA"), (0, 0))
            stream = io.BytesIO()
            padded.save(stream, format="PNG")
            raw = stream.getvalue()
    atlas = assets.parse_atlas(source["atlas"].decode("utf-8-sig"), expected_size=size)
    REQUIRE(atlas["page"].lower() == model.lower() + ".png", "mismatched atlas")
    assets.validate_skeleton(rig, atlas)
    return rig, atlas, raw, {key: assets.digest(value) for key, value in source.items()}


def bake_texture(cache: Path, raw: bytes) -> tuple[bytes, str, dict]:
    """Immutable content cache, shared by candidate iterations, outside all served folders."""
    token = assets.digest(raw + assets.json_bytes([assets.ENCODING, assets.THRESHOLDS, 1]))
    info = assets.safe_path(cache, token + ".json")
    if info.exists():
        saved = json.loads(assets.read_checked(info))
        return read(cache, saved["object"]), saved["ext"], saved["report"]
    data, ext, report = assets.texture_derivative(raw, 2048)
    obj = put(cache, data, ext)
    assets.write_new(info, assets.json_bytes({"ext": ext, "report": report, "object": obj}))
    return data, ext, report


def precache(source: Path, rows: list) -> None:
    for i, row in enumerate(rows, 1):
        _, _, raw, _ = load_inputs(source, row)
        bake_texture(ROOT / "derived", raw)
        print(f"Texture {i}/{len(rows)}", flush=True)

# Only looping dialogue poses. A one-shot pose or a summon animation is not a safe
# substitute for an idle loop. Pick a native expression or fall back to the base pose.
POSES = {
    "neutral": "",
    "gentle_smile": "weixiao smile xiao zhaopaixiao",
    "happy": "kaixin kaixn yuyue xiao xingfen weixiao smile zhaopaixiao",
    "amused": "xiao chixiao yuyue kaixin weixiao smile",
    "teasing": "deyi chixiao xiao weixiao smile",
    "relieved": "weixiao smile tanqi xiao",
    "serious": "yansu jianding renzheng jingti lengdan",
    "focused": "jianding renzheng yansu jingti",
    "thinking": "sikao chenmo kunrao yansu",
    "confused": "kunhuo kunrao hanhan ganga jingya",
    "skeptical": "jingti xianqi lengdan yansu",
    "concerned": "danxin jinzhang kunrao buan youchou weiqu",
    "surprised": "jingya chidai shishen",
    "embarrassed": "haixiu haixiu1 haixiu01 haixiu2 lianhong xiu ganga",
    "sad": "beishang sad aishang luomo diluo weiqu kuqi leiyan youchou",
    "disappointed": "luomo diluo kuxiao youchou weiqu beishang sad xuruo",
    "annoyed": "xiunao xiunu nuyi shengqi nu duzui yinchen yansu",
    "angry": "fennu shengqi nu nuyi xiunu yinchen yansu",
}
CUES = {"lean_in", "startle", "recoil", "tremble"}


def map_expressions(rig: dict, neutral: str, game_id: str, faces=None) -> tuple[dict, bool]:
    clips = rig["animations"]
    REQUIRE(neutral in clips and neutral.lower().endswith("_stand"), "no conversational idle")
    options = {}
    for name in clips:
        match = re.fullmatch(r"(?:sp_)?girl[a-z0-9_]+_stand_([a-z0-9]+)", name.lower())
        if match:
            options.setdefault(match[1], name)
    expressions = {}
    for expression, priorities in POSES.items():
        loop = next((options[k] for k in priorities.split() if k in options), neutral)
        expressions[expression] = {"loop": loop}
    talking = set()
    for bone in rig["bones"]:
        if "talk" in bone["name"].lower() or bone.get("parent") in talking:
            talking.add(bone["name"])
    slots = {slot["name"] for slot in rig["slots"] if slot["bone"] in talking}
    enabled = bool(slots) and game_id not in ("007", "015")
    # Speech always uses this exact look. Only a compatible expression layer
    # from the same actor is added, with a neutral fallback per missing region.
    extra = wardrobe_face.add_faces(rig, game_id, expressions, faces or {}, enabled)
    chosen = {spec["loop"] for spec in expressions.values()}
    rig["animations"] = {name: {k: v for k, v in clips[name].items() if k != "events"} for name in sorted(chosen)}
    rig["animations"].update(extra)
    if faces and wardrobe_face.add_lip_cycle(rig, game_id, expressions):
        enabled = True
    for field in ("images", "audio", "hash"):
        rig["skeleton"].pop(field, None)
    rig.pop("events", None)
    return expressions, enabled


def map_cues(reference: dict, rig: dict, remap: dict) -> dict:
    """Transfer small local bone deltas only along the same pelvis-to-head chain."""
    parents = {b["name"]: b.get("parent") for b in rig["bones"]}
    REQUIRE(len(parents) == len(rig["bones"]) and set(reference["motions"]) == CUES,
            "ambiguous bone structure")
    motions = {}
    for cue, clip in reference["motions"].items():
        REQUIRE(set(clip) == {"bones"} and len(clip["bones"]) == 5, "unexpected reaction track")
        names = [remap.get(name, name) for name in clip["bones"]]
        REQUIRE(len(set(names)) == 5 and all(name in parents for name in names), "missing motion bone")
        # Order of JSON object keys is immaterial. All five bones must be ancestors
        # of the deepest mapped bone. A similarly named sleeve or accessory is unsafe.
        def chain(name):
            seen = set()
            while name:
                REQUIRE(name in parents and name not in seen, "invalid motion hierarchy")
                seen.add(name)
                name = parents[name]
            return seen
        paths = [chain(n) for n in names]
        REQUIRE(any(set(names) <= path for path in paths), "incompatible motion hierarchy")
        REQUIRE(all(set(values) <= {"rotate", "translate", "scale", "shear"}
                    for values in clip["bones"].values()), "invalid motion keys")
        motions[cue] = {"bones": dict(zip(names, clip["bones"].values()))}
    return {
        "rules": {cue: {state: {"standard": None} for state in POSES} for cue in sorted(CUES)},
        "entry": {"characterId": reference["characterId"], "gameId": reference["gameId"],
                  "timing": reference["timing"], "motions": motions},
    }


def reference_actors(stage: Path) -> dict:
    index = json.loads(assets.read_checked(assets.safe_path(stage, "index.json")))
    REQUIRE(index["schema"] == "snow.spine.product/1" and len(index["characters"]) == 22,
            "complete base package required")
    reactions = json.loads(read(stage, index["reactions"]))
    REQUIRE(reactions["schema"] == "snow.spine.reactions/1", "unknown reaction set")
    result = {}
    for cid, ref in reactions["characters"].items():
        person = json.loads(read(stage, ref))
        REQUIRE(person["characterId"] == cid and cid in index["characters"], "reaction identity mismatch")
        person["expressionsRef"] = index["characters"][cid]
        result[person["gameId"]] = person
    REQUIRE(set(result) == set(assets.GAME_IDS), "incomplete reference identity set")
    return result


def build(source: Path, stage: Path, rows: list, version: str) -> Path:
    REQUIRE(re.fullmatch(VERSION, version) and not (ROOT / version).exists(), "invalid or existing version")
    references = reference_actors(stage)
    last_id, faces = None, {}
    draft = assets.safe_path(ROOT, version + ".incomplete")
    public = draft / "public"
    public.mkdir(exist_ok=False, parents=True)
    catalog = {"schema": SCHEMA, "version": version, "characters": {}}
    evidence = {"version": version, "humanApproval": False, "inputs": [], "stage": assets.digest((stage / "index.json").read_bytes())}
    keys = set()
    for i, row in enumerate(rows, 1):
        person = references[row["gameId"]]
        cid = person["characterId"]
        REQUIRE(row["name"] == person["name"] and row["key"] not in keys and
                re.fullmatch(r"look-[a-z0-9-]{1,36}", row["key"]), "invalid or duplicate look")
        keys.add(row["key"])
        REQUIRE(all(0 < len(row[k]) <= 26 and row[k].isprintable() for k in ("armor", "label")), "invalid label")
        rig, atlas, raw, hashes = load_inputs(source, row)
        if last_id != cid:
            cache = {}

            def checked(ref):
                if ref["sha256"] not in cache:
                    cache[ref["sha256"]] = json.loads(read(stage, ref))
                return cache[ref["sha256"]]

            faces = wardrobe_face.references(checked(person["expressionsRef"]), row["gameId"], checked)
            last_id = cid
        expressions, speech = map_expressions(rig, row["neutral"], row["gameId"], faces)
        cues = map_cues(person, rig, row.get("remap", {}))
        data, ext, report = bake_texture(ROOT / "derived", raw)
        texture = put(public, data, ext)
        texture["mediaType"] = "image/" + ext
        bootstrap, geometry = assets.derive_atlas(atlas, 2048, "texture." + ext)
        assets.validate_geometry(geometry)
        character = {
            "characterId": cid, "gameId": row["gameId"], "animation": row["neutral"],
            "skeleton": put_json(public, rig), "mapping": put_json(public, {"expressions": expressions}),
            "reaction": put_json(public, cues),
            "variants": {"2048": {"atlas": put(public, bootstrap, "atlas"),
                                  "geometry": put_json(public, geometry), "texture": texture}},
        }
        item = {"id": row["key"], "title": row["label"], "armor": row["armor"],
                "poses": len(rig["animations"]), "speaking": speech, "asset": put_json(public, character)}
        catalog["characters"].setdefault(cid, []).append(item)
        evidence["inputs"].append({"recipe": row, "digests": hashes, "texture": report,
                                   "mapped": expressions, "expressionTracks": {k: v.source for k, v in faces.items()
                                      if expressions[k].get("hold","").startswith("xj_costume_")}, "body": list(cues["entry"]["motions"]["startle"]["bones"])})
        print(f"Costume {i}/{len(rows)}", flush=True)
    REQUIRE(len(catalog["characters"]) == 22, "include every person")
    assets.write_new(draft / "inputs.json", assets.json_bytes(evidence))
    assets.write_new(draft / "catalog.json", assets.json_bytes(catalog))
    return draft


def verify_objects(public: Path, catalog: dict):
    REQUIRE(catalog["schema"] == SCHEMA and len(catalog["characters"]) == 22, "incomplete catalog")
    checked = set()
    keys = set()

    def check(ref, suffix):
        name = "objects/" + ref["sha256"] + "." + suffix
        REQUIRE(re.fullmatch(OBJECT, name) and name == ref["path"] and 0 < ref["bytes"] <= LIMIT,
                "unsafe file descriptor")
        checked.add(name)
        return read(public, ref)

    for cid, looks in catalog["characters"].items():
        REQUIRE(re.fullmatch("[a-f0-9]{12}", cid) and 0 < len(looks) <= 32, "invalid character")
        for item in looks:
            key = item["id"]
            REQUIRE(re.fullmatch(r"look-[a-z0-9-]{1,36}", key) and key not in keys, "invalid costume")
            keys.add(key)
            definition = json.loads(check(item["asset"], "json"))
            REQUIRE(definition["characterId"] == cid, "wrong character")
            check(definition["skeleton"], "json")
            mapping = json.loads(check(definition["mapping"], "json"))
            REQUIRE(set(mapping["expressions"]) == set(POSES), "missing expression")
            reactions = json.loads(check(definition["reaction"], "json"))
            REQUIRE(reactions["entry"]["characterId"] == cid and set(reactions["entry"]["motions"]) == CUES,
                    "missing reaction")
            tier = definition["variants"]["2048"]
            check(tier["atlas"], "atlas")
            check(tier["geometry"], "json")
            check(tier["texture"], {"image/png": "png", "image/webp": "webp"}[tier["texture"]["mediaType"]])
            for part, size in (("still", (1664, 1440)), ("thumbnail", (416, 360))):
                with Image.open(io.BytesIO(check(item[part], "webp"))) as frame:
                    REQUIRE(frame.format == "WEBP" and frame.size == size and frame.mode == "RGBA", "bad wardrobe frame")
                    box = frame.getchannel("A").getbbox()
                    REQUIRE(box and box[3] - box[1] > size[1] * .4, "empty wardrobe frame")
    return checked


def finish(version: str) -> Path:
    REQUIRE(re.fullmatch(VERSION, version), "invalid wardrobe version")
    target = assets.safe_path(ROOT, version)
    draft = assets.safe_path(ROOT, version + ".incomplete")
    public = draft / "public"
    catalog = json.loads(assets.read_checked(draft / "catalog.json"))
    REQUIRE(catalog["version"] == version, "wrong wardrobe build")
    for items in catalog["characters"].values():
        for item in items:
            key = item["id"]
            proof = json.loads(assets.read_checked(assets.safe_path(draft, "frames/" + key + ".json")))
            REQUIRE(proof["asset"] == item["asset"]["sha256"] and proof["idle"] and proof["talk"] == item["speaking"]
                    and set(proof["expressions"]) == set(POSES) and set(proof["reactions"]) == CUES,
                    "missing render checks")
            item.update(still=proof["still"], thumbnail=proof["thumbnail"])
    expected = verify_objects(public, catalog)
    ref = put_json(public, catalog)
    expected.add(ref["path"])
    REQUIRE({p.relative_to(public).as_posix() for p in public.rglob("*") if p.is_file()} == expected,
            "unexpected files in public output")
    assets.write_new(draft / "receipt.json", assets.json_bytes({
        "version": version, "manifest": ref, "humanApproval": False, "scope": "loopback",
        "lookCount": sum(len(items) for items in catalog["characters"].values()),
        "verifiedObjects": len(expected),
    }))
    assets.finish_directory(draft, target)
    return target


def verify_release(version: str) -> dict:
    """Recheck a finished local set, without changing the active pointer or a prior receipt."""
    REQUIRE(re.fullmatch(VERSION, version), "invalid version")
    release = assets.safe_path(ROOT, version)
    receipt = json.loads(assets.read_checked(assets.safe_path(release, "receipt.json")))
    REQUIRE(receipt["version"] == version and receipt["scope"] == "loopback", "invalid receipt")
    ref = receipt["manifest"]
    public = release / "public"
    catalog = json.loads(read(public, ref))
    REQUIRE(catalog["version"] == version and ref["path"] == "objects/" + ref["sha256"] + ".json", "wrong catalog")
    expected = verify_objects(public, catalog)
    expected.add(ref["path"])
    REQUIRE(len(expected) == receipt["verifiedObjects"], "incomplete wardrobe release")
    REQUIRE(sum(map(len, catalog["characters"].values())) == receipt["lookCount"], "unexpected wardrobe count")
    REQUIRE({p.relative_to(public).as_posix() for p in public.rglob("*") if p.is_file()} == expected,
            "unexpected files in wardrobe release")
    return receipt


def activate(version: str) -> None:
    receipt = verify_release(version)
    pointer = {"version": version, "manifest": receipt["manifest"]}
    path = assets.safe_path(ROOT, "active.json")
    tmp = assets.safe_path(ROOT, f".activate-{os.getpid()}.tmp")
    assets.write_new(tmp, assets.json_bytes(pointer))
    os.replace(tmp, path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("build", "finish", "verify", "activate"))
    parser.add_argument("version")
    parser.add_argument("--stage", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--recipes", type=Path)
    args = parser.parse_args()
    if args.operation == "build":
        if not args.recipes or not args.source or not args.stage:
            parser.error("build needs --recipes, --source and --stage")
        build(args.source.resolve(), args.stage.resolve(), json.loads(args.recipes.read_bytes()), args.version)
    elif args.operation == "finish":
        finish(args.version)
    elif args.operation == "verify":
        checked = verify_release(args.version)
        print("本机衣橱通过核验，共", checked["lookCount"], "套装束，", checked["verifiedObjects"], "个文件")
    else:
        activate(args.version)
