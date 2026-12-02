"""Evaluate full public retrieval against a pinned data release with local vector dependencies."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import json
import math
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from .story_recall_metrics import OfflineDependencies, aggregate, jsonl, matched, score, sha, write_jsonl

STORY = {"quote", "scene", "event", "participants", "dated_event", "dependency_failure"}
WIKI_RELEASE_MANIFEST = "a081b62590be8dabaa7db0e0e5c0bdfe24c24398799a8b26088299fdd7db58d7"


def wire(value):
    def encode(obj):
        if dataclasses.is_dataclass(obj):
            return dataclasses.asdict(obj)
        raise TypeError(f"unexpected response type: {type(obj)}")

    return json.dumps(value, default=encode, ensure_ascii=False, separators=(",", ":")).encode()


def subset(rows):
    if not rows:
        return {"n": 0}
    metrics = aggregate(rows)
    for stage in ("rerank_ms", "hybrid_ms"):
        seq = sorted(q[stage] for q in rows)
        metrics[stage] = {
            "p50": round(statistics.median(seq), 3),
            "p95": round(seq[math.ceil(0.95 * len(seq)) - 1], 3),
        }
    return metrics


class Clock:
    """The only elapsed value embedded in retrieve's full response uses this clock."""

    def __getattr__(self, name):
        return getattr(time, name)

    def perf_counter(self):
        return 100.0


