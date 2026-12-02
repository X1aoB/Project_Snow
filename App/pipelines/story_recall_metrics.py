"""Content relevance and a no-network CPU embedding transport for offline evaluation."""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
import statistics
import unicodedata
from pathlib import Path

REVISION = "7999e1d3359715c523056ef9478215996d62a620"
K_VALUES = (1, 3, 5, 8)
MARKUP = re.compile(
    r"(?:剧情(?:格式|旁白|选项)文本|面包屑|头像\s*[=：:]\s*[^|\n；;]{0,55}?\.png"
    r"|(?:章|节|角色|对话|头像)\s*[=：:]|(?:ordinal|section|trigger|text|#?info)\s*:"
    r"|\b(?:note|set)\b|<[^>\n]{1,200}>|\{\{|\}\}|[|])",
    re.I,
)


def jsonl(path):
    with Path(path).open(encoding="utf-8-sig") as inp:
        for line in inp:
            if line.strip():
                yield json.loads(line)


def write_jsonl(path, rows):
    with Path(path).open("w", encoding="utf-8", newline="\n") as out:
        for row in rows:
            out.write(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")


def sha(path):
    with Path(path).open("rb") as inp:
        return hashlib.file_digest(inp, "sha256").hexdigest()


def normalized(text):
    value = unicodedata.normalize("NFKC", html.unescape(str(text))).casefold()
    return "".join(c for c in value if c.isalnum())


def matched(anchor, hit):
    """Accept literal evidence from either transcribed side, grounded to the cited page/row."""
    citation = hit.get("citation") or {}
    text = normalized(hit.get("text", ""))
    if not text:
        return False
    if any(normalized(phrase) not in text for phrase in anchor.get("context_phrases", [])):
        return False
    targets = set(anchor.get("pages", []))
    if targets and citation.get("page_id") not in targets:
        return False
    for needle in map(normalized, anchor["alternatives"]):
        if not needle or needle not in text:
            continue
        labels = anchor.get("speaker_names") or []
        if not labels:
            return True
        # Attribution needs the speaker near the quoted line. A name elsewhere
        # in a long multi-speaker chunk does not establish who said it.
        for match in re.finditer(re.escape(needle), text):
            prefix = text[max(0, match.start() - 72) : match.start()]
            if any(normalized(label) in prefix for label in labels if normalized(label)):
                return True
    return False


def score(query, hits):
    anchors = query["evidence"]
    if not anchors:
        raise ValueError("content queries need at least one independent evidence unit")
    ranks = []
    for anchor in anchors:
        ranks.append(next((i for i, h in enumerate(hits, 1) if matched(anchor, h)), None))
    first = min((r for r in ranks if r), default=None)
    scores = {"mrr": 1 / first if first else 0.0, "returned": len(hits)}
    for k in K_VALUES:
        found = sum(bool(r and r <= k) for r in ranks)
        scores[f"hit@{k}"] = int(found > 0)
        scores[f"recall@{k}"] = found / len(anchors)
    texts = [str(h.get("text") or "") for h in hits]
    seen = []
    repeated = 0
    for text in texts:
        value = normalized(text)
        grams = {value[i : i + 5] for i in range(max(1, len(value) - 4))} if value else set()
        if grams and any(len(grams & other) / len(grams | other) >= 0.65 for other in seen):
            repeated += 1
        seen.append(grams)
    scores["duplicate_fraction"] = repeated / max(1, len(hits))
    scores["noise_chars"] = sum(sum(len(m[0]) for m in MARKUP.finditer(t)) for t in texts)
    scores["context_chars"] = sum(map(len, texts))
    scores["story_intrusion"] = (
        int(
            any(
                h.get("citation", {}).get("source_type")
                in {"main_story", "affinity_story", "character_story"}
                for h in hits
            )
        )
        if query["category"] == "casual"
        else None
    )
    return scores


def aggregate(rows):
    def avg(key):
        return round(statistics.mean(r[key] for r in rows), 6)

    measures = {
        k: avg(k)
        for k in [
            "mrr",
            "duplicate_fraction",
            "returned",
            *(f"hit@{k}" for k in K_VALUES),
            *(f"recall@{k}" for k in K_VALUES),
        ]
    }
    times = sorted(r["latency_ms"] for r in rows)
    measures.update(
        n=len(rows),
        p50_ms=round(statistics.median(times), 3),
        p95_ms=round(times[math.ceil(0.95 * len(times)) - 1], 3),
        noise_fraction=round(
            sum(r["noise_chars"] for r in rows) / max(1, sum(r["context_chars"] for r in rows)), 6
        ),
        deadline_overruns=sum(t > 3000 for t in times),
        lexical_only=sum(not r["vector_available"] for r in rows),
    )
    casual = [r for r in rows if r["story_intrusion"] is not None]
    if casual:
        measures["casual_story_intrusion"] = round(sum(r["story_intrusion"] for r in casual) / len(casual), 6)
    return measures


class OfflineDependencies:
    """Only transport differs: production calls still encode the query and parse ranked payloads."""

    def __init__(self, model_path, vectors_path, threads=4):
        import numpy as np
        import torch
        from sentence_transformers import SentenceTransformer

        if model_path.name != REVISION or not (model_path / "model.safetensors").is_file():
            raise ValueError(f"pass the pinned local {REVISION} snapshot directory")
        torch.set_num_threads(threads)
        self.model = SentenceTransformer(str(model_path.resolve()), device="cpu", local_files_only=True)
        if self.model.get_sentence_embedding_dimension() != 512:
            raise ValueError("query model dimension must be 512")
        self.model.encode(["离线预热"], normalize_embeddings=True, show_progress_bar=False)
        ids, vectors = [], []
        for r in jsonl(vectors_path):
            ids.append(r["document_id"])
            vectors.append(r["vector"])
        self.ids = ids
        self.matrix = np.asarray(vectors, dtype=np.float32)
        norms = np.linalg.norm(self.matrix, axis=1)
        if self.matrix.shape != (len(ids), 512) or not np.isfinite(norms).all() or (norms <= 0).any():
            raise ValueError("expected finite nonzero 512-dimensional vectors")
        self.matrix /= norms[:, None]
        self.failure = False

    def handle(self, request):
        import httpx
        import numpy as np

        payload = json.loads(request.content)
        if request.url.host == "embedding.invalid" and request.url.path == "/embed":
            if self.failure:
                return httpx.Response(503, json={"unavailable": True})
            vectors = self.model.encode(
                [s[:4000] for s in payload["inputs"]], normalize_embeddings=True, show_progress_bar=False
            )
            return httpx.Response(200, json={"vectors": vectors.tolist()})
        if request.url.host == "qdrant.invalid" and request.url.path.endswith("/points/search"):
            query = np.asarray(payload["vector"], dtype=np.float32)
            scores = np.einsum("ij,j->i", self.matrix, query)
            order = np.argsort(-scores, kind="stable")[: payload["limit"]]
            return httpx.Response(
                200, json={"result": [{"payload": {"document_id": self.ids[i]}} for i in order]}
            )
        raise AssertionError("unexpected offline transport request")
