"""Validate a mo.01 review receipt and export its exact, local MO-6 selection."""

import argparse
import hashlib
import json
from pathlib import Path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate(candidate, receipt):
    public = (candidate / "public").resolve()
    index_bytes = (public / "index.json").read_bytes()
    index = json.loads(index_bytes)
    if (index.get("schema") != "snow.spine.reactions/1"
            or receipt.get("schema") != "snow.spine.reaction-review/1"
            or receipt.get("candidate") != index["candidate"]
            or receipt.get("packageSha256") != digest(index_bytes)):
        raise ValueError("回执与候选包不匹配")

    reviewed = receipt.get("decisions")
    if not isinstance(reviewed, list):
        raise ValueError("回执缺少逐项决定")
    identities = set()
    approved = {}
    actors = index["characters"]
    for character_id, ref in actors.items():
        path = (public / ref["path"]).resolve()
        if not path.is_relative_to(public):
            raise ValueError("角色包路径越界")
        data = path.read_bytes()
        if len(data) != ref["bytes"] or digest(data) != ref["sha256"]:
            raise ValueError(f"角色包校验失败 {character_id}")
        if json.loads(data).get("characterId") != character_id:
            raise ValueError(f"角色编号不匹配 {character_id}")

    for row in reviewed:
        actor, expression, motion, variant = (row.get(key) for key in
            ("characterId", "expressionState", "stageMotion", "variant"))
        key = (actor, expression, motion)
        identity = (*key, variant)
        options = index["rules"].get(motion, {}).get(expression, {})
        if (actor not in actors or row.get("characterSha256") != actors[actor]["sha256"]
                or variant not in options or "donorExpression" not in row
                or row["donorExpression"] != options[variant] or identity in identities):
            raise ValueError("回执含重复记录或无对应候选的组合")
        identities.add(identity)
        decision = row.get("decision")
        if decision not in ("approved", "needs_revision", "draft"):
            raise ValueError("无法识别的审阅决定")
        if decision == "approved":
            if key in approved:
                raise ValueError("同一组合有多个已批准变体")
            approved[key] = {"characterId": actor, "expressionState": expression,
                             "stageMotion": motion, "variant": variant}

    total = len(actors) * len(index["expressions"]) * len(index["motions"])
    return {"schema": "snow.spine.reaction-selection/1", "candidate": index["candidate"],
            "packageSha256": digest(index_bytes), "total": total,
            "fallbackCount": total - len(approved),
            "approved": [approved[key] for key in sorted(approved)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raw = args.receipt.read_bytes()
    selection = validate(args.candidate, json.loads(raw))
    selection["receiptSha256"] = digest(raw)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(selection, out, indent=2, ensure_ascii=False)
        out.write("\n")


if __name__ == "__main__":
    main()
