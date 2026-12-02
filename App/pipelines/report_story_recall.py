"""Audit paired full responses and render the frozen 1.4.1 ranking experiment."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from .evaluate_story_recall import STORY, WIKI_RELEASE_MANIFEST
from .story_recall_metrics import jsonl, score, sha

LABELS = {
    "quote": "原台词",
    "scene": "场景",
    "event": "事件",
    "participants": "在场人物",
    "dated_event": "日期事件",
    "dependency_failure": "依赖故障",
    "costume": "时装",
    "voice": "语音",
    "persona_fact": "人设",
    "relationship": "关系",
    "current_state": "当前状态",
    "casual": "闲聊",
    "cross_character": "跨角色守卫",
}
SPLITS = [
    ("开发集", "development", "1.4.0-dev", "1.4.1-on-dev"),
    ("旧留出", "old-holdout", "1.4.0-old-holdout", "1.4.1-old-holdout"),
    ("新留出", "new-holdout", "1.4.0-new-holdout", "1.4.1-new-holdout"),
]


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def checked_runs(root, split, *directories):
    gold = root / "gold" / f"{split}.jsonl"
    digest = sha(gold)
    if digest != read(root / "gold/freeze.json")["sets"][split]["sha256"]:
        raise ValueError(f"frozen gold changed: {split}")
    ids = [r["id"] for r in jsonl(gold)]
    runs = []
    for directory in directories:
        metrics = read(root / directory / "metrics.json")
        rows = list(jsonl(root / directory / "queries.jsonl"))
        if metrics["gold_sha256"] != digest or [r["id"] for r in rows] != ids:
            raise ValueError(f"unpaired observations: {directory}")
        runs.append((metrics, rows))
    if len({m["data_sha256"] for m, _ in runs}) != 1:
        raise ValueError("data manifest differs across trials")
    return runs


def equal_response(a, b):
    return all(a[key] == b[key] for key in ("wire_bytes", "wire_sha256", "fields"))


def verify_saved_scores(root, release):
    if sha(release / "manifest.json") != WIKI_RELEASE_MANIFEST:
        raise ValueError("score reconstruction requires the frozen wiki release")
    docs = {d["document_id"]: d for d in jsonl(release / "lakehouse/documents.jsonl")}
    checked = {}
    for _, split, old, new in SPLITS:
        gold = {q["id"]: q for q in jsonl(root / "gold" / f"{split}.jsonl")}
        names = (old, new, "1.4.1-off-dev") if split == "development" else (old, new)
        for name in names:
            count = 0
            for row in jsonl(root / name / "queries.jsonl"):
                records = [docs[document_id] for document_id in row["ids"]]
                hits = [{"text": d["text"], "citation": d, "metadata": d["metadata"]} for d in records]
                recalculated = score(gold[row["id"]], hits)
                if any(row[key] != value for key, value in recalculated.items()):
                    raise ValueError(f"stored results do not reconstruct: {name}/{row['id']}")
                count += 1
            checked[name] = count
    (root / "score-reconstruction.json").write_text(
        json.dumps({"wiki_manifest_sha256": WIKI_RELEASE_MANIFEST, "checked": checked}, indent=2) + "\n",
        encoding="utf-8",
    )


def metrics_row(name, metrics):
    rank, fusion = metrics["rerank_ms"], metrics["hybrid_ms"]
    recall = " | ".join(f"{metrics[f'recall@{k}']:.3f}" for k in (1, 3, 5, 8))
    return (
        f"| {name} | {metrics['n']} | {recall} | {metrics['mrr']:.3f} "
        f"| {rank['p50']:.0f}/{rank['p95']:.0f} | {fusion['p50']:.0f}/{fusion['p95']:.0f} "
        f"| {metrics['p50_ms']:.0f}/{metrics['p95_ms']:.0f} | {metrics['deadline_overruns']} |"
    )


def outcome(unit):
    if unit["final"]:
        return "最终返回"
    if not unit["corpus"]:
        return "语料找不到符合判定的片段"
    if not unit["visible"]:
        return "角色范围外"
    if not unit["legacy_pool"]:
        return "未进入混合召回和直接资料并集"
    if unit["before_quota_rank"] is None:
        return "候选在名额排序前被过滤"
    if unit["after_first_quota"]:
        return "首次配额已选中，后续替换或意图过滤"
    if unit["before_quota_rank"] <= 8:
        return "分数前八，首次故事或来源配额排除"
    if unit.get("deferred_by_first_quota"):
        return "分数第八以后，首轮扫描到证据并因故事或来源配额暂缓"
    return "分数第八以后，首次配额后仍未入选"


def render(root):
    gold_freeze = read(root / "gold/freeze.json")
    lines = [
        "# 剧情排序离线验收",
        "",
        "使用 2026.11.23.1 的 wiki 文本、向量和角色视图。原版引擎来自 625df63f。"
        "新旧留出在开发集验收和排序锁定之后各运行一轮版本对照。",
        "",
    ]
    base, off = checked_runs(root, "development", "1.4.0-dev", "1.4.1-off-dev")
    identical = sum(equal_response(a, b) for a, b in zip(base[1], off[1], strict=True))
    lines.extend(
        [
            f"开发集关闭排序开关时，{identical}/{len(base[1])} 个完整检索响应的长度、"
            "SHA256 和逐字段 SHA256 与原版相同。响应含原生顺序与时钟字段，两版读同一确定性响应时钟。"
            "阶段与全程耗时另用真实单调时钟测量。",
            "",
            "## 汇总",
            "",
            "| 集合 / 版本 / 范围 | 题数 | R@1 | R@3 | R@5 | R@8 | MRR "
            "| 重排 P50/P95 ms | 融合 P50/P95 ms | 全程 P50/P95 ms | 全程超 3 秒 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    if identical != len(base[1]):
        raise ValueError("flag-off changed a full development response")
    breakdown, guards = [], []
    for title, split, old, new in SPLITS:
        (m0, a), (m1, b) = checked_runs(root, split, old, new)
        for field, label in (("story", "剧情"), ("oral_story", "口语剧情"), ("all", "全部探针")):
            for version, m in (("原版", m0), ("1.4.1", m1)):
                if m[field]["n"]:
                    lines.append(metrics_row(f"{title} / {version} / {label}", m[field]))
        for category, label in LABELS.items():
            if category not in m0["categories"]:
                continue
            prev, after = (m["categories"][category] for m in (m0, m1))
            breakdown.append(
                f"| {title} | {label} | {prev['n']} | {prev['recall@5']:.3f} | {after['recall@5']:.3f} "
                f"| {prev['recall@8']:.3f} | {after['recall@8']:.3f} "
                f"| {prev['mrr']:.3f} | {after['mrr']:.3f} |"
            )
        protected = [(x, y) for x, y in zip(a, b, strict=True) if x["category"] not in STORY]
        unchanged = sum(equal_response(x, y) for x, y in protected)
        guards.append(f"- {title}保护类完整响应相同 {unchanged}/{len(protected)}。")
    lines.extend(
        [
            "",
            "剧情汇总按题等权，对每题计算所需独立证据中进入前 k 条的比例。"
            "时装、语音和守卫题只在分项或全部探针中出现。",
            "",
            "## 分项",
            "",
            "| 集合 | 类别 | 题数 | 原版 R@5 | 1.4.1 R@5 | 原版 R@8 | 1.4.1 R@8 | 原版 MRR | 1.4.1 MRR |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|",
            *breakdown,
            "",
            *guards,
            "",
            "守卫类的零剧情召回可以来自按意图屏蔽剧情。保护类完整响应覆盖时装、语音、闲聊、"
            "人设、关系、当前状态和跨角色探针。新留出没有符合页面隔离条件的日期事件和闲聊探针，"
            "语音只有 1 题。旧留出共 35 道，沿用 RAG-4 的原始问法。",
            "",
            "## 同候选交错复放",
            "",
            "只使用冻结开发集，按类别和问法各选 1 题。每题从关闭开关的正常入口捕捉同一组重排输入，"
            "交替先后顺序，连续运行关/开/开/关或开/关/关/开。每个开关先取题内两次耗时的中位数，"
            "再跨题计算分位数。线程 CPU 时间可与受调度等待影响的墙钟另行比较。此复放只测排序阶段。",
            "",
            "| 范围 | 题数 | 墙钟关 P50/P95 | 墙钟开 P50/P95 "
            "| CPU 关 P50/P95 | CPU 开 P50/P95 | 同题墙钟倍数中位数 |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    paired = read(root / "paired-rerank/metrics.json")
    for key, label in (("story", "剧情"), ("guards", "守卫"), ("all", "全部")):
        m = paired[key]
        values = " | ".join(
            f"{m[f'{flag}_{unit}']['p50']:.0f}/{m[f'{flag}_{unit}']['p95']:.0f}"
            for unit in ("wall_ms", "thread_cpu_ms")
            for flag in ("off", "on")
        )
        lines.append(f"| {label} | {m['n']} | {values} | {m['median_paired_ratio_wall_ms']:.3f} |")
    lines.extend(
        [
            "",
            "## 原 70 道开发题的证据去向",
            "",
        ]
    )
    traced = list(jsonl(root / "1.4.0-quota-diagnosis/queries.jsonl"))
    observed = {row["id"]: row for row in base[1]}
    trace_differences = [row["id"] for row in traced if row["ids"] != observed[row["id"]]["ids"]]
    units = [unit for row in traced for unit in row["evidence_stages"]]
    counts = Counter(outcome(unit) for unit in units)
    no_hybrid = sum(bool(u["legacy_pool"]) and not u["incoming"] for u in units)
    lines.extend(
        [
            f"独立诊断追踪 {len(traced)} 道原题、{len(units)} 个证据单元。"
            f"其中有 {no_hybrid} 个没有进入重排入口处已过滤的混合或回退候选，角色直接资料补入后可以参与排序。"
            f"诊断与正常计时逐题核对最终文档顺序，{len(traced) - len(trace_differences)}/{len(traced)} 相同。"
            "诊断开销未计入延迟表。",
            "",
            "| 去向 | 证据单元数 |",
            "|---|---:|",
            *(f"| {key} | {count} |" for key, count in sorted(counts.items())),
            "",
            "单元可在多个切块出现。首次配额前的名次取所有符合出处和内容条件的切块中最高名次。"
            "分数第八以后的单元还可能被同故事或来源上限拦截；对这类记录无法仅凭最终名次量化某一种配额的独立影响。"
            "本轮只有 wiki 来源，两版数据相同，不能由此估计旧实验中游戏来源新增名额的独立贡献。",
            "",
            "## 封存",
            "",
        ]
    )
    lines.extend(
        f"- {name}，{s['n']} 题，SHA256 `{s['sha256']}`。" for name, s in gold_freeze["sets"].items()
    )
    lines.extend(
        [
            "",
            "每个版本目录的 metrics.json 包含完整指标，queries.jsonl 含每题返回顺序、"
            "各层证据数、响应长度和哈希。gold/freeze.json 留存生成器及旧金标哈希，rank-lock.json "
            "留存开始留出测量时的排序代码哈希，SHA256SUMS 列出本次审计输入和输出。",
        ]
    )
    report = root / "排序评测.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    paths = [
        report,
        root / "rank-lock.json",
        root / "gold/freeze.json",
        root / "paired-rerank/metrics.json",
        root / "paired-rerank/timings.jsonl",
    ]
    if (root / "score-reconstruction.json").is_file():
        paths.append(root / "score-reconstruction.json")
    if (root / "rank-equivalence.json").is_file():
        paths.append(root / "rank-equivalence.json")
    for _, split, old, new in SPLITS:
        paths.append(root / "gold" / f"{split}.jsonl")
        paths.extend(root / name / file for name in (old, new) for file in ("metrics.json", "queries.jsonl"))
    for name in ("1.4.1-off-dev", "1.4.0-quota-diagnosis"):
        paths.extend(root / name / file for file in ("metrics.json", "queries.jsonl"))
    (root / "SHA256SUMS").write_text(
        "".join(f"{sha(file)}  {file.relative_to(root).as_posix()}\n" for file in sorted(paths)),
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eval-root", type=Path, required=True)
    parser.add_argument(
        "--verify-release",
        type=Path,
        help="rescore saved result IDs against the original text without replaying retrieval",
    )
    args = parser.parse_args()
    if args.verify_release:
        verify_saved_scores(args.eval_root, args.verify_release)
    render(args.eval_root)