def run(args):
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        PUBLIC_STORY_RECALL_RANK_V1=args.flag,
    )
    if os.getenv("PUBLIC_DATA_ROOT") or os.getenv("SNOW_TEXT_RAG_V2"):
        raise ValueError("supply the release path, without live-service or overlay configuration")
    sys.path.insert(0, str(args.engine.resolve()))
    import httpx

    from backend.snow_app import mvp_service
    from backend.snow_app.config import Settings
    from backend.snow_app.dialogue_turn import parse_turn_frame
    from backend.snow_app.public_repository import PublicRuntimeRepository

    if not Path(mvp_service.__file__).resolve().is_relative_to(args.engine.resolve()):
        raise RuntimeError("wrong engine checkout")
    root = args.release.resolve()
    digest = sha(root / "manifest.json")
    if digest != WIKI_RELEASE_MANIFEST:
        # Recheck the final public child against the same frozen questions.
        contract = Path(__file__).resolve().parents[1] / "config/public_release_artifacts.json"
        pinned = json.loads(contract.read_text(encoding="utf8"))["artifacts"]["data"]
        if root.name != "2026.12.01.1" or pinned != {"version": root.name, "manifest_sha256": digest}:
            raise ValueError("expected the frozen parent or the pinned 1.4.1 wiki release")
    conf = Settings(
        data_root=root,
        runtime_root=root,
        chat_enabled=False,
        embedding_model=str(args.model),
        allowed_origins=[],
    )
    public = SimpleNamespace(
        data_version=root.name,
        qdrant_collection="local",
        qdrant_api_key="",
        embedding_url="http://embedding.invalid",
        qdrant_url="http://qdrant.invalid",
        neo4j_password="",
    )
    args.out.mkdir(parents=True, exist_ok=False)
    queries = list(jsonl(args.gold))

    def deny(*_):
        raise RuntimeError("generation is disabled")

    with contextlib.ExitStack() as stack:
        state = stack.enter_context(tempfile.TemporaryDirectory(prefix="snow-rank-fixture-"))
        repo = PublicRuntimeRepository(conf, public)
        stack.callback(repo.close)
        deps = OfflineDependencies(args.model, repo.vectors_path, 4)
        repo._http_client.close()
        repo._http_client = httpx.Client(transport=httpx.MockTransport(deps.handle))
        service = mvp_service.MVPService(
            conf, repo, conversation_database_path=Path(state) / "conversations.sqlite3"
        )
        service._model_http_client.close()
        service._model_http_client = httpx.Client(transport=httpx.MockTransport(deny))
        stack.callback(service._model_http_client.close)
        stack.enter_context(patch.object(mvp_service, "time", Clock()))
        docs = service._runtime_documents_by_id()
        if set(docs) != set(deps.ids) or any(
            d.get("source_type", "").startswith("game_") for d in docs.values()
        ):
            raise ValueError("the wiki document and vector inventories must match")
        service._views()
        service._dialogue_profiles()
        original = service._rerank_hits
        stage = {}

        def capture(frame, event, value):
            if frame.f_code is original.__func__.__code__ or (
                frame.f_code.co_name == "diversify" and frame.f_back.f_code is original.__func__.__code__
            ):
                frame.f_trace_lines = False
                if event == "return":
                    if frame.f_code.co_name == "diversify":
                        if "quota" not in stage:
                            stage["quota"] = {h["citation"]["document_id"] for h in value}
                            stage["deferred"] = {
                                h["citation"]["document_id"] for h in frame.f_locals["deferred"]
                            }
                    else:
                        stage["raw_rank"] = {
                            h["citation"]["document_id"]: i
                            for i, h in enumerate(frame.f_locals["ranked_hits"], 1)
                        }
                return capture
            return None

        def timed(hits, *args, **kwargs):
            stage["incoming"] = {h["citation"]["document_id"] for h in hits}
            start = time.perf_counter()
            if args_trace:
                stage.pop("quota", None)
                sys.settrace(capture)
                try:
                    result = original(hits, *args, **kwargs)
                finally:
                    sys.settrace(None)
            else:
                result = original(hits, *args, **kwargs)
            stage["rerank_ms"] = (time.perf_counter() - start) * 1000
            stage["selected"] = {h["citation"]["document_id"] for h in result[0]}
            return result

        args_trace = args.diagnose_stages
        service._rerank_hits = timed
        groups_by_page = {}
        for docid, doc in docs.items():
            groups_by_page.setdefault(doc.get("page_id"), []).append((docid, doc))
        rows = []
        for q in queries:
            repo.reset_request_health()
            repo._circuit_until.clear()
            deps.failure = q["category"] == "dependency_failure"
            frame = parse_turn_frame(q["query"])
            start = time.perf_counter()
            result = service.retrieve(
                q["character_id"],
                q["query"],
                limit=8,
                costume_context=q.get("costume_context"),
                turn_frame=frame,
            )
            elapsed = (time.perf_counter() - start) * 1000
            trace = repo.request_diagnostics().get("timings_ms", {})
            hits = result["hits"]
            if len(hits) > 8 or (deps.failure and result["vector_available"]):
                raise ValueError("budget or dependency fallback regression")
            f = wire(result)
            diag = []
            for a in q["evidence"]:
                possibilities = (
                    [pair for pg in a.get("pages", []) for pair in groups_by_page.get(pg, [])]
                    if a.get("pages")
                    else docs.items()
                )
                ids = {
                    docid
                    for docid, doc in possibilities
                    if matched(a, {"text": doc["text"], "citation": doc, "metadata": doc["metadata"]})
                }
                allowed = {
                    i
                    for i in ids
                    if service._allowed_document(
                        docs[i], result["view"], result["style_context"], q["character_id"]
                    )
                }
                incoming = stage["incoming"] & allowed
                legacy_pool = incoming | {
                    i for i in allowed if service._is_direct_document(docs[i], q["character_id"])
                }
                ranks = [stage["raw_rank"][i] for i in ids if i in stage.get("raw_rank", {})]
                diag.append(
                    {
                        "corpus": len(ids),
                        "visible": len(allowed),
                        "incoming": len(incoming),
                        "legacy_pool": len(legacy_pool),
                        "before_quota_rank": min(ranks, default=None),
                        "after_first_quota": len(stage.get("quota", set()) & ids) if args_trace else None,
                        "deferred_by_first_quota": len(stage.get("deferred", set()) & ids)
                        if args_trace
                        else None,
                        "reranked": len(stage["selected"] & ids),
                        "final": sum(h["citation"]["document_id"] in ids for h in hits),
                    }
                )
            rows.append(
                {
                    "id": q["id"],
                    "category": q["category"],
                    "wording": q.get("wording", "original"),
                    "latency_ms": round(elapsed, 3),
                    "rerank_ms": round(stage["rerank_ms"], 3),
                    "hybrid_ms": trace.get("hybrid_total", 0),
                    "vector_available": result["vector_available"],
                    "wire_sha256": hashlib.sha256(f).hexdigest(),
                    "wire_bytes": len(f),
                    "fields": {k: hashlib.sha256(wire(v)).hexdigest() for k, v in result.items()},
                    "ids": [h["citation"]["document_id"] for h in hits],
                    "evidence_stages": diag,
                    **score(q, hits),
                }
            )
    write_jsonl(args.out / "queries.jsonl", rows)
    report = {
        "gold_sha256": sha(args.gold),
        "data_sha256": sha(root / "manifest.json"),
        "engine": str(args.engine),
        "rank_flag": args.flag,
        "categories": {
            k: subset([r for r in rows if r["category"] == k]) for k in sorted({r["category"] for r in rows})
        },
        "story": subset([r for r in rows if r["category"] in STORY]),
        "oral_story": subset([r for r in rows if r["category"] in STORY and r["wording"] == "oral"]),
        "all": subset(rows),
        "provider_calls": 0,
    }
    (args.out / "metrics.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    print(json.dumps(report["story"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("engine", "release", "model", "out", "gold"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--flag", choices=("off", "on"), required=True)
    parser.add_argument(
        "--diagnose-stages", action="store_true", help="trace quota selection separately from latency trials"
    )
    run(parser.parse_args())
