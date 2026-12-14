import json

import pytest

from ops.verify_spine_release import APPROVALS, file_hash, verify
from scripts.build_spine_stage_release import build, digest, encode


def sealed_fixture(root):
    public = root / "public"
    public.mkdir()
    (public / "fixture.json").write_text(json.dumps({"states": {str(i): {} for i in range(17)}}), encoding="utf-8")
    entry = {"path": "fixture.json", "sha256": file_hash(public / "fixture.json")}
    (public / "index.json").write_text(json.dumps({"schema": "snow.spine.product/1", "approvals": APPROVALS,
        "characters": {f"{i:012x}": entry for i in range(22)}}), encoding="utf-8")
    for name in ("SPINE-RUNTIMES-LICENSE-3.8.95.txt", "spine-webgl-3.8.95.mjs"):
        (public / name).write_text("fixture", encoding="utf-8")
    manifest = root / "SHA256SUMS"
    manifest.write_text("".join(f"{file_hash(p)}  {p.name}\n" for p in sorted(public.iterdir())),
                        encoding="utf-8", newline="\n")
    return file_hash(manifest)


def test_exact_public_spine_tree_and_seal(tmp_path):
    pin = sealed_fixture(tmp_path)
    assert verify(tmp_path, pin)["states"] == 374
    with pytest.raises(ValueError):
        verify(tmp_path, "1" * 64)
    extra = tmp_path / "public" / "internal-note.txt"
    extra.write_text("fixture", encoding="utf-8")
    with pytest.raises(ValueError, match="extra"):
        verify(tmp_path, pin)
    extra.unlink()
    (tmp_path / "public" / "fixture.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        verify(tmp_path, pin)


def reaction_fixture(root):
    """A reviewed candidate with every combination; some rows also offer a second variant."""
    motions, states = ["lean_in", "tremble", "recoil", "startle"], [f"state{i}" for i in range(18)]
    actors = root / "public" / "actors"
    actors.mkdir(parents=True)
    characters = {}
    for i in range(22):
        cid = f"{i:012x}"
        data = encode({"characterId": cid, "motions": dict.fromkeys(motions, {}), "faces": {"surprised": {}, "soft": {}}})
        (actors / f"{cid}.json").write_bytes(data)
        characters[cid] = {"path": f"actors/{cid}.json", "bytes": len(data), "sha256": digest(data)}
    rules = {m: {s: {"standard": None if s == "state1" else "surprised", "soft": "soft"} for s in states} for m in motions}
    raw = encode({"schema": "snow.spine.reactions/1", "candidate": "mo.test", "motions": motions, "expressions": states,
                  "rules": rules, "characters": characters})
    (root / "public" / "index.json").write_bytes(raw)
    return {"schema": "snow.spine.reaction-approval/1", "candidate": "mo.test", "packageSha256": digest(raw),
            "variant": "standard", "combinations": 1584}


def test_reactions_are_added_without_changing_any_approved_file(tmp_path):
    base, reactions = tmp_path / "base", tmp_path / "reactions"
    base.mkdir()
    pin = sealed_fixture(base)
    for name in ("KNOWN-ISSUES.md", "character-map.json", "texture-quality.json"):
        (base / name).write_text("{}", encoding="utf-8")
    approval = reaction_fixture(reactions)
    first = build(base, pin, reactions, approval, tmp_path / "one")
    assert first == build(base, pin, reactions, approval, tmp_path / "two")
    assert (first["reactions"], first["states"]) == (1584, 374)
    public = tmp_path / "one" / "public"
    for path in (base / "public").iterdir():
        assert path.name == "index.json" or (public / path.name).read_bytes() == path.read_bytes()
    index = json.loads((public / "index.json").read_bytes())
    ref = index.pop("reactions")
    assert index == json.loads((base / "public" / "index.json").read_bytes())
    rules = json.loads((public / ref["path"]).read_bytes())["rules"]
    assert rules["startle"]["state0"] == {"standard": "surprised"} and rules["startle"]["state1"] == {"standard": None}

    for change in ({"packageSha256": "0" * 64}, {"combinations": 352}, {"candidate": "other"}, {"variant": "soft"}):
        with pytest.raises(ValueError, match="approval"):
            build(base, pin, reactions, {**approval, **change}, tmp_path / "never")
    actor = reactions / "public" / "actors" / f"{3:012x}.json"
    actor.write_bytes(actor.read_bytes().replace(b"surprised", b"surprisee"))
    with pytest.raises(ValueError, match="reviewed candidate"):
        build(base, pin, reactions, approval, tmp_path / "changed")


def test_an_incomplete_reaction_set_fails_the_release_check(tmp_path):
    base, reactions = tmp_path / "base", tmp_path / "reactions"
    base.mkdir()
    pin = sealed_fixture(base)
    for name in ("KNOWN-ISSUES.md", "character-map.json", "texture-quality.json"):
        (base / name).write_text("{}", encoding="utf-8")
    out = tmp_path / "out"
    build(base, pin, reactions, reaction_fixture(reactions), out)
    public = out / "public"
    index = json.loads((public / "index.json").read_bytes())
    table = json.loads((public / index["reactions"]["path"]).read_bytes())

    def reseal(value):
        data = encode(value)
        (public / "reactions" / "changed.json").write_bytes(data)
        index["reactions"] = {"path": "reactions/changed.json", "bytes": len(data), "sha256": digest(data)}
        (public / "index.json").write_bytes(encode(index))
        sums = "".join(f"{file_hash(p)}  {p.relative_to(public).as_posix()}\n" for p in sorted(public.rglob("*")) if p.is_file())
        (out / "SHA256SUMS").write_bytes(sums.encode())
        return digest(sums.encode())

    assert verify(out, reseal(table))["reactions"] == 1584
    missing = {**table, "characters": dict(list(table["characters"].items())[:21])}
    no_face = json.loads(json.dumps(table))
    no_face["rules"]["startle"]["state0"]["standard"] = "absent"
    two = json.loads(json.dumps(table))
    two["rules"]["recoil"]["state0"]["soft"] = "soft"
    for value in (missing, no_face, two):
        with pytest.raises(ValueError, match="reaction"):
            verify(out, reseal(value))
