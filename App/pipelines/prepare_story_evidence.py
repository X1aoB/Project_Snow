"""Reproduce the 1.4.1 position-only tables from the local reviewed snapshots."""
from __future__ import annotations

import argparse
import hashlib
import json
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from pipelines.build_story_annotations import annotations, project_rows
from pipelines.check_story_evidence import FILES, digest, source_path, verify_tables

# Review decisions index physical records in these immutable, private review files.
REVIEW_INPUTS = {
    "D2": "7d6eee54fd31b37c977580be4fca046b2423dfd0eb6ee3a64be0f21fb6905587",
    "D3": "e3de17b2eba9d3e3aef679c60958337caac3db150990e87617fdb917017f0ecd",
    "D4": "1ea3ac1259b8490818586120d9964d270692881f095cb02040ca57c6e5804169",
    "D5": "2dda9d63d5b5d42f230caef085c5734b50f07d26f1b84d425d5167846b232683",
    "D6": "364e0dadabf5c0995a0436b43bec47327d7b077bb85bc77bf45c901bd6a90ed9",
    "D10": "245f2e2bbc3a0eff687cbfb25cf075b1c6a8ad5ae3ff4f28ad9f846fc9bd2cec",
}
# Whole anchor-bounded passages may contain neutral connective lines.
D2_PASSAGES = [(1,35),(38,45),(47,74),(76,83),(86,88),(90,91),(102,115)]
D3_TONE = {234,236,293,324,336,356,359,371,374,377,388,413,414,434}
D3_RELATION = {330,349,350,396,397,428}
D10_TONE = {1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,17,19}


