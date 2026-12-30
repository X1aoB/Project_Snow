"""Offline review sheets for synthetic Chinese dialogue. No model or chat input."""
from __future__ import annotations

import argparse
import csv
import json
import random
import secrets
import sys
from collections import defaultdict
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(APP))

FIXTURES = APP / "tests" / "fixtures" / "spoken_210"
SPLITS = ("scenes", "holdout", "controls")
SITUATIONS = ("日常", "沉默", "安慰", "争执", "玩笑", "久别")
CHANNELS = ("单聊", "面对面", "群聊", "小聚", "来信")
RATINGS = ("空泛表态", "机械比较", "客服腔", "译腔", "程式化安慰", "重复开头", "重复结尾",
           "连续反问", "无视边界", "断句", "误删或改意", "编造", "角色贴合", "连贯")


def load_cases(split: str) -> list[dict[str, str]]:
    if split not in SPLITS:
        raise ValueError("Unknown fixture set")
    with (FIXTURES / f"{split}.csv").open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def control_result(case: dict[str, str]) -> str:
    """The untouched synthetic text and the result are both visible in practice."""
    from backend.snow_app import conversation_style as style

    blocks = [{"type": "message", "text": line} for line in case["before"].split("|")]
    short = style.concise_blocks(blocks, case["prompt"])
    result = style.join_fragments(short, case["prompt"])
    actual = "|".join(b["text"] for b in result)
    if actual != case["expected"]:
        raise ValueError(f"Unexpected local transformation for {case['id']}")
    return actual


def review_rows(split: str, seed: int):
    """Counterbalance each situation and decouple the assessor codes from fixture IDs."""
    rng = random.Random(seed)
    groups = defaultdict(list)
    practice = split == "controls"
    for case in load_cases(split):
        key = case["id"][0] if practice else case["situation"]
        groups[key].append(case)
    pairs = []
    flipped = rng.randrange(2)
    first = rng.randrange(2)
    for cases in groups.values():
        rng.shuffle(cases)
        order = [(first + i) % 2 for i in range(len(cases))]
        rng.shuffle(order)
        first = (first + len(cases)) % 2
        for case, collect in zip(cases, order, strict=True):
            pairs.append((case, flipped, collect))
            flipped ^= 1
    rng.shuffle(pairs)
    sheet, key_rows = [], []
    for index, (case, flipped, collect) in enumerate(pairs, 1):
        if practice:
            answers = [case["before"], control_result(case)]
            variants = ["原始合成文本", "经本地处理"]
        else:
            # The coordinator fills these from a separate approved experiment.
            # Never simulate model outputs or assign human labels in this tool.
            answers = ["", ""]
            variants = ["基线", "候选"]
        channel = case.get("channel", "合成校准")
        code = f"{split[0].upper()}{index:03d}"
        sheet.append({
            "编号": code, "角色": case.get("speaker", "未指定"), "渠道": channel,
            "上下文": "最近一次分析员发言。此刻在休息室休息，主动来信" if channel == "来信" else "分析员发言",
            "输入": case["prompt"], "A": answers[flipped], "B": answers[1 - flipped],
            **{side + label: "" for side in ("A", "B") for label in RATINGS},
            "偏好": "", "依据": "",
        })
        key_rows.append({
            "编号": code, "样例": case["id"], "类别": case.get("situation") or case["topic"],
            "观察细节": case.get("detail", ""), "A": variants[flipped], "B": variants[1 - flipped],
            "先采集": "" if practice else variants[collect],
        })
    return sheet, key_rows


def export_review(split: str, seed: int, out: Path) -> dict:
    sheet, key = review_rows(split, seed)
    out.mkdir(parents=True, exist_ok=False)  # never overwrite a filled-in review
    for name, rows in (("blind.csv", sheet), ("coordinator.csv", key)):
        with (out / name).open("x", encoding="utf-8-sig", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    summary = {"split": split, "count": len(sheet), "model_calls": 0, "human_ratings": 0}
    manifest = json.dumps({**summary, "seed": seed}, indent=2) + "\n"
    (out / "manifest.json").write_text(manifest, encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=SPLITS, default="scenes")
    parser.add_argument("--out", type=Path, required=True, help="New directory for sheet and separate key")
    parser.add_argument("--seed", type=int, help="Reproduce a coordinator's saved order")
    options = parser.parse_args()
    seed = options.seed if options.seed is not None else secrets.randbits(64)
    print(json.dumps(export_review(options.split, seed, options.out)))


if __name__ == "__main__":
    main()
