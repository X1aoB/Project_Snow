"""小吉终端 2.0.0 完整版，只在这台电脑上运行：登录、云端记录、声音额度、管理后台都打开。

    python scripts/serve_local_200.py
    python scripts/serve_local_200.py --offline
    python scripts/serve_local_200.py --connected

--offline 单独启动本机前瞻版，使用独立的账号和记录、演示回复，不接收 Key，不开语音，不访问外部服务。

--connected 沿用 localhost 的前瞻账号和记录，允许用户自行连接模型和百炼，并通过本机发件箱发送验证码。
仅 @example.test 在此模式下直接显示本机验证码。未配置发件箱时其他地址不能收取验证码。
其他演示模式直接显示验证码。充值是假付款。
本机预览可另外指定已准备的本机声线库。
抽声音和合成会真的发到阿里云百炼，用你在页面上填的 Key，费用记在你的百炼账户。声线库里的授权是占位文件，只有这种本机开发版认。
--bailian-workspace 改用北京业务空间的域名；--voice demo 改用提示音演示，不发出任何请求；--voice credit 改回声音额度的演示。
账号和记录存在 App/runtime/local-2.0.0，关掉再开还在；删掉这个文件夹就从头开始。
第一次运行会建一个管理员账号，登录信息写在同一个文件夹的「管理员账号.txt」。
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import io
import json
import logging
import math
import re
import secrets
import sys
import time
from array import array
from datetime import UTC, datetime, timedelta
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from scripts import serve_communicator_200 as base  # noqa: E402
from backend.snow_app.voice_draw.library import LOCAL_TEST_RIGHTS  # noqa: E402

STATE = APP / "runtime/local-2.0.0"
PLACEHOLDER_ART = Path.home() / "Desktop/Myprojects/Reserve_Snow/prototype/art/placeholder-original"


def recorded_voices() -> Path | None:
    """The newest library built by scripts/build_voice_library.py from the September recordings, if there is one."""
    built = sorted((path.parent for path in (APP / "runtime/voice-library").glob("*/library.json")), key=lambda path: path.name)
    return built[-1] if built else None


def painted_art(*, allow_placeholder=True) -> Path | None:
    """The newest folder built by scripts/build_scene_art.py; the game originals only until one exists."""
    built = sorted((path.parent for path in (APP / "runtime/scene-art").glob("*/manifest.json")), key=lambda path: path.name)
    if built:
        return built[-1]
    return PLACEHOLDER_ART if allow_placeholder and (PLACEHOLDER_ART / "manifest.json").is_file() else None


def offline_package(source: Path, expected: str) -> Path:
    """Use the independent copy if available. Both copies must match the reviewed package index."""
    local = APP / "runtime/preview-packages" / source.name
    path = local if local.exists() else source
    checksums = path / "SHA256SUMS"
    if checksums.resolve() != checksums or hashlib.sha256(checksums.read_bytes()).hexdigest() != expected:
        raise ValueError("Unexpected preview package index")
    return path


SECRETS = ("PUBLIC_STATE_HMAC_KEY", "PUBLIC_CREDENTIAL_KEY", "PUBLIC_IP_HMAC_KEY", "PUBLIC_QQ_KEY", "ACCOUNT")


def local_keys(state: Path) -> dict[str, str]:
    """Random for this computer and kept, so a restart does not sign everybody out."""
    path = state / "keys.json"
    if not path.is_file():
        state.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({name: base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() for name in SECRETS}), encoding="utf-8")
    return json.loads(path.read_text(encoding="utf-8"))


def environment(state: Path, art: Path | None, voice: str = "draw", library: Path | None = None, workspace: str = "") -> dict[str, str]:
    keys = local_keys(state)
    (state / "records").mkdir(exist_ok=True)
    if voice == "off":
        speech = {"PUBLIC_VOICE_BILLING_V1": "false", "PUBLIC_VOICE_DRAW_V1": "false", "PUBLIC_VOICE_V1": "false"}
    elif voice == "credit":
        speech = {"PUBLIC_VOICE_BILLING_V1": "true"}
    else:
        speech = {"PUBLIC_VOICE_DRAW_V1": "true", "PUBLIC_VOICE_LIBRARY_ROOT": str(library or demo_voice_library(state)),
                  **({"PUBLIC_VOICE_DRAW_BASE": f"https://{workspace}.cn-beijing.maas.aliyuncs.com"} if workspace else {})}
    return {**{name: keys[name] for name in SECRETS if name != "ACCOUNT"}, "PUBLIC_ACCOUNT_KEYS": "local:" + keys["ACCOUNT"],
            "PUBLIC_DATABASE_URL": f"sqlite+pysqlite:///{(state / 'site.sqlite3').as_posix()}",
            "PUBLIC_ACCOUNTS_V1": "true", "PUBLIC_CLOUD_RECORDS_V1": "true", "PUBLIC_CLOUD_OBJECT_ROOT": str(state / "records"),
            **speech, **({"PUBLIC_SCENE_ART_ROOT": str(art)} if art else {})}


ADMIN_EMAIL = "admin@local.test"


def seat_the_admin(app, state: Path) -> None:
    from backend.snow_app.accounts.runtime import create_local_schema
    from backend.snow_app.accounts.store import AccountError

    accounts, note = app.state.account_gate.accounts, state / "管理员账号.txt"
    create_local_schema(accounts.engine)
    if note.is_file():
        return
    password = "-".join(secrets.token_hex(2) for _ in range(3))
    try:
        # A reserved test address that is never mailed, so the launcher skips the code.
        accounts.register(ADMIN_EMAIL, "管理员", password, check_code=False, platform="desktop", label="本机启动器")
    except AccountError as exc:
        if exc.code != "email_taken":
            raise
        return
    accounts.appoint(ADMIN_EMAIL)
    note.write_text(f"本机预览的管理员账号，只在这台电脑上有效。\n\n邮箱：{ADMIN_EMAIL}\n密码：{password}\n\n用「邮箱密码」登录。登录后，设置里会出现「账目」，只有这个账号看得到。\n", encoding="utf-8")


# Authored for this preview, so that the first page has something to show without a model. Nobody in the game said these.
LETTERS = {
    "伊切尔": "今天风有点大，我给你留了靠窗的位子。来坐会儿吗？", "克罗瑞娜": "茶刚泡好，正好多出一杯。您现在方便吗？",
    "凯茜娅": "我挑了一张唱片，适合现在听。要不要来评评我的眼光？", "卜卜": "刚才抽了一签，说今天适合见朋友。那我就来问问你啦！",
    "奈莉德": "吧台现在没有别人。你要是路过，我请你喝一杯。", "妮塔": "新改的无人机能飞了！快来看快来看！",
    "安卡希雅": "今天的日常还差一个队友。……你在线吗？", "恩雅": "忙完了吗？坐下来歇一会儿吧，我这里很安静。",
    "晴": "训练提前结束了。你那边还顺利吗？", "猫汐尔": "书看到一半，有一页想读给你听。", "琴诺": "那个……我试着烤了点心。你、你要尝尝看吗？",
    "瑟瑞斯": "巡查路线经过你那边。要我带点什么吗？", "米娅": "训练刚结束，要不要出来走走？我正好歇一会儿～", "肴": "今天的汤炖得有点多，给你留了一碗。",
    "胧嫣": "院子里的花开了一朵。我想，你会喜欢的。", "芙提雅": "今天的训练报告我整理好了。你要现在看，还是先休息一下？",
    "芬妮": "我刚赢了一局！你不在，都没人替我鼓掌。", "苔丝": "猜猜我刚才发现了什么？猜对了有奖。", "茉莉安": "今天的天色很好，不来观赏一下，岂不可惜？",
    "薇蒂雅": "我这里有个有趣的问题，想听听你的答案。", "辰星": "新茶到了，给你留了一杯。……凉了就不好喝了。", "里芙": "资料室今天很安静。你要是没事，来坐一会儿吧。"}


def let_the_demo_write(app) -> None:
    """The demo line has no key, so these two requests are answered here. Who may write, and how often, is decided by the real rules."""
    from fastapi.responses import JSONResponse
    from pydantic import ValidationError
    from starlette.middleware import Middleware
    from starlette.middleware.base import BaseHTTPMiddleware

    from backend.snow_app.proactive_message import _day, _retention, request_hash
    from backend.snow_app.public_contracts import LetterRequest
    from backend.snow_app.public_security import PublicSecurityError
    from backend.snow_app.voice_marks import mark_reply

    names = {row["character_id"]: row["display_name"] for row in app.state.chat_service.characters()}

    def refuse(code: str, status: int) -> JSONResponse:
        return JSONResponse({"detail": {"code": code}}, status)

    async def answer(request, call_next):
        path = request.url.path
        if request.method != "POST" or path not in {"/public/v2/rendezvous/consent", "/public/v2/letters"}:
            return await call_next(request)
        if path == "/public/v2/letters" and "x-snow-recovery-only" in request.headers:
            # The regular read-only path checks the subject, original request hash and cached result.
            # It rejects invalid headers and never creates a replacement letter.
            return await call_next(request)
        data = await request.json()
        if not isinstance(data, dict) or data.get("model") != base.DEMO_MODEL:
            return await call_next(request)
        if path.endswith("/consent"):
            return JSONResponse({"consent_token": "local-demo", "notice_version": data.get("notice_version"), "duration": "tab",
                                 "model_session_id": data.get("model_session_id"),
                                 "expires_at": (datetime.now(UTC) + timedelta(hours=12)).isoformat()})
        subject, store = request.state.subject_hash, app.state.async_store
        try:
            letter = LetterRequest.model_validate(data)
            app.state.proactive_message_service.prepare_letter(letter, subject)
        except (ValidationError, PublicSecurityError, ValueError):
            return refuse("invalid_proactive_authorization", 422)
        cache_id, day = f"proactive:{letter.request_id}", _day()
        if not await store.call("proactive_allowed", subject, "letter"):
            return refuse("proactive_messages_disabled", 403)
        status, _ = await store.call("claim_letter", cache_id, subject, request_hash(letter), day=day,
                                     character_id=letter.character_id, expires=_retention(day))
        if status == "existing":
            state, cached = await store.call("lookup_proactive", cache_id, subject, request_hash(letter))
            if state == "completed":
                return JSONResponse({**cached, "idempotent_replay": True})
            if state == "processing":
                return refuse("request_in_progress", 409)
            return refuse("request_result_unavailable", 410)
        if status == "conflict":
            return refuse("request_id_conflict", 409)
        if status != "claimed":
            return refuse(status, 429 if status == "letter_visit_limit" else 409)
        result = {"request_id": str(letter.request_id), "character_id": letter.character_id, "source": "letter", "status": "completed",
                  "message_id": cache_id, "content_blocks": [{"type": "message", "text": LETTERS[names[letter.character_id]]}],
                  "usage": {"provider_calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}, "model_called": False,
                  "terminal_error": "", "idempotent_replay": False}
        mark_reply(app.state.public_settings, subject, letter.character_id, letter.request_id, result)
        await store.call("complete_proactive", cache_id, result)
        # The writing animation may be interrupted by a reload. Save the result before waiting.
        await asyncio.sleep(1.2)
        return JSONResponse(result)

    if set(names.values()) != set(LETTERS):
        raise RuntimeError("the preview needs one line for everybody")
    app.user_middleware.append(Middleware(BaseHTTPMiddleware, dispatch=answer))


class Chirps:
    """Stands in for the speech supplier: one soft tone per character, higher or lower for each person. No words, no cost."""

    def synthesize(self, line, voice):
        from backend.snow_app.voice_pay.pricing import billable_characters
        from backend.snow_app.voice_pay.providers import SynthesisResult
        from backend.snow_app.voice_v1.providers import ai_wave

        rate, base_pitch, samples = 24000, 250 + int(voice.character_id[:4], 16) % 190, array("h")
        for char in line.text[:240]:
            if not char.isalnum():
                samples.extend([0] * int(rate * (.2 if char in "。！？…\n" else .1)))
                continue
            pitch, length = base_pitch * (1 + (ord(char) % 9 - 4) * .035), int(rate * .085)
            samples.extend(int(5200 * math.sin(math.pi * i / length) ** .6 * (math.sin(2 * math.pi * pitch * i / rate)
                               + .35 * math.sin(4 * math.pi * pitch * i / rate))) for i in range(length))
            samples.extend([0] * int(rate * .02))
        time.sleep(.6)
        return SynthesisResult(ai_wave(samples.tobytes(), rate), billable_characters(line.text))


def chirp(text: str, base_pitch: float, rate: int = 24000) -> bytes:
    """A soft tone per character of the text. Stands in for a voice; there are no words in it."""
    samples = array("h")
    for char in text[:240]:
        if not char.isalnum():
            samples.extend([0] * int(rate * (.2 if char in "。！？…\n" else .1)))
            continue
        pitch, length = base_pitch * (1 + (ord(char) % 9 - 4) * .035), int(rate * .085)
        samples.extend(int(5200 * math.sin(math.pi * i / length) ** .6 * (math.sin(2 * math.pi * pitch * i / rate)
                           + .35 * math.sin(4 * math.pi * pitch * i / rate))) for i in range(length))
        samples.extend([0] * int(rate * .02))
    return samples.tobytes()


# Three characters to try the drawing with. Everything here is made on this computer: tones, not her recordings,
# and placeholder files, not agreements.
DEMO_VOICES = ("芬妮", "米娅", "里芙")


def demo_voice_library(state: Path) -> Path:
    import hashlib
    import wave

    root = state / "voice-library-demo"
    if (root / "library.json").is_file():
        return root
    names = {row["display_name"]: row["character_id"] for row in json.loads(
        (APP / "backend/snow_app/mvp_character_registry.json").read_text(encoding="utf-8"))["characters"]}
    (root / "clips").mkdir(parents=True, exist_ok=True)
    (root / "rights").mkdir(exist_ok=True)
    digest = lambda data: hashlib.sha256(data).hexdigest()
    entries = []
    for at, name in enumerate(DEMO_VOICES):
        clips = []
        for number in range(3):
            pcm, out = chirp("演示用的合成音" * 9, 200 + 70 * at + 25 * number, 16000), io.BytesIO()
            with wave.open(out, "wb") as file:
                file.setnchannels(1), file.setsampwidth(2), file.setframerate(16000), file.writeframes(pcm)
            name_of_clip = f"d{at}{number}"
            (root / "clips" / f"{name_of_clip}.wav").write_bytes(out.getvalue())
            clips.append({"id": name_of_clip, "file": f"clips/{name_of_clip}.wav", "sha256": digest(out.getvalue())})
        rights = {}
        for party in ("performer", "game_owner"):
            text = LOCAL_TEST_RIGHTS + f"本机演示用的占位文件，不是真实授权。{name} {party}\n".encode()
            (root / "rights" / f"{at}-{party}.txt").write_bytes(text)
            rights[party] = {"file": f"rights/{at}-{party}.txt", "sha256": digest(text)}
        entries.append({"character_id": names[name], "clips": clips, "lines": [LETTERS[name], "这是演示用的试听台词，听听这个声音合不合适。"],
                        "rights": {**rights, "user_account_clone": True}})
    (root / "library.json").write_text(json.dumps({"schema": "project-snow-voice-library-1", "model": "qwen-audio-3.1-tts-plus",
                                                   "characters": entries}, ensure_ascii=False, indent=1), encoding="utf-8")
    return root


class DemoBailian:
    """Answers the voice calls like Bailian would, on this computer. Every new voice gets its own pitch."""

    def __init__(self):
        self.voices: dict[str, float] = {}
        self.made = 0

    def __call__(self, request):
        import httpx
        import random

        body = json.loads(request.content)
        if request.url.path.endswith("/customization"):
            step = body["input"]
            if step["action"] == "create_voice":
                time.sleep(1.5)
                voice, self.made = f"{step['target_model']}-{step['prefix']}-demo{self.made:04d}", self.made + 1
                self.voices[voice] = random.uniform(170, 430)
                return httpx.Response(200, json={"output": {"voice_id": voice}})
            if step["action"] == "query_voice":
                return httpx.Response(200, json={"output": {"status": "OK" if step["voice_id"] in self.voices else "UNDEPLOYED",
                                                            "target_model": "qwen-audio-3.1-tts-plus"}})
            if step["action"] == "list_voice":
                return httpx.Response(200, json={"output": {"voice_list": [{"voice_id": voice, "status": "OK"} for voice in self.voices]}})
            if step["action"] == "delete_voice":
                self.voices.pop(step["voice_id"], None)
                return httpx.Response(200, json={"output": {}})
        return httpx.Response(404, json={"code": "NotFound"})

    def socket(self, _url: str, _headers: dict):
        """Speech over the task protocol, answered here with a tone at this voice's pitch."""
        demo = self

        class Connection:
            def __init__(self):
                self.outbox, self.task, self.voice = [], "", ""

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_error):
                return False

            def event(self, name: str) -> str:
                return json.dumps({"header": {"event": name, "task_id": self.task}, "payload": {}})

            async def send(self, raw: str):
                message = json.loads(raw)
                action, payload = message["header"]["action"], message["payload"]
                if action == "run-task":
                    self.task, self.voice = message["header"]["task_id"], payload["parameters"]["voice"]
                    self.outbox.append(self.event("task-started"))
                elif action == "continue-task":
                    await asyncio.sleep(.6)
                    pcm = chirp(payload["input"]["text"], demo.voices.get(self.voice, 300.0))
                    self.outbox += [pcm[at:at + 48000] for at in range(0, len(pcm), 48000)]
                elif action == "finish-task":
                    self.outbox.append(self.event("task-finished"))

            async def recv(self):
                return self.outbox.pop(0)

        return Connection()


