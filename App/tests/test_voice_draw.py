"""Drawing a voice in the visitor's own Bailian account: synthetic clips, synthetic agreements, a fake vendor."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import math
import os
import struct
import subprocess
import sys
import wave
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.requests import Request

from backend.snow_app.public_main import create_app
from backend.snow_app.voice_draw import library as library_module
from backend.snow_app.voice_draw import routes as routes_module
from backend.snow_app.voice_draw.library import LibraryError, load_library
from backend.snow_app.voice_marks import mark
from tests.test_public_api import _settings

APP = Path(__file__).resolve().parents[1]
KEY = "sk-" + "synthetic-voice-key-0001"
MODEL = "qwen-audio-3.1-tts-plus"
RETIRED = "e911a4fe8110"
OPEN, NO_GAME_OWNER, NOT_FOR_VISITORS = "1b0a6b35719a", "702f4375675b", "ca0144ccd81b"


def tone(seconds: float, pitch: float) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(16000)
        file.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * pitch * n / 16000)))
                                  for n in range(int(16000 * seconds))))
    return out.getvalue()


def build_library(root: Path) -> Path:
    (root / "clips").mkdir(parents=True)
    (root / "rights").mkdir()
    sha = lambda data: hashlib.sha256(data).hexdigest()

    def agreement(name: str, text: str) -> dict:
        (root / "rights" / name).write_text(text, encoding="utf-8")
        return {"file": "rights/" + name, "sha256": sha(text.encode())}

    def clip(name: str, pitch: float) -> dict:
        data = tone(6, pitch)
        (root / "clips" / (name + ".wav")).write_bytes(data)
        return {"id": name, "file": f"clips/{name}.wav", "sha256": sha(data)}

    entries = [
        {"character_id": OPEN, "clips": [clip("a1", 220), clip("a2", 260)], "lines": ["合成的试听台词，第一句。", "合成的试听台词，第二句。"],
         "tones": {"happy": "开心，语速稍快"},
         "rights": {"performer": agreement("a-performer.txt", "合成的同意书 A1"), "game_owner": agreement("a-owner.txt", "合成的同意书 A2"),
                    "user_account_clone": True}},
        {"character_id": NO_GAME_OWNER, "clips": [clip("b1", 300)], "lines": ["合成台词。"],
         "rights": {"performer": agreement("b-performer.txt", "合成的同意书 B1"), "user_account_clone": True}},
        {"character_id": NOT_FOR_VISITORS, "clips": [clip("c1", 330)], "lines": ["合成台词。"],
         "rights": {"performer": agreement("c-performer.txt", "合成的同意书 C1"), "game_owner": agreement("c-owner.txt", "合成的同意书 C2"),
                    "user_account_clone": False}},
    ]
    (root / "library.json").write_text(json.dumps({"schema": "project-snow-voice-library-1", "model": MODEL, "characters": entries},
                                                  ensure_ascii=False), encoding="utf-8")
    return root


class FakeBailian:
    """Answers like the vendor: voices belong to the key that made them; speech arrives as events."""

    def __init__(self, key: str = KEY):
        self.key = key
        self.voices: dict[str, dict] = {}
        self.made = 0  # names stay unique after deletions
        self.calls: list = []
        self.answer: httpx.Response | None = None
        self.reviews = 0  # how many questions a new voice stays in review for
        self.query_unavailable = False
        self.runs: list = []  # the run-task payloads of speech
        self.task_error = ""  # error_code of a task the vendor refuses
        self.before_start: list = []  # frames sent before task-started, which a client must not take as audio
        self.created: list = []  # create_voice requests

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != "Bearer " + self.key:
            return httpx.Response(401, json={"code": "InvalidApiKey"})
        if self.answer is not None:
            return self.answer
        body = json.loads(request.content)
        if request.url.path.endswith("/customization"):
            payload = body["input"]
            self.calls.append(payload["action"])
            if payload["action"] == "create_voice":
                self.created.append({key: value for key, value in payload.items() if key != "audio"})
                voice, self.made = f"{payload['target_model']}-{payload['prefix']}-{self.made:06d}", self.made + 1
                self.voices[voice] = {"audio": payload["audio"], "left": self.reviews, "model": payload["target_model"]}
                return httpx.Response(200, json={"output": {"voice_id": voice}})
            if payload["action"] == "query_voice":
                if self.query_unavailable:
                    return httpx.Response(503, json={"code": "ServiceUnavailable"})
                found = self.voices.get(payload["voice_id"])
                if found is None:
                    return httpx.Response(400, json={"code": "InvalidParameter"})
                found["left"] -= 1
                return httpx.Response(200, json={"output": {"status": "DEPLOYING" if found["left"] >= 0 else "OK", "target_model": found["model"]}})
            if payload["action"] == "list_voice":
                return httpx.Response(200, json={"output": {"voice_list": [{"voice_id": voice, "status": "OK"} for voice in self.voices]}})
            if payload["action"] == "delete_voice":
                return httpx.Response(200, json={"output": {}}) if self.voices.pop(payload["voice_id"], None) else \
                    httpx.Response(400, json={"code": "InvalidParameter"})
        return httpx.Response(404)

    def socket(self, url: str, headers: dict):
        """Speech over the task protocol: run-task, task-started, the text, audio frames, task-finished."""
        vendor = self

        class Refused(OSError):  # a handshake the vendor answers with HTTP 401
            response = type("Response", (), {"status_code": 401})()

        class Connection:
            def __init__(self):
                self.outbox, self.task, self.voice = [], None, None

            async def __aenter__(self):
                assert url == "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
                if headers.get("Authorization") != "Bearer " + vendor.key:
                    raise Refused()
                return self

            async def __aexit__(self, *_error):
                return False

            def event(self, name: str, **payload) -> str:
                return json.dumps({"header": {"event": name, "task_id": self.task, **payload.pop("header", {})}, "payload": payload})

            async def send(self, raw: str):
                message = json.loads(raw)
                header, payload = message["header"], message["payload"]
                assert header["streaming"] == "duplex"
                if header["action"] == "run-task":
                    self.task, self.voice = header["task_id"], payload["parameters"]["voice"]
                    vendor.runs.append(payload)
                    if vendor.task_error:
                        self.outbox.append(self.event("task-failed", header={"error_code": vendor.task_error}))
                    else:
                        self.outbox += vendor.before_start + [self.event("task-started")]
                elif header["action"] == "continue-task":
                    assert header["task_id"] == self.task
                    vendor.calls.append(("speak", self.voice, payload["input"]["text"]))
                    chunk = b"\x10\x00" * 2400
                    self.outbox += [chunk, self.event("result-generated", usage={"characters": 10}), chunk]
                elif header["action"] == "finish-task":
                    self.outbox.append(self.event("task-finished"))

            async def recv(self):
                return self.outbox.pop(0)

        return Connection()


def _subject(request: Request) -> dict:
    return {"subject": request.state.subject_hash}


@pytest.fixture
def vendor():
    return FakeBailian()


@pytest.fixture
def make_site(tmp_path, vendor, monkeypatch):
    monkeypatch.setattr(routes_module, "WATCH_SECONDS", 2)

    async def instantly(_seconds):
        return None
    monkeypatch.setattr(routes_module.asyncio, "sleep", instantly)

    opened = []

    def make(**changes):
        root = build_library(tmp_path / f"library-{len(list(tmp_path.iterdir()))}")
        settings = replace(_settings(), voice_draw_v1=True, voice_library_root=root, enabled_providers=("dashscope", "deepseek"), **changes)
        app = create_app(settings)
        app.router.routes.insert(0, APIRoute("/public/v2/test-subject", _subject, methods=["POST"]))
        client = httpx.AsyncClient(transport=httpx.MockTransport(vendor))

        async def connected():
            return client
        app.state.provider_http._for_current_loop = connected
        app.state.voice_sockets = vendor.socket
        browser = TestClient(app, base_url="http://testserver")
        opened.append(browser.__enter__())  # startup creates the synthetic database
        browser.headers["Origin"] = "http://testserver"
        browser.root, browser.settings = root, settings
        return browser
    yield make
    for browser in opened:
        browser.__exit__(None, None, None)


def credential(browser, provider="dashscope") -> str:
    reply = browser.post("/public/v1/byok/session", json={
        "provider": provider, "api_key": KEY, "accepted_transit_notice": True, "accepted_cost_notice": True,
        "accepted_local_history_notice": True, "turnstile_token": "development-bypass"})
    assert reply.status_code == 200, reply.text
    return reply.json()["credential"]


def code(reply) -> str:
    return reply.json()["detail"]["code"]


def test_every_valid_character_is_offered_independent_of_legacy_metadata(make_site, tmp_path):
    browser = make_site()
    offered = browser.get("/public/v1/config").json()["voice_draw"]
    available = [OPEN, NO_GAME_OWNER, NOT_FOR_VISITORS]
    assert offered["model"] == MODEL
    assert [item["character_id"] for item in offered["characters"]] == available
    assert all(set(item) == {"character_id", "clips", "lines"} for item in offered["characters"])
    assert "local_test" not in offered
    for file in (browser.root / "rights").iterdir():
        file.unlink()
    assert list(load_library(browser.root).characters) == available
    root = build_library(tmp_path / "legacy")
    document = json.loads((root / "library.json").read_text(encoding="utf-8"))
    for item, metadata in zip(document["characters"], (None, {}, {"performer": {"file": "../ignored"}})):
        item["rights"] = metadata
    document["characters"][0].pop("rights")
    (root / "library.json").write_text(json.dumps(document), encoding="utf-8")
    assert list(load_library(root).characters) == available


def test_a_clip_outside_the_folder_or_in_the_wrong_format_is_refused(tmp_path):
    root = build_library(tmp_path / "library")
    document = json.loads((root / "library.json").read_text(encoding="utf-8"))
    for broken in ("../outside.wav", "clips/../../outside.wav"):
        document["characters"][0]["clips"][0]["file"] = broken
        (root / "library.json").write_text(json.dumps(document), encoding="utf-8")
        with pytest.raises(LibraryError):
            load_library(root)
    short = tone(2, 220)
    (root / "clips" / "a1.wav").write_bytes(short)
    document["characters"][0]["clips"][0].update(file="clips/a1.wav", sha256=hashlib.sha256(short).hexdigest())
    (root / "library.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(LibraryError, match="voice_clip_length"):
        load_library(root)


def test_a_draw_clones_one_clip_in_the_visitors_own_account(make_site, vendor):
    browser = make_site()
    line = credential(browser)
    first = browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": OPEN})
    assert first.status_code == 200, first.text
    drawn = first.json()
    assert drawn["state"] == "ready" and drawn["voice_id"].startswith(f"{MODEL}-xj{OPEN[:8]}-")
    sent = base64.b64decode(vendor.voices[drawn["voice_id"]]["audio"].split(",", 1)[1])
    assert sent == (browser.root / "clips" / f"{drawn['clip']}.wav").read_bytes()
    # The next one tries the other clip while there is one.
    second = browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": OPEN, "skip": [drawn["clip"]]}).json()
    assert second["clip"] != drawn["clip"]
    for role in (NO_GAME_OWNER, NOT_FOR_VISITORS):
        third = browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": role})
        assert third.status_code == 200 and third.json()["voice_id"].startswith(f"{MODEL}-xj{role[:8]}-")
    refused = browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": RETIRED})
    assert refused.status_code == 404 and code(refused) == "voice_unavailable"
    other_line = credential(browser, "deepseek")
    assert code(browser.post("/public/v2/voices/draw", json={"credential": other_line, "character_id": OPEN})) == "credential_invalid"


def test_a_voice_still_in_review_is_left_to_the_page_to_ask_about(make_site, vendor):
    vendor.reviews = 5
    browser = make_site()
    line = credential(browser)
    drawn = browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": OPEN}).json()
    assert drawn["state"] == "reviewing"
    ask = {"credential": line, "character_id": OPEN, "voice_id": drawn["voice_id"]}
    states = [browser.post("/public/v2/voices/state", json=ask).json()["state"] for _ in range(4)]
    assert states[-1] == "ready" and states[0] == "reviewing"


def test_failed_status_after_clone_recovers_the_same_voice_without_redrawing(make_site, vendor):
    browser = make_site()
    vendor.query_unavailable = True
    payload = {"credential": credential(browser), "character_id": OPEN}
    response = browser.post("/public/v2/voices/draw", json=payload)
    assert response.status_code == 200
    assert response.json()["state"] == "reviewing" and vendor.made == 1
    vendor.query_unavailable = False
    payload["voice_id"] = response.json()["voice_id"]
    assert browser.post("/public/v2/voices/state", json=payload).json()["state"] == "ready"
    assert vendor.made == 1


@pytest.mark.parametrize(("text", "units"), [
    ("你好", 4), ("中A文123", 8), ("中 文。", 6), ("𠀀〇㐀神あ한🙂\n", 12),
])
def test_voice_receipts_only_return_plain_text_lengths(text, units):
    for private in (True, False):
        reply = routes_module.voice_audio(b"synthetic", text, private=private)
        assert reply.body == b"synthetic" and "no-store" in reply.headers["cache-control"]
        assert reply.headers["X-Snow-Voice-Characters"] == str(len(text))
        assert reply.headers["X-Snow-Voice-Estimated-Characters"] == str(units)


def test_trying_a_voice_reads_one_of_her_written_lines(make_site, vendor):
    browser = make_site()
    line = credential(browser)
    voice = browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": OPEN}).json()["voice_id"]
    reply = browser.post("/public/v2/voices/preview", json={"credential": line, "character_id": OPEN, "voice_id": voice, "line": 3})
    assert reply.status_code == 200 and reply.headers["content-type"] == "audio/wav" and b"AI-generated audio" in reply.content
    assert vendor.calls[-1] == ("speak", voice, "合成的试听台词，第二句。")
    assert int(reply.headers["X-Snow-Voice-Estimated-Characters"]) == 2 * len(vendor.calls[-1][-1]) - 2
    # The task that read lines with this model for real on 2026-10-21, field for field; no tone yet.
    assert vendor.runs[-1] == {"task_group": "audio", "task": "tts", "function": "SpeechSynthesizer", "model": MODEL, "input": {},
                               "parameters": {"text_type": "PlainText", "voice": voice, "format": "pcm", "sample_rate": 24000,
                                              "language_hints": ["zh"]}}
    with wave.open(io.BytesIO(reply.content)) as heard:  # both audio frames, around the progress event
        assert heard.getframerate() == 24000 and heard.getnframes() == 4800


def test_only_words_marked_as_hers_are_read(make_site, vendor):
    browser = make_site()
    line = credential(browser)
    voice = browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": OPEN}).json()["voice_id"]
    subject = browser.post("/public/v2/test-subject", json={}).json()["subject"]
    request_id, blocks = str(uuid4()), [{"type": "message", "text": "这句是她说的。"}]
    proof = mark(browser.settings, subject, OPEN, request_id, blocks)
    assert proof
    wish = {"credential": line, "character_id": OPEN, "voice_id": voice, "request_id": request_id, "text": "这句是她说的。",
            "proof": proof, "style": "happy"}
    assert browser.post("/public/v2/voices/speak", json=wish).status_code == 200
    assert vendor.calls[-1] == ("speak", voice, "这句是她说的。")
    spoken = len(vendor.calls)
    for changed in ({"text": "这句不是她说的。"}, {"proof": "0" * 40}, {"request_id": str(uuid4())}):
        refused = browser.post("/public/v2/voices/speak", json={**wish, **changed})
        assert refused.status_code == 403 and code(refused) == "line_not_hers"
    assert len(vendor.calls) == spoken


def test_nothing_this_site_did_not_make_can_be_used_or_deleted(make_site, vendor):
    browser = make_site()
    line = credential(browser)
    mine = browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": OPEN}).json()["voice_id"]
    vendor.voices[f"{MODEL}-myownvoice-000999"] = {"audio": "", "left": 0, "model": MODEL}
    vendor.voices[f"{MODEL}-xj{RETIRED[:8]}-000998"] = {"audio": "", "left": 0, "model": MODEL}
    listed = browser.post("/public/v2/voices/mine", json={"credential": line}).json()["voices"]
    assert {item["voice_id"]: item["character_id"] for item in listed} == {mine: OPEN, f"{MODEL}-xj{RETIRED[:8]}-000998": ""}
    for voice in (f"{MODEL}-myownvoice-000999", "cosyvoice-v3-plus-xj1b0a6b35-0001"):
        assert code(browser.post("/public/v2/voices/discard", json={"credential": line, "voice_ids": [mine, voice]})) == "voice_not_yours"
    wrong = browser.post("/public/v2/voices/preview", json={"credential": line, "character_id": OPEN, "voice_id": f"{MODEL}-xj{RETIRED[:8]}-000998"})
    assert code(wrong) == "voice_not_yours"
    # A voice of a character who has left the library can still be cleared away.
    assert browser.post("/public/v2/voices/discard", json={"credential": line, "voice_ids": [mine, f"{MODEL}-xj{RETIRED[:8]}-000998"]}).json() == {"deleted": 2}
    assert set(vendor.voices) == {f"{MODEL}-myownvoice-000999"}


@pytest.mark.parametrize(("answer", "expected"), [
    (httpx.Response(400, json={"code": "Arrearage"}), "voice_vendor_balance"),
    (httpx.Response(429, json={"code": "Throttling"}), "voice_vendor_busy"),
    (httpx.Response(400, json={"code": "Audio.QuotaExceeded"}), "voice_vendor_full"),
    (httpx.Response(500, text="boom"), "voice_vendor_failed"),
])
def test_every_refusal_from_the_vendor_has_its_own_name(make_site, vendor, answer, expected):
    browser = make_site()
    line = credential(browser)
    vendor.answer = answer
    assert code(browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": OPEN})) == expected


@pytest.mark.parametrize(("change", "expected"), [
    ({"task_error": "Arrearage"}, "voice_vendor_balance"),
    ({"task_error": "Throttling.RateQuota"}, "voice_vendor_busy"),
    ({"task_error": "InvalidParameter"}, "voice_vendor_refused"),
    ({"key": "sk-another-synthetic-key-0002"}, "voice_key_refused"),  # the handshake is refused with HTTP 401
    ({"before_start": [b"\x00\x00"]}, "voice_vendor_failed"),  # audio before the task has started
])
def test_speech_refusals_over_the_socket_have_their_own_names(make_site, vendor, change, expected):
    browser = make_site()
    line = credential(browser)
    voice = browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": OPEN}).json()["voice_id"]
    for name, value in change.items():
        setattr(vendor, name, value)
    refused = browser.post("/public/v2/voices/preview", json={"credential": line, "character_id": OPEN, "voice_id": voice})
    assert code(refused) == expected
    assert not [call for call in vendor.calls if call[0] == "speak"]  # no text was sent


def test_a_voice_is_cloned_the_way_the_private_test_made_them(make_site, vendor):
    browser = make_site()
    browser.post("/public/v2/voices/draw", json={"credential": credential(browser), "character_id": OPEN})
    assert vendor.created == [{"action": "create_voice", "target_model": MODEL, "prefix": "xj" + OPEN[:8], "language_hints": ["zh"],
                               "max_prompt_audio_length": 30.0, "enable_preprocess": False}]


def test_only_bailian_beijing_addresses_can_be_set_for_voices(monkeypatch):
    from backend.snow_app.config import PublicSettings
    for value, expected in (("", "https://dashscope.aliyuncs.com"), ("https://dashscope.aliyuncs.com", "https://dashscope.aliyuncs.com"),
                            ("https://ws-synthetic01.cn-beijing.maas.aliyuncs.com", "https://ws-synthetic01.cn-beijing.maas.aliyuncs.com"),
                            ("https://example.test", "https://dashscope.aliyuncs.com"),
                            ("http://dashscope.aliyuncs.com", "https://dashscope.aliyuncs.com"),
                            ("https://x.cn-beijing.maas.aliyuncs.com.example.test", "https://dashscope.aliyuncs.com")):
        monkeypatch.setenv("PUBLIC_VOICE_DRAW_BASE", value)
        assert PublicSettings.from_environment().voice_draw_base == expected, value


def test_the_release_pin_covers_the_whole_library_and_rejects_demo_content(tmp_path):
    root = build_library(tmp_path / "library")
    file = root / "library.json"
    pin = hashlib.sha256(file.read_bytes()).hexdigest()
    assert not load_library(root, expected_digest=pin).local_test
    document = json.loads(file.read_bytes())
    document["characters"][0]["lines"] = ["替换过的台词。"]
    file.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(LibraryError, match="voice_library_changed"):
        load_library(root, expected_digest=pin)
    document["demo"] = True
    file.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(LibraryError, match="voice_demo_only"):
        load_library(root)
    with pytest.raises(LibraryError, match="voice_demo_only"):
        load_library(root, expected_digest=hashlib.sha256(file.read_bytes()).hexdigest(), allow_demo=True)
    assert load_library(root, allow_demo=True).local_test


def test_a_clip_changed_on_disk_is_never_sent(make_site, vendor):
    browser = make_site()
    line = credential(browser)
    for clip in ("a1", "a2"):
        (browser.root / "clips" / f"{clip}.wav").write_bytes(tone(6, 999))
    refused = browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": OPEN})
    assert refused.status_code == 503 and code(refused) == "voice_unavailable" and vendor.calls == []


def test_keys_and_voice_names_never_reach_the_log(make_site, vendor, caplog):
    caplog.set_level(1)
    browser = make_site()
    line = credential(browser)
    voice = browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": OPEN}).json()["voice_id"]
    browser.post("/public/v2/voices/preview", json={"credential": line, "character_id": OPEN, "voice_id": voice})
    vendor.task_error = "Arrearage"  # speech refused over the socket
    browser.post("/public/v2/voices/preview", json={"credential": line, "character_id": OPEN, "voice_id": voice})
    vendor.task_error, vendor.answer = "", httpx.Response(400, json={"code": "Arrearage", "message": voice})
    browser.post("/public/v2/voices/draw", json={"credential": line, "character_id": OPEN})  # and over HTTP
    written = caplog.text + "".join(str(vars(record)) for record in caplog.records)
    assert "voice_draw_voice_vendor_balance" in written
    for private in (KEY, voice, line):
        assert private not in written


def test_switched_off_there_is_nothing(tmp_path):
    with TestClient(create_app(replace(_settings(), voice_library_root=build_library(tmp_path / "library")))) as browser:
        assert "voice_draw" not in browser.get("/public/v1/config").json()
        assert browser.post("/public/v2/voices/draw", json={}, headers={"Origin": "http://testserver"}).status_code in (404, 405)
    with pytest.raises(RuntimeError, match="PUBLIC_VOICE_LIBRARY_ROOT"):
        create_app(replace(_settings(), voice_draw_v1=True))
    with pytest.raises(RuntimeError, match="dashscope"):
        create_app(replace(_settings(), voice_draw_v1=True, voice_library_root=build_library(tmp_path / "other")))


def test_replies_are_marked_when_only_drawing_is_on():
    blocks = [{"type": "speech", "text": "你好"}]
    assert not mark(_settings(), "subject", OPEN, uuid4(), blocks)
    assert mark(replace(_settings(), voice_draw_v1=True), "subject", OPEN, uuid4(), blocks)


def test_the_public_image_needs_neither_paid_voice_package():
    """`.dockerignore` keeps both out of the image; this package goes in."""
    code_ = (
        "import sys\n"
        "class Absent:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.startswith(('backend.snow_app.voice_pay', 'backend.snow_app.voice_v1')): raise ModuleNotFoundError(name)\n"
        "sys.meta_path.insert(0, Absent())\n"
        "import backend.snow_app.voice_draw.routes, backend.snow_app.voice_marks\n")
    result = subprocess.run([sys.executable, "-c", code_], cwd=APP, capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert result.returncode == 0, result.stderr
    ignored = (APP / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "/backend/snow_app/voice_draw/" not in ignored and "/backend/snow_app/voice_pay/" in ignored
    assert library_module.MODELS == {MODEL}


def test_only_the_api_colours_get_the_pinned_recordings():
    import yaml

    compose = yaml.safe_load((APP / "compose.prod.yml").read_text(encoding="utf-8"))
    expected = set()
    for name, service in compose["services"].items():
        env = service.get("environment", {})
        mounts = [item for item in service.get("volumes", []) if "voice-librar" in str(item)]
        if name not in {"public-api-blue", "public-api-green"}:
            assert not mounts and "PUBLIC_VOICE_LIBRARY_ROOT" not in env
            continue
        expected.add(name)
        pin = env["PUBLIC_VOICE_LIBRARY_SHA256"]
        assert len(pin) == 64 and len(bytes.fromhex(pin)) == 32 and env["PUBLIC_VOICE_DRAW_V1"] == "true"
        assert env["PUBLIC_VOICE_LIBRARY_ROOT"] == "/opt/project-snow/voice-library"
        assert mounts == [{
            "type": "bind",
            "source": "/srv/project-snow/releases/voice-libraries/" + pin,
            "target": env["PUBLIC_VOICE_LIBRARY_ROOT"],
            "read_only": True,
            "bind": {"create_host_path": False},
        }]
    assert expected == {"public-api-blue", "public-api-green"}


def test_a_pinned_manifest_cannot_be_replaced_between_startups(tmp_path):
    root = build_library(tmp_path / "library")
    file = root / "library.json"
    settings = replace(_settings(), voice_draw_v1=True, voice_library_root=root,
                       voice_library_sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                       enabled_providers=("dashscope", "deepseek"))
    with TestClient(create_app(settings)) as browser:
        config = browser.get("/public/v1/config").json()["voice_draw"]
        assert len(config["characters"]) == 3 and "local_test" not in config
    file.write_bytes(file.read_bytes() + b" ")
    with pytest.raises(LibraryError, match="voice_library_changed"):
        create_app(settings)
