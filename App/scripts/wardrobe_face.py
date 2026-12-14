"""Retarget facial timelines, never textures, between two looks of the same actor.

A slot name alone is not an identity. For example, 008's old fenni_62 is a
head accessory while a later rig uses that name on a second lip. Match the
attachment, mesh indices, weights and the bones behind the indices first.
All generated clips are private draft data for the dressing room.
"""
from __future__ import annotations

from dataclasses import dataclass
import re


def descendants(rig, token):
    names = set()
    for bone in rig["bones"]:
        if token in bone["name"].lower() or bone.get("parent") in names:
            names.add(bone["name"])
    return names


def _shape(mesh, bones, alias):
    # Mesh coordinates are in the original attachment's local space. A different
    # bone numbering after an outfit change is fine. Different weights are not.
    uvs = mesh.get("uvs")
    if not uvs or mesh.get("type") != "mesh":
        return None
    values = mesh.get("vertices", [])
    weights = []
    if len(values) != len(uvs):
        mapped = []
        i = 0
        for _ in range(len(uvs) // 2):
            if i >= len(values) or not isinstance(values[i], int) or values[i] <= 0:
                return None
            size = values[i]
            mapped.append(size)
            i += 1
            for _ in range(size):
                if i+4 > len(values) or not isinstance(values[i], int) or not 0 <= values[i] < len(bones):
                    return None
                name = bones[values[i]]["name"]
                mapped.append(alias.get(name, name))
                weights.append((name if name not in alias else alias[name], values[i+3]))
                mapped.extend(values[i+1:i+3])
                i += 4
        if i != len(values):
            return None
        values = mapped
    return uvs, len(mesh.get("triangles", [])), values, weights


def _compatible(a, b):
    # Deforms address vertices in UV order, not the triangle draw order.
    # Exporters can retriangulate a mesh or round the bind-space coordinates.
    if not a or not b or a[0] != b[0] or a[1] != b[1] or a[3] != b[3] or len(a[2]) != len(b[2]):
        return False
    for u, v in zip(a[2], b[2]):
        if u == v:
            continue
        if isinstance(u, str) or isinstance(v, str) or abs(u-v) > .65:
            return False
    return True


def _same_transform(before, after):
    for key in ("x", "y", "rotation", "scaleX", "scaleY", "shearX", "shearY"):
        default = int(key.startswith("scale"))
        if abs(before.get(key, default) - after.get(key, default)) > .05:
            return False
    return before.get("transform", "normal") == after.get("transform", "normal")


def _attachments(rig):
    return next((s["attachments"] for s in rig["skins"] if s["name"] == "default"), {})


@dataclass
class Face:
    skeleton: dict
    groups: dict
    clip: dict
    speech: str
    source: str


def references(manifest, game_id, read):
    if manifest["gameId"] != game_id:
        raise ValueError("wardrobe expression identity mismatch")
    result = {}
    for state, recipe in manifest["states"].items():
        if recipe["state"] != state:
            raise ValueError("unexpected expression state")
        desc = read(recipe["descriptor"])
        item = next((i for i in desc["items"] if i["state"] == state), {})
        clip = recipe["clips"].get(item.get("face_animation"))
        speech = (recipe.get("speech") or {}).get("source", "")
        result[state] = Face(read(recipe["rig"]), desc["face_groups"], read(clip) if clip else {},
                             speech, clip["sha256"] if clip else "")
    return result


def _transfer(rig, reference, ids, game_id):
    source = reference.skeleton
    slot_bones = {s["name"]: s["bone"] for s in rig["slots"]}
    reference_bones = {s["name"]: s["bone"] for s in source["slots"]}
    native = {b["name"]: b for b in rig["bones"]}
    before = {b["name"]: b for b in source["bones"]}
    talk = descendants(rig, "talk")
    alias = {"close_bone": "fenni_58"} if game_id == "008" and "close_bone" not in native else {}
    parts = _attachments(rig)
    original = _attachments(source)
    compatible = set()
    for slot in ids:
        bone = slot_bones.get(slot)
        old = reference_bones.get(slot)
        if not bone or bone in talk or alias.get(old, old) != bone:
            continue
        meshes = original.get(slot, {})
        if not meshes or slot not in parts or set(meshes) != set(parts[slot]):
            continue
        for name, definition in meshes.items():
            a = _shape(definition, source["bones"], alias)
            if not _compatible(a, _shape(parts[slot][name], rig["bones"], {})):
                break
        else:
            compatible.add(slot)
    bones = {}
    for name, bone in before.items():
        n = alias.get(name, name)
        other = native.get(n)
        if not other or n in talk or not _same_transform(bone, other):
            continue
        if bone.get("parent") == other.get("parent") or n != name:
            bones[name] = n
    return compatible, bones


def _visible(timelines):
    return any(int(frame.get("color", "ffffffff")[-2:], 16) > 8
               for frame in timelines.get("color", [{}]))


def transport(rig, reference, game_id, matches):
    groups = reference.groups
    old = reference.clip
    mouth = set(groups.get("mouth", []))
    # The eyelid, pupil, highlights and clipping mask have a common blink
    # clock on the native idle. A second loop would split them mid-blink.
    slots = set().union(*(groups.get(k, []) for k in ("brow", "mouth", "fx"))) - set(groups.get("eye", []))
    key = id(reference.skeleton), frozenset(slots)
    if key not in matches:
        matches[key] = _transfer(rig, reference, slots, game_id)
    allowed, bones = matches[key]
    allowed = allowed.copy()
    # A missing smiling lip must not hide the native one. Change a mouth as
    # a complete set, or leave the entire set to its own idle expression.
    visible = {n for n, c in old.get("slots", {}).items() if n in mouth and _visible(c)}
    closed = descendants(rig, "close")
    local_lips = {s["name"] for s in rig["slots"] if s["bone"] in closed}
    hidden = set()
    if not visible or not visible <= allowed:
        allowed -= mouth
    else:
        # An inactive alternate need not have the same mesh. Hide it, never
        # apply an attachment or deform from the other rig to that slot.
        hidden = local_lips - allowed
        if game_id == "007":
            hidden |= {s["name"] for s in rig["slots"] if s["bone"] == "mouth"} - allowed
    if not allowed:
        return {}
    # Never drive the head, arm or body with a facial overlay. Only local
    # controls used by accepted areas can receive the source transform.
    owned = {s["bone"] for s in reference.skeleton["slots"] if s["name"] in allowed}
    src = old.get("deform", {}).get("default", {})
    transfer = {"slots": {k: v for k, v in old.get("slots", {}).items() if k in allowed},
                "bones": {bones[k]: v for k, v in old.get("bones", {}).items() if k in bones and k in owned},
                "deform": {"default": {k: v for k, v in src.items() if k in allowed}}}
    if transfer["slots"]:
        for name in hidden:
            transfer["slots"][name] = {"color": [{"color": "ffffff00"}]}
        return transfer
    return {}


def speech_track(rig, name):
    talk = descendants(rig, "talk")
    slots = {s["name"] for s in rig["slots"] if s["bone"] in talk}
    original = rig["animations"][name]
    return {"bones": {n: v for n, v in original.get("bones", {}).items() if n in talk},
            "slots": {n: v for n, v in original.get("slots", {}).items() if n in slots},
            "deform": {skin: {n: v for n, v in group.items() if n in slots}
                       for skin, group in original.get("deform", {}).items()}}


# This is for a rig with different topology or a one-shot with no looping
# equivalent. Use that look's own mouth switches at a stable point, without
# importing any of the body, equipment, transform or mesh channels.
def _own_mouth(rig, name):
    closed = descendants(rig, "close")
    slots = [s for s in rig["slots"] if s["bone"] in closed]
    if not slots:
        return None
    clip = rig["animations"][name].get("slots", {})
    colors = {s["name"]: clip.get(s["name"], {}).get("color", []) for s in slots}
    defaults = {s["name"]: s.get("color", "ffffffff") for s in slots}
    at = sorted(set(f.get("time", 0) for seq in colors.values() for f in seq))
    best, duration = None, .1
    for start, end in zip(at, at[1:]):
        if end - start < duration:
            continue
        current = {n: next((f["color"] for f in reversed(seq) if f.get("time", 0) <= start), defaults[n])
                   for n, seq in colors.items()}
        active = [n for n, c in current.items() if int(c[-2:], 16) > 224]
        if len(active) == 1 and int(defaults[active[0]][-2:], 16) == 0:
            duration, best = end-start, current
    if best:
        return {"slots": {n: {"color": [{"color": c}]} for n, c in best.items()}}
    return None


def add_faces(rig, game_id, expressions, sources, speaking):
    clips, matches, added = rig["animations"], {}, {}
    suffix = lambda name: re.sub(r"^(?:sp_)?girl[0-9]{3}[a-c]?(?:_[0-9]{2})?_", "", name.lower())
    native = {suffix(n): n for n in clips if re.match("^(?:sp_)?girl[0-9]", n.lower())}
    for state, value in expressions.items():
        donor = sources.get(state)
        if state == "neutral" or not donor:
            continue
        own = native.get(suffix(donor.speech)) if donor.speech else None
        if own and suffix(own).startswith("stand_"):
            value["loop"] = own
        track = transport(rig, donor, game_id, matches) if donor.clip else {}
        if track:
            key = "xj_costume_" + state
            value["hold"] = key
            added[key] = track
        elif own and not suffix(own).startswith("stand"):
            own_track = _own_mouth(rig, own)
            if own_track:
                key = "xj_local_" + state
                value["hold"] = key
                added[key] = own_track
        if (not track or not set(track["slots"]) & set(donor.groups.get("mouth", []))) and suffix(value["loop"]) == "stand":
            # Closest continuous idle for looks where the reference has a
            # different head, or an emotion whose clip exists only on the gown.
            idle = {
                "happy": "kaixin yuyue weixiao lianhong", "amused":"kaixin weixiao lianhong",
                "teasing":"deyi weixiao lianhong", "relieved":"weixiao tanqi lianhong",
                "gentle_smile":"weixiao lianhong kaixin", "surprised":"jingya hanhan haixiu lianhong",
                "confused":"hanhan sikao weiqu yansu", "embarrassed":"lianhong haixiu weiqu",
                "thinking":"sikao tanqi yansu", "serious":"shenge yansu nuyi", "focused":"shenge yansu",
                "annoyed":"nuyi yansu", "angry":"nuyi yansu", "skeptical":"nuyi sikao yansu",
                "concerned":"tanqi youchou weiqu", "sad":"tanqi youchou weiqu",
                "disappointed":"tanqi youchou weiqu",
            }.get(state, "")
            value["loop"] = next((native["stand_"+k] for k in idle.split() if "stand_"+k in native), value["loop"])
        if speaking and own and own != value["loop"]:
            key = "xj_voice_" + suffix(own)
            if key not in added:
                added[key] = speech_track(rig, own)
            value["talk_source"] = key
    return added


def add_lip_cycle(rig, game_id, mapping):
    """008's older rig has five native mouth slots but no separate speech rig.

    Use the same native open / closed pair for both variants. The replacement
    affects only slot alpha while speaking. A resting face remains untouched.
    """
    if game_id != "008":
        return False
    slots = [s for s in rig["slots"] if s["bone"] in ("fenni_58", "close_bone")]
    available = {s["name"] for s in slots if s.get("attachment") == s["name"]}
    if not {"fenni_58", "fenni_58_2", "fenni_58_4", "fenni_58_3"} <= available:
        return False
    for mood, opened, closed in (("warm", "fenni_58_4", "fenni_58"),
                                 ("cool", "fenni_58_2", "fenni_58_3")):
        name = "xj_costume_lip_" + mood
        phases = [(0, opened), (.13, opened), (.18, closed), (.26, closed),
                  (.31, opened), (.54, opened), (.59, closed), (.70, closed), (.74, opened)]
        rig["animations"][name] = {"slots": {
            s["name"]: {"color": [{"time": t, "color": "ffffffff" if active == s["name"] else "ffffff00"}
                                   for t, active in phases]} for s in slots}}
    for state, spec in mapping.items():
        cool = state in ("serious", "angry", "sad", "focused", "concerned", "annoyed", "disappointed", "confused", "surprised")
        spec["lip_cycle"] = "xj_costume_lip_" + ("cool" if cool else "warm")
        spec.pop("talk_source", None)
    for key in list(rig["animations"]):
        if key.startswith("xj_voice_"):
            del rig["animations"][key]
    return True
