"""Replay representative frozen development inputs with paired AB/BA rank-stage timings."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import tempfile
import time
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import httpx

from backend.snow_app.config import Settings
from backend.snow_app.dialogue_turn import parse_turn_frame
from backend.snow_app.mvp_service import MVPService
from backend.snow_app.public_repository import PublicRuntimeRepository

from .evaluate_story_recall import STORY
from .story_recall_metrics import OfflineDependencies, jsonl, sha, write_jsonl

DEV_SHA = "bb7a38a0cb572831e04be135c5c607b4ceb1f5643756b2498a93976745248c9b"
FLAG = "PUBLIC_STORY_RECALL_RANK_V1"


def representatives(gold):
    if sha(gold) != DEV_SHA:
        raise ValueError("paired timing uses only the pre-frozen development data")
    chosen = {}
    for q in jsonl(gold):
        key = (q["category"], q.get("wording", "original"))
        order = hashlib.sha256(("1.4.1-latency/" + q["id"]).encode()).digest()
        if key not in chosen or order < chosen[key][0]:
            chosen[key] = order, q
    return [q for _, q in sorted(chosen.values(), key=lambda item: item[0])]


class RankInputReached(Exception):
    """Return the input to the original reranker before it runs."""


def capture_inputs(service, q):
    os.environ[FLAG] = "off"

    def stop(*inputs):
        raise RankInputReached(inputs)

    service._rerank_hits = stop
    try:
        service.retrieve(
            q["character_id"],
            q["query"],
            limit=8,
            costume_context=q.get("costume_context"),
            turn_frame=parse_turn_frame(q["query"]),
        )
    except RankInputReached as stop:
        return stop.args[0]
    finally:
        del service._rerank_hits
    raise RuntimeError("production retrieval did not reach its rank stage")


def pair_summary(rows):
    values = defaultdict(list)
    for row in rows:
        for flag in ("off", "on"):
            for unit in ("wall_ms", "thread_cpu_ms"):
                samples = [r[unit] for r in row["samples"] if r["flag"] == flag]
                values[f"{flag}_{unit}"].append(statistics.median(samples))
    summary = {"n": len(rows)}
    for key, seq in values.items():
        summary[key] = {
            "p50": round(statistics.median(seq), 3),
            "p95": round(sorted(seq)[math.ceil(0.95 * len(seq)) - 1], 3),
        }
    for unit in ("wall_ms", "thread_cpu_ms"):
        ratios = [b / a for a, b in zip(values[f"off_{unit}"], values[f"on_{unit}"], strict=True)]
        summary["median_paired_ratio_" + unit] = round(statistics.median(ratios), 4)
    return summary


def profile(args):
    if os.getenv("PUBLIC_DATA_ROOT") or os.getenv("SNOW_TEXT_RAG_V2"):
        raise ValueError("select the read-only original wiki release")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    sample = representatives(args.gold)
    args.out.mkdir(parents=True, exist_ok=False)
    root = args.release.resolve()
    cfg = Settings(
        data_root=root,
        runtime_root=root,
        chat_enabled=False,
        allowed_origins=[],
        embedding_model=str(args.model),
    )
    public = SimpleNamespace(
        data_version=root.name,
        qdrant_collection="local",
        qdrant_api_key="",
        embedding_url="http://embedding.invalid",
        qdrant_url="http://qdrant.invalid",
        neo4j_password="",
    )
    with tempfile.TemporaryDirectory(prefix="snow-rank-pair-") as state:
        repo = PublicRuntimeRepository(cfg, public)
        deps = OfflineDependencies(args.model, repo.vectors_path, 4)
        repo._http_client.close()
        repo._http_client = httpx.Client(transport=httpx.MockTransport(deps.handle))
        service = MVPService(cfg, repo, conversation_database_path=Path(state) / "conversations.sqlite3")
        service._model_http_client.close()
        service._runtime_documents_by_id()
        rows = []
        try:
            for index, q in enumerate(sample):
                repo.reset_request_health()
                repo._circuit_until.clear()
                deps.failure = q["category"] == "dependency_failure"
                inputs = capture_inputs(service, q)
                samples = []
                sequence = ("off", "on", "on", "off") if index % 2 == 0 else ("on", "off", "off", "on")
                for flag in sequence:
                    os.environ[FLAG] = flag
                    same_inputs = deepcopy(inputs)
                    start = time.perf_counter_ns()
                    cpu = time.thread_time_ns()
                    service._rerank_hits(*same_inputs)
                    cpu_elapsed = time.thread_time_ns() - cpu
                    elapsed = time.perf_counter_ns() - start
                    samples.append(
                        {"flag": flag, "wall_ms": elapsed / 1e6, "thread_cpu_ms": cpu_elapsed / 1e6}
                    )
                ids = [hit["citation"]["document_id"] for hit in inputs[0]]
                rows.append(
                    {
                        "id": q["id"],
                        "category": q["category"],
                        "wording": q.get("wording", "original"),
                        "initial_candidates": len(ids),
                        "candidates_sha256": hashlib.sha256(
                            json.dumps(ids, separators=(",", ":")).encode()
                        ).hexdigest(),
                        "samples": samples,
                    }
                )
        finally:
            repo.close()
    write_jsonl(args.out / "timings.jsonl", rows)
    report = {
        "gold_sha256": DEV_SHA,
        "strategy": "one per category and wording, same frozen inputs per pair",
        "all": pair_summary(rows),
        "story": pair_summary([r for r in rows if r["category"] in STORY]),
        "guards": pair_summary([r for r in rows if r["category"] not in STORY]),
    }
    (args.out / "metrics.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["all"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("release", "model", "gold", "out"):
        parser.add_argument("--" + key, required=True, type=Path)
    profile(parser.parse_args())
