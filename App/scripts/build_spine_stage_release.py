"""Add the approved bone reactions to a sealed stage package. Both inputs are read-only.

The base package keeps every byte except index.json, which gains one reference. Clients that do not know
the reference ignore it and keep the whole-body cues, so old and new pages can share the package.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from ops.verify_spine_release import verify  # noqa: E402


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def encode(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def build(base: Path, base_pin: str, reactions: Path, approval: dict, output: Path) -> dict:
    verify(base.resolve(), base_pin)
    source = reactions / "public"
    raw = (source / "index.json").read_bytes()
    index = json.loads(raw)
    combinations = len(index["characters"]) * len(index["motions"]) * len(index["expressions"])
    if (approval.get("schema") != "snow.spine.reaction-approval/1" or approval["candidate"] != index["candidate"]
            or approval["packageSha256"] != digest(raw) or approval["variant"] != "standard"
            or approval["combinations"] != combinations):
        raise ValueError("the approval does not cover this candidate")
    public = output / "public"
    output.mkdir(parents=True)
    shutil.copytree(base / "public", public)
    for name in ("KNOWN-ISSUES.md", "character-map.json", "texture-quality.json"):
        shutil.copyfile(base / name, output / name)

    def add(data: bytes) -> dict:
        path = public / "reactions" / f"{digest(data)}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
        return {"path": path.relative_to(public).as_posix(), "bytes": len(data), "sha256": digest(data)}

    characters = {}
    for cid, ref in index["characters"].items():
        data = (source / ref["path"]).read_bytes()
        if digest(data) != ref["sha256"] or len(data) != ref["bytes"]:
            raise ValueError(f"reaction file differs from the reviewed candidate: {cid}")
        characters[cid] = add(data)
    rules = {motion: {state: {"standard": row["standard"]} for state, row in states.items()}
             for motion, states in index["rules"].items()}
    product = json.loads((public / "index.json").read_bytes())
    product["reactions"] = add(encode({"schema": index["schema"], "candidate": index["candidate"],
                                       "reviewed": approval["packageSha256"], "rules": rules, "characters": characters}))
    (public / "index.json").write_bytes(encode(product))
    sums = "".join(f"{digest(path.read_bytes())}  {path.relative_to(public).as_posix()}\n"
                   for path in sorted(public.rglob("*")) if path.is_file())
    (output / "SHA256SUMS").write_bytes(sums.encode())
    return verify(output.resolve(), digest(sums.encode()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--base-sha256", required=True)
    parser.add_argument("--reactions", type=Path, required=True)
    parser.add_argument("--approval", type=Path, default=APP / "docs/2.0.0/MO-6/approval.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    approval = json.loads(args.approval.read_text(encoding="utf-8"))
    print(json.dumps(build(args.base, args.base_sha256, args.reactions, approval, args.output), sort_keys=True))


if __name__ == "__main__":
    main()
