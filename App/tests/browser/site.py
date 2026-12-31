"""The real pages on the real application, on a loopback port.

Only four things are made up: what the model says, the recording of a line, the character data, and mail. So these tests
see the same routes, the same checks and the same database rows as a visitor does, and can count what would cost money.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import socket
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import uvicorn
from PIL import Image, ImageChops
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.staticfiles import StaticFiles

from backend.snow_app.accounts.runtime import create_local_schema
from backend.snow_app.config import Settings
from backend.snow_app.group_generation import GroupSources
from backend.snow_app.public_main import create_app
from ops.release_access import android_letter_policy
from scripts.prepare_ci_runtime import load_registry, write_character_views
from scripts.serve_communicator_200 import production_policy
from tests.group_fixtures import Sources
from tests.test_accounts_store import OLD_KEY
from tests.test_public_api import _settings
from tests.test_voice_draw import FakeBailian

KEY = "sk-synthetic-browser-tests-only"
VOICE_KEY = "sk-synthetic-bailian-voices-only"
POLICY = production_policy()
DOCUMENT_POLICY = android_letter_policy((Path(__file__).resolve().parents[2] / "infra/Caddyfile").read_bytes())
NAMES = {row["display_name"]: row["character_id"] for row in load_registry()["characters"]}
LIFU, MIYA, FENNI = NAMES["里芙"], NAMES["米娅"], NAMES["芬妮"]
GROUP_FEATURES = ("mentions", "quote", "stickers", "topic", "invite", "shared_memory", "proactive", "gathering_tools", "continue_chat", "group_profile", "unread_time")


class Site:
    """`spent` lists everything a visitor would pay for: one entry per model call and per synthesis."""

    def __init__(self, folder, **changes):
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.origin = f"http://127.0.0.1:{self.listener.getsockname()[1]}"
        self.spent: list[tuple[str, str]] = []
        self.reply = lambda message: f"我听见了：{message}"
        self.group_line = lambda speaker: "大家好呀。"
        self.replies_as: list[str] = []  # what each chat request asked for: "" or "voice"
        self.hold = threading.Event()  # cleared: the model is still thinking
        self.hold.set()
        # Alibaba for voices drawn with the visitor's own Bailian key.
        self.vendor = FakeBailian(VOICE_KEY)
        (folder / "objects").mkdir(exist_ok=True)
        flags = dict.fromkeys(("dialogue_domains_v2", "scene_actions_v2", "session_memory_v2", "ui_snow_adv", "proactive_messages_enabled", "byok_retention_enabled",
                               "group_chat_v1", "gathering_v1", "accounts_v1", "cloud_records_v1"), True)
        settings = replace(_settings(), public_origin=self.origin, development_origins=(), turnstile_site_key="",
                           database_url=f"sqlite+pysqlite:///{(folder / 'site.sqlite3').as_posix()}", account_keys=OLD_KEY,
                           cloud_object_root=folder / "objects", **{"app_version": "2.1.0", **flags, "group_features": GROUP_FEATURES, "enabled_providers": ("deepseek", "openai"), **changes})
        # The application serializes its SQLite work on one thread. A browser can close
        # before a request finishes, so never borrow its connection on the test thread.
        self.test_database = create_engine(settings.database_url, poolclass=NullPool)
        write_character_views(load_registry(), folder / "mvp/character_views.jsonl")
        self.app = app = create_app(settings, replace(Settings.from_environment(), runtime_root=folder, data_root=folder))
        app.user_middleware.append(Middleware(BaseHTTPMiddleware, dispatch=self._in_front))
        if settings.accounts_v1:
            create_local_schema(app.state.account_gate.accounts.engine)
        service = app.state.chat_service
        service.chat = self._chat
        # Presence uses the synchronous MVP, not chat() or the async provider pool.
        # Keep the subscription adapter and any explicit test overrides in charge.
        self.unexpected_service = False
        sync = service.mvp._model_http_client
        sync.upstream.close()
        sync.upstream = httpx.Client(transport=httpx.MockTransport(self._arrival), trust_env=False)
        repository = service.repository
        repository._embed_query = lambda _query: None  # synthetic registry, lexical retrieval only
        repository._http_client.close()
        repository._http_client = httpx.Client(transport=httpx.MockTransport(self._reject), trust_env=False)
        sources = Sources()
        sources.registry = lambda known=GroupSources(None).registry(): known
        sources.available_ids = set(sources.registry())
        app.state.group_service.sources = sources
        client = httpx.AsyncClient(transport=httpx.MockTransport(self._model))

        async def connected():
            return client
        app.state.provider_http._for_current_loop = connected
        # Keep the fake installed for the whole module. Patching a dynamic
        # Starlette State attribute can remove it between successive visitors.
        self.voice_sockets = self._speech
        app.state.voice_sockets = lambda url, headers: self.voice_sockets(url, headers)

    @staticmethod
    async def _in_front(request, call_next):
        request.state.local_preview_byok = request.url.path == "/public/v1/byok/session"  # no human check
        response = await call_next(request)
        document = request.method in ("GET", "HEAD") and request.url.path in ("/", "/index.html") and (
            response.status_code == 200 and response.headers.get("content-type", "").startswith("text/html"))
        response.headers["Content-Security-Policy"] = DOCUMENT_POLICY if document else POLICY
        return response

    async def _chat(self, request, subject, provider, api_key, *, gate_reserved=False, v2_context=None):
        assert api_key == KEY or provider.provider_id == "codex_subscription"
        self.spent.append(("chat", request.message))
        self.replies_as.append(request.reply_as)
        while not self.hold.is_set():
            await asyncio.sleep(.02)
        places = (v2_context or {}).get("movement_catalog") or []
        blocks = [{"type": "speech" if request.communication_channel == "in_person" else "message", "text": self.reply(request.message)}]
        return {"request_id": str(request.request_id), "character_id": request.character_id, "answer": blocks[0]["text"], "content_blocks": blocks,
                "communication_channel": request.communication_channel, "state_package": request.state_package, "expression_state": "gentle_smile", "stage_motion": "none",
                "usage": {"provider_calls": 1, "total_tokens": 120}, "diagnostics": {"timings_ms": {"provider_http_calls": 1}},
                **({"_v2_interaction_decision": {"decision": "accept_now", "location_id": places[0]["location_id"], "activity_id": places[0]["activity_id"]}} if places else {})}

    def _speech(self, url, headers):
        """The vendor's socket, with every line it is asked to read counted as spent: speech is what costs."""
        connection, site = self.vendor.socket(url, headers), self
        send = connection.send

        async def counted(raw):
            message = json.loads(raw)
            if message["header"]["action"] == "continue-task":
                site.spent.append(("voice", message["payload"]["input"]["text"]))
            await send(raw)
        connection.send = counted
        return connection

    def _reject(self, _request):
        # A service can convert transport errors into a terminal receipt or a degraded result.
        self.unexpected_service = True
        raise AssertionError("Unexpected synchronous service call from the synthetic site")

    def _arrival(self, request):
        if (request.method != "POST" or not request.url.path.endswith("/chat/completions")
                or request.headers.get("authorization") != f"Bearer {KEY}"):
            return self._reject(request)
        try:
            payload = json.loads(request.content)
            last = payload["messages"][-1]
            prompt = json.loads(last["content"])
            event = prompt["arrival_event"]
            if (last["role"] != "user" or prompt["user_message"] != "" or prompt["analyst_content_blocks"]
                    or event["source"] != "verified_scene_join"
                    or event["type"] not in {"in_person_arrival", "chance_encounter"}):
                return self._reject(request)
        except (KeyError, IndexError, TypeError, ValueError):
            return self._reject(request)
        self.spent.append(("arrival", event["type"]))
        text = "看见你了。"
        output = json.dumps({"answer": text, "content_blocks": [{"type": "speech", "text": text}],
                             "state_updates": [], "used_document_ids": [], "used_relation_candidate_ids": [],
                             "interaction_decision": None, "memory_candidates": [], "confidence": "medium"})
        usage = {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60}
        if payload.get("stream"):
            chunks = [{"choices": [{"index": 0, "delta": {"content": output}, "finish_reason": None}]},
                      {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}]
            events = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=events)
        return httpx.Response(200, json={"choices": [{"message": {"content": output}, "finish_reason": "stop"}],
                                         "usage": usage})

    def _model(self, request):
        if request.url.path.endswith("/customization"):
            return self.vendor(request)
        assert request.headers["authorization"] == f"Bearer {KEY}"
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "deepseek-chat", "created": 1}, {"id": "deepseek-chat-2", "created": 2}]})
        content = json.loads(request.content)["messages"][-1]["content"]
        try:
            prompt = json.loads(content)
        except ValueError:
            prompt = {}
        if "eligible" in prompt:
            self.spent.append(("director", ""))
            answer = json.dumps({"speakers": []})
        elif "speaker" in prompt:
            self.spent.append(("group", prompt["speaker"]))
            gathering = prompt.get("channel", prompt.get("communication_channel")) == "in_person" or '"speech"' in content
            answer = json.dumps({"speaker": prompt["speaker"], "content_blocks": [{"type": "speech" if gathering else "message", "text": self.group_line(prompt["speaker"])}], "used_document_ids": [],
                                 **({"expression_state": "happy", "stage_motion": "none"} if gathering else {})}, ensure_ascii=False)
        else:
            self.spent.append(("letter", ""))
            answer = "今天的风很舒服。你在忙吗？"
        return httpx.Response(200, json={"choices": [{"message": {"content": answer}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})

    def serve(self, folder):
        """Other pages from now on, for example those of an older release. Nothing else changes."""
        for route in self.app.routes:
            if place := {"public_frontend": "public_frontend", "shared_immersive_design": "frontend/shared", "shared_immersive_assets": "frontend/assets/immersive"}.get(getattr(route, "name", "")):
                route.app = StaticFiles(directory=folder / place, html=place == "public_frontend")

    def count(self, kind):
        return sum(item == kind for item, _ in self.spent)

    @contextmanager
    def running(self):
        server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", access_log=False, log_level="critical", proxy_headers=False))

        def serve():
            if os.name == "nt":
                # A browser reset can interrupt Proactor's shutdown() before
                # it detaches the socket, leaving wait_closed() blocked. This
                # thread only serves TCP. Leave Playwright's event loop alone.
                with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                    runner.run(server.serve(sockets=[self.listener]))
            else:
                server.run(sockets=[self.listener])

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 20
            while not server.started and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            yield self
        finally:
            self.hold.set()
            server.should_exit = True
            thread.join(10)
            if thread.is_alive():
                raise RuntimeError("The synthetic site did not stop")
            # The application uses a StaticPool. Release its last SQLite file
            # handle before a short-lived test directory is removed on Windows.
            self.app.state.public_store.engine.dispose()
            self.test_database.dispose()
            assert not self.unexpected_service, "The synthetic site tried an unhandled synchronous service"


def only_here(route):
    """Nothing leaves the loopback site."""
    try:
        route.continue_() if urlsplit(route.request.url).hostname == "127.0.0.1" else route.abort()
    except Exception as error:
        # A page that navigated away has settled its own requests.
        if "already handled" not in str(error):
            raise


class Visitor:
    """One browser profile. `errors` collects what a visitor should never cause: script errors, forbidden loads and unexpected answers."""

    def __init__(self, site, browser, *, phone=False, letters=False, new_device=False, viewport=None, reduced_motion="reduce", **options):
        self.site, self.errors = site, []
        viewport = viewport or ({"width": 390, "height": 844} if phone else {"width": 1280, "height": 800})
        # only_here must see every request. test_pwa.py has its own contexts with a real worker.
        options.setdefault("service_workers", "block")
        self.context = browser.new_context(viewport=viewport, is_mobile=phone, has_touch=phone, locale="zh-CN",
                                           reduced_motion=reduced_motion, **options)
        self.context.set_default_timeout(12000)
        self.context.route("**/*", only_here)
        self.context.add_init_script("localStorage.setItem('project-snow-public:welcome:2', 'seen');")
        if not new_device:
            self.context.add_init_script("localStorage.setItem('project-snow-public:tour:1', 'done');")
        self.context.add_init_script("document.addEventListener('securitypolicyviolation', event => console.error('policy', event.effectiveDirective, event.blockedURI, event.sourceFile, event.lineNumber));")
        self.letters = letters
        self.page = self.open()

    def open(self, address="#home"):
        page = self.context.new_page()
        page.on("pageerror", lambda error: self.errors.append(f"script: {error}"))
        page.on("console", lambda line: self.errors.append(line.text) if line.text.startswith("policy ") else None)
        page.on("response", lambda answer: self.errors.append(f"{answer.status} {urlsplit(answer.url).path}") if answer.status >= 400 else None)
        if not self.letters:  # Messages that arrive on their own have their own test; elsewhere they would disturb the counting.
            page.route("**/public/v2/letters", lambda route: route.fulfill(status=429, json={"detail": {"code": "letter_visit_limit"}}))
        page.goto(f"{self.site.origin}/{address}")
        self.started(page)
        return page

    def run(self, body, value=None, page=None):
        """Run a function body in the page with `host`, the surface that every page module gets."""
        return (page or self.page).evaluate("async value => { const host = window.__projectSnowTest?.host, wait = ms => new Promise(done => setTimeout(done, ms)); " + body + " }", value)

    def until(self, body, value=None, page=None, seconds=10):
        """Ask again until the answer is something. Playwright's own waiting awaits no promise and needs eval, which the policy forbids."""
        deadline = time.monotonic() + seconds
        while not (answer := self.run(body, value, page)):
            assert time.monotonic() < deadline, f"never happened: {body}"
            (page or self.page).wait_for_timeout(40)
        return answer

    def started(self, page=None):
        self.until("return host?.state.characters.length > 0", page=page)

    def scene_settled(self, page=None):
        """Wait for the initial scene read to commit when testing an unrelated reload.

        Early navigation and recovery tests keep using started() to exercise the race.
        """
        self.until("""return host?.state.writerOwned && window.__projectSnowTest.firstScreenSettled()
            && !host.state.selectionController && !host.busy() && !host.state.sceneActionByCharacter.size
            && ![...host.state.dialogueByCharacter.values()].some(d => d?.sceneActionSnapshot)""", page=page)

    def connect(self, page=None):
        page = page or self.page
        self.run("void host.openConnect();", page=page)
        sheet = page.locator("dialog[open]")
        sheet.locator("input[type=password]").fill(KEY)
        sheet.get_by_role("button", name="接通", exact=True).click()
        sheet.wait_for(state="detached")

    def say(self, text, page=None):
        page = page or self.page
        page.locator("#message-input").fill(text)
        page.locator("#send-message").click()

    def nothing_shines_through(self):
        """Home and the settings cover the conversation. The picture must be the same with and without what lies underneath."""
        def picture(visibility):
            self.run("document.querySelector('#talk').style.visibility = value;", visibility)
            return self.page.locator(".chat-panel").screenshot(animations="disabled")
        for place in (["home"], ["page", "view"]):
            self.run("host.go(...value); await wait(400);", place)
            # Clouds and short notes move on their own and change less than one in a hundred; a box on top changes six.
            assert min(changed(picture(""), picture("hidden")) for _ in range(3)) < .025, place
            self.run("document.querySelector('#talk').style.visibility = ''; host.go('chat'); await wait(200);")

    def messages(self, person, page=None):
        return self.run("return (await host.messagesOf(value)).map(item => ({ role: item.role, status: item.status, text: item.contentBlocks.map(block => block.text).join(' '), proof: Boolean(item.voiceProof), id: item.requestId, channel: item.communicationChannel }));", person, page)

    def unexpected(self, *expected):
        return [line for line in self.errors if not any(part in line for part in ("429 /public/v2/letters", *expected))]


def changed(one, other):
    """The share of visibly different points in two pictures."""
    steps = ImageChops.difference(*(Image.open(io.BytesIO(picture)).convert("L") for picture in (one, other))).histogram()
    return sum(steps[16:]) / sum(steps)


def chromium(playwright):
    executable = os.getenv("PROJECT_SNOW_TEST_CHROMIUM_91")
    if executable:
        browser = playwright.chromium.launch(executable_path=executable, args=[
            "--disable-gpu", "--disable-background-networking", "--disable-component-update",
            "--disable-sync", "--disable-domain-reliability",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
        ])
        if not browser.version.startswith("91."):
            browser.close()
            raise RuntimeError("The legacy smoke test requires Chromium 91")
        return browser
    return playwright.chromium.launch(channel=os.getenv("PROJECT_SNOW_PLAYWRIGHT_CHANNEL") or None)
