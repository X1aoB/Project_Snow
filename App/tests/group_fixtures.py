"""Synthetic-only group test harness; no runtime artifacts or provider network."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
import httpx

from backend.snow_app.async_store import AsyncPublicStore
from backend.snow_app.dialogue_core import GenerationGate
from backend.snow_app.group_generation import GroupService
from backend.snow_app.group_routes import install_group_routes
from backend.snow_app.public_store import PublicStore

EXAMPLES = {r["name"]: r["value"] for r in json.loads((Path(__file__).parents[1] / "docs/group-chat-v1/examples.json").read_text(encoding="utf-8"))}
IDS = [f"{i:012x}" for i in range(1, 23)]


def envelope(gathering=False):
    value = deepcopy(EXAMPLES["fresh_gathering" if gathering else "fresh_text"])
    value["chat"]["provider"] = "openai"
    return value


def utterance(cid=IDS[0], *, gathering=False, text="合成角色发言"):
    return {"speaker": cid, "content_blocks": [{"type": "speech" if gathering else "message", "text": text}],
            "used_document_ids": [], **({"expression_state": "neutral", "stage_motion": "lean_in"} if gathering else {})}


def output(*rows):
    return json.dumps({"utterances": list(rows) or [utterance()], "uncertainties": []}, ensure_ascii=False)


class Sources:
    def __init__(self):
        self.available_ids = set(IDS)
        self.cards = []

    def registry(self):
        return {cid: {"name": f"合成角色{i}", "aliases": [f"角色{i}"]} for i, cid in enumerate(IDS, 1)}

    def available(self, scope):
        return set(scope) & self.available_ids

    def card(self, cid, full=False):
        self.cards.append((cid, full))
        return {"character_id": cid, "identity": "合成身份", **({"persona": "合成人设"} if full else {})}

    def speaker_rules(self, cid, data, docs):
        return {}, {}

    def evidence(self, cid, text, channel, *, worn_look=None):
        if worn_look:
            assert worn_look.character_id == cid
        return [{"id": "doc-" + cid, "text": "合成证据"}]

    def relations(self, scope):
        return []

    def world(self, data, subject):
        return {"analyst_location": "合成地点", "schedule_date": "2026-11-02", "presence": {}}


class Provider:
    def __init__(self, responses=None):
        self.responses = list(responses or [output()])
        self.calls = []
        self.wait = None
        self.entered = asyncio.Event()

    async def post(self, url, **kwargs):
        self.calls.append(deepcopy(kwargs["json"]))
        self.entered.set()
        if self.wait:
            await self.wait.wait()
        item = self.responses[min(len(self.calls) - 1, len(self.responses) - 1)]
        if isinstance(item, Exception):
            raise item
        return httpx.Response(200, json={"choices": [{"message": {"content": item}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}, request=httpx.Request("POST", url))


class Harness:
    def __init__(self, responses=None, store=None):
        self.store = store or PublicStore("sqlite+pysqlite:///:memory:")
        if store is None:
            self.store.create_schema()
        self.async_store = AsyncPublicStore(self.store)
        self.provider = Provider(responses)
        self.public = SimpleNamespace(provider_client=self.provider, gate=GenerationGate())
        self.sources = Sources()
        self.service = GroupService(self.public, self.sources)
        self.settings = SimpleNamespace(group_chat_v1=True, gathering_v1=True, max_provider_calls_per_action=2,
                                        enabled_providers=("openai", "relay", "codex_subscription"))
        self.app = FastAPI()
        self.jobs, self.owners, self.background = {}, {}, {}
        self.opened = 0
        self.fail_commit = None
        self.commit_observer = None

        @self.app.middleware("http")
        async def subject(request, call_next):
            request.state.subject_hash = request.headers.get("X-Test-Subject", "synthetic-subject")
            return await call_next(request)

        async def open_credential(*args):
            self.opened += 1
            return {"api_key": "synthetic-never-on-network"}

        async def acquire(subject, operation):
            owner = self.owners.get(subject)
            if owner and owner != operation:
                summary = self.background.get(subject)
                if summary and summary["operation_id"] == owner and not operation.startswith(("chat-summary:", "group-summary:")):
                    summary["task"].cancel()
                else:
                    raise HTTPException(429, {"code": "subject_generation_busy"})
            if owner == operation:
                return False
            self.owners[subject] = operation
            return True

        async def release_subject(subject, operation):
            if self.owners.get(subject) == operation:
                self.owners.pop(subject, None)

        async def claim(*args):
            return await self.async_store.call("claim_request", *args)

        async def complete(cid, result):
            if self.fail_commit == "before":
                raise RuntimeError("synthetic commit failure")
            await self.async_store.call("complete_request", cid, result)
            if self.commit_observer:
                self.commit_observer(deepcopy(result))
            if self.fail_commit == "after":
                raise RuntimeError("synthetic ACK loss")

        async def release(cid):
            return await self.async_store.call("release_request", cid)

        self.acquire, self.release_subject = acquire, release_subject
        install_group_routes(self.app, self.settings, self.async_store, self.public, None,
            open_credential=open_credential, relay_spec=lambda spec, claims: spec,
            acquire_subject=acquire, release_subject=release_subject, claim=claim, complete=complete,
            release=release, chat_jobs=self.jobs, background_summaries=self.background, service=self.service)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")

    async def post(self, value=None, *, summary=False, recovery=False, **kwargs):
        return await self.client.post("/public/v2/group/chat/" + ("summarize" if summary else "stream"),
            json=value or envelope(), headers={"X-Snow-Recovery-Only": "1"} if recovery else {}, **kwargs)

    async def close(self):
        await asyncio.gather(*list(self.jobs.values()), return_exceptions=True)
        await self.client.aclose()
        await self.async_store.close()


def events(response):
    return [(packet.splitlines()[0][7:], json.loads(packet.splitlines()[1][6:]))
            for packet in response.text.strip().split("\n\n") if packet.startswith("event:")]