def let_the_demo_draw(app) -> None:
    import httpx

    vendor = DemoBailian()
    client = httpx.AsyncClient(transport=httpx.MockTransport(vendor))

    async def demo():
        return client
    # Only the voice calls look the client up here; chat keeps the real connection.
    app.state.provider_http.client = demo
    app.state.voice_sockets = vendor.socket


def let_the_demo_speak(app) -> None:
    from backend.snow_app.voice_v1.security import Voice

    app.state.speech.open([Voice(key=f"demo-{row['character_id']}", character_id=row["character_id"], provider="local",
                                 model="qwen-audio-3.1-tts-plus", kind="private_clone", source_sha256="0" * 64, provider_voice="chirps")
                           for row in app.state.chat_service.characters()], Chirps(), private_loopback=True, demo=True)


def offline_network(event, args):
    """Allow asyncio's local socket pair on Windows, but no remote sockets or DNS."""
    if event == "socket.connect" and isinstance(args[1], tuple) and args[1][0] in ("127.0.0.1", "::1"):
        return
    if event in {"socket.connect", "socket.sendto", "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}:
        raise PermissionError("offline preview")


def isolated_origin(app, origin, *, connected=False):
    """Reject other Hosts before the application can read or replace another preview's cookies."""
    from starlette.responses import RedirectResponse, Response

    async def serve(scope, receive, send):
        if scope["type"] == "http":
            host = dict(scope["headers"]).get(b"host", b"").decode("latin1")
            if "http://" + host != origin:
                response = RedirectResponse(origin + "/") if scope["method"] == "GET" else Response(status_code=403)
                return await response(scope, receive, send)
            if getattr(app.state, "preview_wardrobe", None) and scope["path"].startswith("/_local/wardrobe/"):
                response = app.state.preview_wardrobe.response(scope)
                return await response(scope, receive, send)
            if scope["method"] == "HEAD" and scope["path"] == "/_local/preview-ready":
                # The launcher can verify the listener without opening a session or touching the local database.
                mode = "X-Snow-Connected" if connected else "X-Snow-Offline"
                response = Response(status_code=204, headers={mode: "2.0.0", "Cache-Control": "no-store"})
                return await response(scope, receive, send)
        return await app(scope, receive, send)
    return serve


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--offline", action="store_true", help="independent launch preview, no external calls or voices")
    modes.add_argument("--connected", action="store_true", help="localhost with user-supplied model access, private voice and optional SMTP")
    parser.add_argument("--port", type=int)
    parser.add_argument("--isolated-review", action="store_true",
                        help="offline only, with a separate hostname, account store and cookies per port")
    parser.add_argument("--feedback-review", action="store_true",
                        help="separate offline feedback review on snow-feedback.localhost, without a seeded account")
    parser.add_argument("--state", type=Path, help="accounts, records and keys of this copy")
    parser.add_argument("--spine", type=Path, default=APP / "runtime/spine-stage/2026.12.08.01/public")
    parser.add_argument("--scene-art", type=Path)
    parser.add_argument("--frontend", type=Path, help="a built copy of the pages instead of the working files")
    parser.add_argument("--voice", choices=("draw", "demo", "credit"), default="draw",
                        help="draw: the September recordings and the real Bailian with the key you type; demo: tones, no request leaves "
                             "this computer; credit: the older voice credit")
    parser.add_argument("--voice-library", type=Path, help="a library built by scripts/build_voice_library.py")
    parser.add_argument("--bailian-workspace", default="", help="a Beijing workspace id, for its own domain instead of dashscope.aliyuncs.com")
    args = parser.parse_args()
    if args.isolated_review and (not args.offline or args.feedback_review or not args.port or not 1024 <= args.port <= 65535):
        parser.error("--isolated-review requires --offline and an explicit port from 1024 to 65535")
    if args.feedback_review and (not args.offline or args.port not in (None, 8904)):
        parser.error("--feedback-review requires --offline and its own port 8904")
    if args.offline:
        if args.state or args.bailian_workspace or args.voice_library or args.voice != "draw":
            parser.error("--offline owns its state and does not accept voice options")
        args.port = 8904 if args.feedback_review else args.port or 8903
        args.state = APP / "runtime" / ("offline-feedback-2.0.0-8904" if args.feedback_review else f"offline-2.0.0-{args.port}")
        if args.isolated_review:
            args.state = APP / "runtime" / f"offline-review-2.0.0-{args.port}"
        args.voice = "off"
        sys.addaudithook(offline_network)
    else:
        args.port = args.port or (8903 if args.connected else 8900)
        args.state = args.state or (APP / "runtime" / f"offline-2.0.0-{args.port}" if args.connected else STATE)
        if args.voice == "draw" and args.voice_library is None:
            args.voice_library = recorded_voices()
    args.state = args.state.resolve()
    marker = args.state / ".connected"
    if marker.exists() and not args.connected:
        parser.error("a connected account store cannot be reopened with browser-visible email codes")
    if args.connected and args.voice == "credit":
        parser.error("the connected preview does not offer payments")
    if args.bailian_workspace and not re.fullmatch(r"[a-z0-9-]{1,63}", args.bailian_workspace):
        parser.error("a workspace id has lowercase letters, digits and dashes only")
    if args.voice == "draw" and args.voice_library is None:
        if args.connected:
            parser.error("the connected preview requires a prepared private voice library")
        print("没有找到录音做成的声线库（scripts/build_voice_library.py），先用提示音演示。", flush=True)
        args.voice = "demo"
    library = args.voice_library.resolve() if args.voice == "draw" else None
    args.scene_art = args.scene_art or painted_art(allow_placeholder=not args.offline)
    args.extra_environment = environment(args.state, args.scene_art, args.voice, library, args.bailian_workspace)
    args.data_archive, args.media, args.stickers = base.PUBLIC_DATA, base.MEDIA, base.STICKERS
    if args.offline or args.connected:
        args.media = offline_package(base.MEDIA, "d229a818f24347859b9c00c878451ea55e6825de86c770244263c0c821d8643f")
        args.stickers = offline_package(base.STICKERS, "5f3cfc032396883853932768bfef5d6a43851fcc1d650abe387a66e90d5947e5")
    args.data_root, args.receipt = APP / "runtime/communicator-data/2026.12.01.1", None
    logging.disable(logging.CRITICAL)
    app, origin = base.build_app(args)
    if args.connected or args.offline:
        from scripts.preview_wardrobe import PreviewWardrobe
        app.state.preview_wardrobe = PreviewWardrobe(APP / "runtime" / "wardrobe")
    if args.connected:
        from scripts.local_preview_mail import PreviewMail

        if args.voice == "draw" and len(app.state.voice_library.characters) != len(LETTERS):
            raise RuntimeError("the connected preview requires the complete voice roster")
        marker.touch(exist_ok=True)
        mail = app.state.preview_mail = PreviewMail(app.state.account_gate.accounts)
        app.state.local_code_delivery = mail.delivery
    let_the_demo_write(app)
    if args.voice == "credit":
        let_the_demo_speak(app)
    elif args.voice == "demo":
        let_the_demo_draw(app)
    if not args.feedback_review and not args.isolated_review:
        seat_the_admin(app, args.state)
    import uvicorn

    if args.voice == "draw":
        drawn = len(app.state.voice_library.characters)
        print(f"角色声音：{library.name} 里 {drawn} 位角色的录音。抽声音和合成会真的发到阿里云百炼，用你在页面上填的 Key，"
              f"费用记在你的百炼账户。", flush=True)
    if args.offline or args.connected:
        app = isolated_origin(app, origin, connected=args.connected)
    label = "本机前瞻" if args.offline else "本机完整版"
    print(f"小吉终端 2.0.0 · {label} · {origin}/", flush=True)
    try:
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, log_config=None, proxy_headers=False)
    finally:
        if args.connected:
            mail.stop()


if __name__ == "__main__":
    main()
