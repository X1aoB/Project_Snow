"""Give the author's read-only 60 Hz tools the approved pose and actual mo.01 overlay."""

import argparse
import hashlib
import json
import os
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
DEFAULTS = ("neutral", "happy", "embarrassed", "angry")


def read(path):
    return json.loads(path.read_bytes())


def sealed(root, ref):
    path = (root / ref["path"]).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("reference outside source package")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError(f"digest mismatch {path.name}")
    return raw


def arm_probes(descs, rig):
    items = [item for desc in descs for item in desc["items"]]
    bones = {bone for item in items for bone in item.get("arms_bones", [])}
    slots = {slot for item in items for slot in item.get("arms_slots", [])}
    palms = {chain["palm"] for item in items
             for chain in item.get("arms_i6_design", {}).get("chains", []) if chain.get("palm")}
    for arm in rig["arms"]:
        bones.update(arm[key] for key in ("shoulder", "upper", "forearm"))
    if not palms:
        palms.update(arm["forearm"] for arm in rig["arms"])
    if not slots:
        raise ValueError("no visible arm slots available for the author tool")
    return {"arms_bones": sorted(bones), "arms_slots": sorted(slots),
            "arms_i6_design": {"chains": [{"palm": name} for name in sorted(palms)]}}


def prepare(reserve, assets, candidate, output):
    source = reserve / "derived/spine-expr"
    inputs = source / "actions/20261127-final-approvals-01/characters"
    public = assets / "public"
    cpublic = candidate / "public"
    index = read(cpublic / "index.json")
    roster = read(public / "index.json")["characters"]
    overlay = (APP / "public_frontend/modules/character-stage/reaction-overlay.mjs").read_text("utf-8")
    # Both author tools run controller.js in a classic Spine VM. Preserve the
    # renderer implementation verbatim except for its named ESM declarations.
    overlay = overlay.replace("export function ", "function ")
    for expression in DEFAULTS:
        review = output / "review" / expression
        review.mkdir(parents=True, exist_ok=False)
        controllers, characters = {}, []
        for cid, ref in index["characters"].items():
            actor = json.loads(sealed(cpublic, ref))
            manifest = json.loads(sealed(public, roster[cid]))
            state = "gentle_smile" if expression == "neutral" else expression
            recipe = manifest["states"][state]
            if recipe.get("cancelAdapter"):
                raise ValueError("this fixture requires the approved cancel adapter")
            desc = json.loads(sealed(public, recipe["descriptor"]))
            ctrl = recipe["controller"]
            if ctrl["sha256"] not in controllers:
                code = sealed(public, ctrl).decode("utf-8")
                end = "export default exports.I2Controller;"
                if end not in code:
                    raise ValueError("unsupported approved controller module")
                controllers[ctrl["sha256"]] = code.replace(end, "return exports.I2Controller;")
            identifier = manifest["gameId"]
            approved = read(inputs / (identifier + ".json"))
            selected = next(it for it in approved["items"] if it["state"] == state)
            skeleton = selected["skeleton"]
            sealed(source, skeleton)
            desc_refs = {s["descriptor"]["sha256"]: s["descriptor"] for s in manifest["states"].values()}
            probes = arm_probes([json.loads(sealed(public, d)) for d in desc_refs.values()],
                                read(source / "actions/20261109-independent-01/rigs" / (identifier + ".json")))
            src_item = next(it for it in desc["items"] if it["state"] == recipe["trigger"])
            items = [{"state": motion, "duration": actor["timing"][motion]["end"], **probes,
                      "face_i8_design": src_item.get("face_i8_design")}
                     for motion in index["motions"]]
            # Identical expression clock and pose, without MO, to interpret advisory flags.
            items.append({**items[0], "state": "baseline",
                          "duration": max(item["duration"] for item in items)})
            characters.append({"id": identifier, "actor": actor, "descriptor": desc,
                "skeleton": os.path.relpath(source / skeleton["path"], output).replace(os.sep, "/"),
                "controller": ctrl["sha256"], "expression": expression, "trigger": recipe["trigger"],
                "neutral_mouth": desc.get("neutral_mouth"), "items": items})
        classic = [overlay, "const factories = {};"]
        for digest, code in controllers.items():
            classic.append(f"factories['{digest}'] = (() => {{\n{code}\n}})();")
        classic.append("const rules = " + json.dumps(index["rules"]) + ";")
        classic.append("""globalThis.I2Controller = class {
  constructor(sp, data, ch) {
    this.ch = ch;
    this.actor = new factories[ch.controller](sp, data, ch.descriptor);
    this.overlay = createReactionOverlay(sp, new sp.SkeletonJson(null), data, ch.actor, rules);
  }
  trigger(motion) {
    this.motion = motion;
    if (this.ch.expression !== 'neutral') this.actor.trigger(this.ch.trigger, 0);
  }
  apply(skeleton, time) {
    this.overlay.restore();
    this.actor.apply(skeleton, 0.85 + time);
    if (this.motion !== 'baseline') this.overlay.apply(skeleton, {
      motion: this.motion, time, expression: this.ch.expression
    });
    skeleton.updateWorldTransform();
  }
};""")
        (review / "controller.js").write_text("\n".join(classic), "utf-8")
        (review / "catalog.json").write_text(json.dumps({"version": index["candidate"],
            "characters": characters}, ensure_ascii=False, separators=(",", ":")), "utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("reserve", "assets", "candidate", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    prepare(**vars(parser.parse_args()))
