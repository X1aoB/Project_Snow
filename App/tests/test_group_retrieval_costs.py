"""Count internal index requests separately from speaker calls, with no network."""
import asyncio
from collections import Counter
from contextlib import suppress
from contextvars import copy_context
import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from backend.snow_app.config import Settings
from backend.snow_app.public_repository import PublicRuntimeRepository, group_search_scope
from tests.group_fixtures import Harness, IDS, envelope, events, output, utterance
from tests.test_group_extended_protocol import extended


@pytest.fixture
def index(tmp_path, monkeypatch):
    monkeypatch.delenv("PUBLIC_DATA_ROOT", raising=False)
    settings = SimpleNamespace(qdrant_collection="synthetic", data_version="fixture",
                               qdrant_url="https://store.invalid", qdrant_api_key="synthetic",
                               embedding_url="https://embed.invalid")
    repo = PublicRuntimeRepository(Settings(tmp_path, tmp_path, False, "", []), settings)
    docs = {cid: {"page_id": "page", "title": "fixture", "source_type": "test",
                  "text": "evidence-" + cid, "metadata": {"owner": cid}} for cid in IDS[:3]}
    repo.documents_by_id = lambda: docs
    repo._is_allowed_context = lambda doc, cid: doc["metadata"]["owner"] == cid
    repo.lexical_search = Mock(return_value=[(cid, i) for i, cid in enumerate(docs, 1)])
    calls = Counter()

    def service(request):
        assert "authorization" not in request.headers and "cookie" not in request.headers
        calls[request.url.host] += 1
        if request.url.host == "embed.invalid":
            assert request.url.path == "/embed" and set(json.loads(request.content)) == {"inputs"}
            return httpx.Response(200, json={"vectors": [[0.2, 0.1]]})
        assert request.url.host == "store.invalid" and request.url.path.endswith("/points/search")
        return httpx.Response(200, json={"result": [{"id": cid} for cid in docs]})

    repo._http_client.close()
    repo._http_client = httpx.Client(transport=httpx.MockTransport(service))
    try:
        yield repo, calls
    finally:
        repo.close()


def test_equal_expanded_queries_share_index_work_only_within_one_round(index):
    repo, calls = index

    async def batch():
        with group_search_scope():
            rows = await asyncio.gather(*(
                asyncio.to_thread(repo.hybrid_search, "same", cid, 3) for cid in IDS[:3] * 4))
            for cid, (mode, used_vectors, results) in zip(IDS[:3] * 4, rows):
                assert mode == "rrf" and used_vectors
                assert [d["citation"]["document_id"] for d in results] == [cid]
            await asyncio.to_thread(repo.hybrid_search, "different", IDS[0], 1)

    async def concurrent_rounds():
        await asyncio.gather(batch(), batch())

    asyncio.run(concurrent_rounds())
    assert repo.lexical_search.call_count == 4
    assert calls == {"embed.invalid": 4, "store.invalid": 4}


def test_failed_lookup_never_tries_a_chat_provider_and_cancellation_clears_results(index):
    repo, calls = index
    repo.vector_search = Mock(return_value=[])
    with suppress(asyncio.CancelledError), group_search_scope():
        late_worker = copy_context()
        for cid in IDS[:3]:
            mode, used_vectors, results = repo.hybrid_search("shared", cid, 1)
            assert mode == "lexical_only" and not used_vectors
            assert results[0]["citation"]["document_id"] == cid
        raise asyncio.CancelledError()
    assert repo.vector_search.call_count == repo.lexical_search.call_count == 1
    assert late_worker.run(repo.hybrid_search, "late", IDS[0], 1)[2] == []
    assert repo.vector_search.call_count == repo.lexical_search.call_count == 1
    repo.hybrid_search("shared", IDS[0], 1)
    repo.hybrid_search("shared", IDS[0], 1)
    assert repo.vector_search.call_count == repo.lexical_search.call_count == 3 and not calls


@pytest.mark.parametrize("gathering", [False, True])
@pytest.mark.parametrize("protocol", ["v1", "v2"])
def test_text_and_gathering_share_reads_but_not_each_others_evidence(index, gathering, protocol):
    repo, calls = index

    async def scenario():
        rows = [utterance(cid, gathering=gathering, text=f"合成回答{i}。") for i, cid in enumerate(IDS[:2])]
        h = Harness([output(*rows)] if protocol == "v1" else [output(row) for row in rows])
        visits = []

        def evidence(cid, query, channel):
            visits.append(cid)
            _, _, hits = repo.hybrid_search(query, cid, 2)
            return [{"id": hit["citation"]["document_id"], "text": hit["text"]} for hit in hits]

        h.sources.evidence = evidence
        try:
            request = envelope(gathering)
            if protocol == "v2":
                extended(h, "mentions")
                request["protocol"] = "public-group-chat-v2"
                request["chat"].update(mention=IDS[0], mentions=IDS[:2])
            result = dict(events(await h.post(request)))["state"]
            assert set(visits) == set(IDS[:2])
            assert calls == {"embed.invalid": 1, "store.invalid": 1}
            assert repo.lexical_search.call_count == 1
            expected = 1 if protocol == "v1" else 2
            assert result["usage"]["provider_calls"] == len(h.provider.calls) == expected
            for call in h.provider.calls:
                assert not set(call).intersection({"tools", "enable_search", "web_search_options"})
                prompt = json.loads(call["messages"][-1]["content"])
                if protocol == "v2":
                    assert [d["id"] for d in prompt["evidence"]] == [prompt["speaker"]]
            replay = dict(events(await h.post(request, recovery=True)))["state"]
            assert replay["idempotent_replay"] and len(h.provider.calls) == expected
            assert repo.lexical_search.call_count == 1 and sum(calls.values()) == 2
        finally:
            await h.close()

    asyncio.run(scenario())