def load_lines(path):
    with path.open(encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def folded(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def review_decision(category, i, row):
    if category=="D10":
        return ("retain_prior_intimate_context" if i in D10_TONE else "retain_prior_other_edit", True)
    if category=="D2" and any(a<=i<=b for a,b in D2_PASSAGES):
        return "retain_intimate_scene_interval", True
    if category=="D3" and i in D3_TONE:
        return "retain_intimate_wording_difference", True
    if category=="D3" and i in D3_RELATION:
        return "retain_relationship_wording_difference", True
    return row["classification"], False


def write_json(path, obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",encoding="utf-8",newline="\n") as f:
        json.dump(obj,f,ensure_ascii=False,indent=2)
        f.write("\n")


def build(root, data, parent, target, audit, identity):
    reviewed = {}
    for name,h in REVIEW_INPUTS.items():
        path = root / "diff" / (name+".jsonl")
        with path.open("rb") as file:
            if hashlib.file_digest(file,"sha256").hexdigest()!=h:
                raise ValueError(f"{name} evidence snapshot changed; review before building")
        reviewed[name] = list(load_lines(path))
    versions = list(load_lines(root/"diff/patch_wiki_comparison.jsonl"))
    if [r for r in versions if r["classification"]=="wiki_equals_old"]!=reviewed["D10"]:
        raise ValueError("D10 and patch comparison disagree")
    raw = root/"3.6.0.215/raw"
    @lru_cache(maxsize=256)
    def table(pak, member):
        p = raw/Path(pak).stem/member
        if not p.is_file():
            p = raw/Path(pak).stem/"Content/Settings"/member
        lines = p.read_text(encoding="utf-8-sig").splitlines()
        header = lines[1].split("\t")
        return lines,header
    def verify_game(g):
        lines,header = table(g["pak"],g.get("internal_path") or g["path"])
        fields = lines[g["source_line"]-1].split("\t")
        if fields[header.index("Key")]!=g["key"] or fields[header.index("zh_CN")]!=g["raw_text"]:
            raise ValueError(f"game revision/source disagreement: {g['pak']} {g['key']}")
    @lru_cache(maxsize=128)
    def physical(path):
        return source_path(data,path).read_text(encoding="utf-8-sig").splitlines()

    changes = defaultdict(list)
    for change in load_lines(root/"3.6.0.215/normalized/patch_text_changes.jsonl"):
        before = change.get("before")
        if before and before["raw_text"]:
            key = change["table"].lower().removeprefix("all_language/"),folded(before["raw_text"])
            changes[key].append(change)
    docs = defaultdict(list)
    attributed = {(r["page_id"],r["canonical_url"],r["source_content_hash"]) for r in load_lines(parent/"ATTRIBUTION.jsonl")}
    for d in load_lines(parent/"lakehouse/documents.jsonl"):
        if (d["page_id"],d["canonical_url"],d["source_content_hash"]) in attributed:
            docs[d["local_path"]].append(d)
    entries = []
    retained = {}
    excluded = []
    for category in ("D10","D2","D3","latest"):
        rows = reviewed.get(category,[r for r in versions if r["classification"]=="wiki_equals_current"])
        for i,r in enumerate(rows,1):
            w,g = r["wiki"], r["game"]
            location = w["local_path"],w["line"]
            line = physical(location[0])[location[1]-1]
            if category in ("D10","latest"):
                verify_game(r["previous_game"])
                verify_game(g)
                target_text = r["previous_game"]["raw_text"] if category=="D10" else g["raw_text"]
                if folded(w["text"])!=folded(target_text) or folded(w["text"]) not in folded(line):
                    raise ValueError(f"patch match cannot be replayed: {location}")
            label, keep = review_decision(category,i,r)
            history = []
            for c in changes.get((g["table"].lower().removeprefix("all_language/"),folded(w["text"])),[]):
                if category=="D2":
                    if c["action"]!="removed" or not r.get("bounds"):
                        continue
                    anchors = [int(r["bounds"][side]["game"]["key"]) for side in ("before","after")]
                    if not c["key"].isdigit() or not anchors[0]<int(c["key"])<anchors[1]:
                        continue
                elif (c["key"]!=g["key"] or not c["after"]
                      or folded(c["after"]["raw_text"])!=folded(g["text"])):
                    continue
                verify_game(c["before"])
                if c["after"]:
                    verify_game(c["after"])
                history.append(c)
            if keep and location[0] in docs:
                source_text = "".join(w["text"].split())
                if not any(source_text in "".join(doc["text"].split()) for doc in docs[location[0]]):
                    raise ValueError(f"retained Wiki content absent from parent package: {location}")
                retained[location] = {"local_path":location[0],"line":location[1],"sha256":digest(line)}
            if keep and location[0] not in docs:
                excluded.append(location)
            entries.append({"category":category,"evidence_row":i,"decision":label,"retained":keep and location[0] in docs,
                            "patch_history":history, "evidence":r})
    names = {r["character_id"]:r["display_name"] for r in json.loads(identity.read_text(encoding="utf-8"))["characters"]}
    markers = annotations(reviewed,load_lines(root/"align/line_map.jsonl"),names)
    evidence_rows = []
    for w, g, tag in markers:
        member = g.get("internal_path") or g["path"]
        lines, header = table(g["pak"], member)
        source = dict(zip(header, lines[g["source_line"]-1].split("\t")))
        if source["Key"] != g["key"] or source["Flag"] != g["flag"] or source["Speaker"] != g["speaker"]:
            raise ValueError(f"game structural label disagreement: {member} {g['key']}")
        evidence_rows.append({"wiki":w,"game":g,"annotation":tag})
    approved = [(w,label) for w,g,label in markers if w["local_path"] in docs]
    excluded.extend((w["local_path"],w["line"]) for w,g,label in markers if w["local_path"] not in docs)
    annotations_out = project_rows(approved,data,docs)
    write_json(target/FILES[0],{"schema_version":1,"rows":[retained[k] for k in sorted(retained)]})
    write_json(target/FILES[1],{"schema_version":1,"rows":annotations_out})
    audit.mkdir(parents=True,exist_ok=True)
    with (audit/"source-review.jsonl").open("w",encoding="utf-8",newline="\n") as f:
        for row in entries:
            f.write(json.dumps(row,ensure_ascii=False,separators=(",",":"))+"\n")
    with (audit/"annotation-review.jsonl").open("w",encoding="utf-8",newline="\n") as f:
        for row in evidence_rows:
            f.write(json.dumps(row,ensure_ascii=False,separators=(",",":"))+"\n")
    report = verify_tables(target,data,parent/"lakehouse/documents.jsonl")
    report.update({"decisions":dict(Counter(r["decision"] for r in entries)),
                   "retained_by_category":dict(Counter(r["category"] for r in entries if r["retained"])),
                   "with_patch_history":dict(Counter(r["category"] for r in entries if r["patch_history"])),
                   "excluded_missing_attribution":excluded,
                   "annotation_kinds":dict(Counter(r["kind"] for r in annotations_out)),
                   "option_groups":len({r["group"] for r in annotations_out if r["kind"]=="option"}),
                   "page_count":len({r["local_path"] for r in [*retained.values(),*annotations_out]})})
    write_json(audit/"review-summary.json",report)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("root","data","parent","target","audit","identity"):
        p.add_argument("--"+name,type=Path,required=True)
    print(json.dumps(build(**vars(p.parse_args())),ensure_ascii=False))


if __name__ == "__main__":
    main()
