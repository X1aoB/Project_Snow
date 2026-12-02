"""Freeze page-independent evaluation evidence with the archived RAG-4 generator."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import re
import sys
import types
from collections import Counter
from pathlib import Path


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def records(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def write(path, rows):
    payload = "".join(
        json.dumps(q, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n" for q in rows
    )
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(payload)


def units(q):
    return {key for a in q["evidence"] for k in ("wiki_ids", "game_ids", "pages") for key in a[k]}


def oral(q):
    question = q["query"]
    quoted = re.search(r"「(.+?)」", question)
    title = re.search(r"《(.+?)》", question)
    category = q["category"]
    if category in {"quote", "dependency_failure"} and quoted and "谁说过" in question:
        result = f"还记得那句“{quoted[1]}”吗，是谁说的来着？"
    elif category == "scene" and quoted:
        result = f"你当时说的“{quoted[1]}”是什么意思，还记得是哪一段吗？"
    elif category == "participants" and quoted:
        result = f"聊到“{quoted[1]}”那次，边上还有谁呀？"
    elif category == "event" and title:
        clue = question.split("中，", 1)[-1].split("之后发生了什么", 1)[0]
        result = f"还记得《{title[1]}》里{clue}那次吗，接下来呢？"
    elif category == "dated_event" and quoted:
        result = f"还记得“{quoted[1]}”那次吗，是哪天来着？"
    else:
        return None
    return {**q, "id": q["id"] + "_oral", "query": result, "wording": "oral", "base_query_id": q["id"]}


def freeze(args):
    if args.out.exists():
        raise FileExistsError("use a new freeze directory; prior gold is immutable")
    source = args.rag4.resolve()
    namespace = types.ModuleType("_archived_rag4")
    namespace.__path__ = [str(source)]
    sys.modules[namespace.__name__] = namespace
    generator = importlib.import_module("_archived_rag4.eval_gold")
    old = args.derived / "eval/gold"
    old_dev, old_hold = (records(old / (s + ".jsonl")) for s in ("dev", "holdout"))
    prohibited = set().union(*(units(q) for q in old_dev + old_hold))

    def choose(pool, dev=6, holdout=3):
        selected = []
        for category in sorted({q["category"] for q in pool}):
            used_groups = set()
            for q in sorted(
                (q for q in pool if q["category"] == category),
                key=lambda q: generator.digest("release-1.4.1/" + q["id"]),
            ):
                if units(q) & prohibited or q["group"] in used_groups:
                    continue
                used_groups.add(q["group"])
                selected.append({**q, "split": "holdout"})
                if len(used_groups) >= 5:
                    break
        return {"holdout": selected}

    generator.unique_candidates = choose
    generator.generate(args.derived, args.release, args.out)
    fresh = records(args.out / "holdout.jsonl")
    oral_dev = [v for q in old_dev if (v := oral(q))]
    oral_final = [v for q in fresh if (v := oral(q))]
    development = old_dev + oral_dev
    new_final = fresh + oral_final
    if prohibited & set().union(*(units(q) for q in new_final)):
        raise ValueError("new holdout reuses an old page or row")
    write(args.out / "development.jsonl", development)
    write(args.out / "old-holdout.jsonl", old_hold)
    write(args.out / "new-holdout.jsonl", new_final)
    report = {
        "generator_sha256": sha(source / "eval_gold.py"),
        "base": "625df63f",
        "old_gold": {s: sha(old / (s + ".jsonl")) for s in ("dev", "holdout")},
        "sets": {},
        "overlapping_pages_or_rows": 0,
    }
    for label in ("development", "old-holdout", "new-holdout"):
        path = args.out / (label + ".jsonl")
        q = records(path)
        report["sets"][label] = {
            "sha256": sha(path),
            "n": len(q),
            "categories": dict(sorted(Counter(i["category"] for i in q).items())),
            "oral": sum(i.get("wording") == "oral" for i in q),
            "pages": len({p for i in q for a in i["evidence"] for p in a["pages"]}),
        }
    (args.out / "freeze.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("derived", "rag4", "release", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    freeze(parser.parse_args())
