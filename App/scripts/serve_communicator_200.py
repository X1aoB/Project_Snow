"""Run the integrated product on loopback with local demo replies and opt-in BYOK."""
from __future__ import annotations

import argparse
import asyncio
import base64
from collections import OrderedDict
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import secrets
import sys
import tarfile
import tempfile
import threading
import time

APP = Path(__file__).resolve().parents[1]
HOME = Path.home()
DEMO_MODEL = "snow-local-demo"
PUBLIC_DATA = HOME / ".codex/worktrees/snow-1.4.1/App/runtime/release-1.4.1/release-ops/data-2026.12.01.1.tar"
MEDIA = HOME / ".codex/worktrees/u4-public-media/Project_Snow/runtime/u4-public-release/2026.09.09.character.1"
STICKERS = HOME / "Desktop/Myprojects/Project_Snow_0.9.0/App/media/releases/2026.08.19.sticker.1"


# Authored samples for the offline guide. No model, live credentials or additional storage.
# Only the prompts go into the local config. The reply follows the real stream and receipt path.
OFFLINE_OPENERS = {
    "你刚刚在忙什么？": ("刚好有一件小事想和你分享。", "gentle_smile", "none"),
    "我给你准备了一个惊喜！": ("给我的？等一下，让我先猜猜……我可以睁开眼睛了吗？", "surprised", "startle"),
    "今天有点累，陪我坐一会儿吧。": ("来，往这边坐一点。我们就这样待一会儿，什么都不用说。", "concerned", "lean_in"),
    "一起去看落日吧。": ("好呀。太阳快落下去的那几分钟，云边会镶一圈金色。", "happy", "lean_in"),
    "晚安，明天见。": ("晚安。明天见面的时候，记得告诉我你做了什么梦。", "relieved", "none"),
}
OFFLINE_MOMENTS = {
    "伊切尔": "我在数窗外的小鸟。刚才有一只落在窗台上，歪着头看了我好久。",
    "克罗瑞娜": "刚把茶泡好。您来得正好，第一杯还烫，稍等片刻再喝吧。",
    "凯茜娅": "刚把唱片翻了个面。你猜怎么着？最好听的那首偏偏在最后。",
    "卜卜": "嘿嘿，我在叠纸星星！差最后一颗就满一瓶了，要不这颗你来？",
    "奈莉德": "在试一杯新的特调。先闻闻看，你能猜到里头放了哪两种果子吗？",
    "妮塔": "刚把无人机修好。还省了两个零件……等等，我再核对一下图纸！",
    "安卡希雅": "在找隐藏关卡的入口。第二个手柄已经连好了，来不来？",
    "恩雅": "刚把晒好的毯子收回来。你摸摸，上面还有太阳的温度呢。",
    "晴": "练完最后一组，正在松一松肩膀。你也坐了挺久了吧？跟我一起动动。",
    "猫汐尔": "在给书里的插画编页码。翻到这一页的时候，我想起你了。",
    "琴诺": "我、我在试新的饼干模具。这个边上有点歪的，是一只小猫……看得出来吗？",
    "瑟瑞斯": "刚巡完一圈。路上捡到一枚书签，正打算给它找回主人。",
    "米娅": "在挑散步的路线。今天想绕一点远路，你要不要陪我呀？",
    "肴": "在等汤开。你帮我盯一会儿，我就闭一分钟眼睛……真的，一分钟。",
    "胧嫣": "在替花枝换水。你看，这一朵比昨天又舒展了一点。",
    "芙提雅": "刚记下一组很漂亮的数据！别走，给我一张纸，我画给你看。",
    "芬妮": "刚赢下一局，正准备看回放。来来来，你可得好好看看最后那几秒！",
    "苔丝": "在练一个小把戏。看仔细喽，刚才那枚硬币跑到哪儿去了？",
    "茉莉安": "在挑一张适合装进相框的照片。恰好，你来替我选一张可好？",
    "薇蒂雅": "在想一道很有意思的谜题。你先坐，给我一个提示就好。",
    "辰星": "在试新茶。第二泡的味道刚好，来尝一口。",
    "里芙": "刚把资料按日期排好。最上面那份是留给你的，我已经标出了重点。",
}


# Offline fixtures only. The real service improvises the opening from the
# verified scene and does not use or receive any of these sample lines.
OFFLINE_ENCOUNTERS = (
    ("这张照片拍糊了，光斑倒像一群小鱼。你能数出几条？",
     "右下角还藏了一条。要不就留这张，清楚的那张反而没意思。"),
    ("我把纸飞机的机翼折反了，它居然会自己拐回来。你要试一下吗？",
     "接住！刚才还在我手心打转的那架，这次飞到你那儿了。"),
    ("听，刚才那段旋律又响了。你说，是不是有人在偷偷练琴？",
     "这回弹到最后一个音了。隔着这么远，我都替她松了口气。"),
)


def offline_continuation(chat):
    if chat.communication_channel != "in_person":
        return None
    for turn in reversed(chat.recent_history):
        if turn.role == "assistant":
            if turn.communication_channel == "in_person":
                return next((line for opening, line in OFFLINE_ENCOUNTERS if turn.content == opening), None)
            break
    return None


def offline_turn(name, message, channel):
    """Sample specific cues without echoing arbitrary input or inventing a change of location."""
    prompt = str(message or "").strip().rstrip("。？！!?")
    if channel == "in_person" and name == "苔丝" and prompt in {"你耳朵红了", "你脸红了"}:
        return "明明说好看我的手……你怎么偏偏盯着我看呀。", "embarrassed", "none"
    for cue, (text, expression, motion) in OFFLINE_OPENERS.items():
        if prompt == cue.rstrip("。？！!?"):
            if cue == "你刚刚在忙什么？":
                text = OFFLINE_MOMENTS.get(name, text)
            else:
                from scripts.communicator_demo_round import GUIDE_LINES, MOMENTS
                if cue == "今天有点累，陪我坐一会儿吧。" and name in MOMENTS:
                    text = MOMENTS[name][1]
                elif name in GUIDE_LINES:
                    index = {"我给你准备了一个惊喜！": 0, "一起去看落日吧。": 1, "晚安，明天见。": 2}.get(cue)
                    if index is not None:
                        text = GUIDE_LINES[name][index]
            if channel != "in_person":
                expression, motion = "neutral", "none"
            return text, expression, motion
    return None


def recalled_demo_line(question, values):
    """Prefer the signed observation addressed by a demo question."""
    terms={question[i:i+2] for i in range(len(question)-1)}-{"你还","还记","记得","得吗"}
    def relevance(value):
        return sum(term in value for term in terms), "分析员说" in value
    return max(values,key=relevance,default="")


def prepare_data(archive, destination):
    if not destination.is_dir():
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            root = Path(temp) / "data"
            root.mkdir()
            with tarfile.open(archive) as source:
                for item in source:
                    if not (item.isdir() or item.isfile()) or not (root / item.name).resolve().is_relative_to(root):
                        raise ValueError("unexpected release archive entry")
                    source.extract(item, root, filter="data")
            check_data(root,verify_files=True)
            root.rename(destination)
    check_data(destination)
    return destination


def check_data(path, *, verify_files=False):
    digest = hashlib.sha256((path / "manifest.json").read_bytes()).hexdigest()
    if digest != "fc29b289e717ce767745d2496d3d7a8dbef726c01a132b74b23fd34e11ba460d":
        raise ValueError("1.4.1 public data manifest mismatch")
    if verify_files:
        if str(APP) not in sys.path:
            sys.path.insert(0,str(APP))
        from backend.snow_app.data_release import verify_data_release
        verify_data_release(path,"2026.12.01.1")


def environment(args):
    data = prepare_data(args.data_archive, args.data_root)
    offline = getattr(args, "offline", False)
    # Each local launcher supplies its own settings. Never borrow a different preview's credentials.
    for key in list(os.environ):
        if key.startswith("PUBLIC_"):
            del os.environ[key]
    for line in (APP / "ops/candidate-flags/2.0.0.env").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, value = line.split("=", 1)
            os.environ[key] = value
    # Never inherit a provider account, production DSN, credential file or model vault.
    for key in list(os.environ):
        if key.endswith("_FILE") or key.startswith(("MVP_CHAT_", "DASHSCOPE_", "OPENAI_", "PUBLIC_DATABASE_", "TURNSTILE_", "PUBLIC_FEEDBACK_", "QDRANT_", "NEO4J_")):
            del os.environ[key]
    # Cookies do not distinguish ports. Use a different host from the private BYOK copy.
    origin = f"http://localhost:{args.port}" if offline or getattr(args, "connected", False) else f"http://127.0.0.1:{args.port}"
    if offline and getattr(args, "feedback_review", False):
        # A separate hostname also isolates cookies from the occupied localhost preview.
        origin = f"http://snow-feedback.localhost:{args.port}"
    elif offline and getattr(args, "isolated_review", False):
        origin = f"http://snow-preview-{args.port}.localhost:{args.port}"
    os.environ.update(PYTHON_DOTENV_DISABLED="1", PUBLIC_ORIGIN=origin, PUBLIC_DEVELOPMENT_ORIGINS=origin,
        PUBLIC_ALLOW_INSECURE_DEV="true", PUBLIC_AUTO_CREATE_SCHEMA="true", PUBLIC_DATABASE_URL="sqlite+pysqlite:///:memory:",
        PUBLIC_DATA_VERSION="2026.12.01.1", DATA_ROOT=str(data), APP_RUNTIME=str(data), PUBLIC_DATA_ROOT=str(data),
        PUBLIC_APP_VERSION="2.0.0", PUBLIC_MEDIA_ROOT=str(args.media), PUBLIC_MEDIA_VERSION=args.media.name,
        PUBLIC_STICKER_ROOT=str(args.stickers), PUBLIC_STICKER_VERSION=args.stickers.name,
        PUBLIC_SPINE_STAGE_ROOT=str(args.spine), PUBLIC_ENABLED_PROVIDERS="openai,deepseek,dashscope,zhipu,moonshot,anthropic,xai,gemini,relay",
        PUBLIC_SUBSCRIPTION_ENABLED="false", PUBLIC_ARRIVAL_PROBABILITY="1",
        QDRANT_URL="http://127.0.0.1:1", EMBEDDING_URL="http://127.0.0.1:1", NEO4J_URI="bolt://127.0.0.1:1",
        APP_REVISION="", GIT_SHA="")
    for key in ("PUBLIC_STATE_HMAC_KEY", "PUBLIC_CREDENTIAL_KEY", "PUBLIC_IP_HMAC_KEY", "PUBLIC_QQ_KEY"):
        os.environ[key] = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    # The standalone communicator has no key ring, persistent account DB or cloud-object directory.
    # serve_local_200.py supplies these together only for the full preview.
    os.environ.update(PUBLIC_ACCOUNTS_V1="false", PUBLIC_CLOUD_RECORDS_V1="false",
                      PUBLIC_VOICE_DRAW_V1="false", PUBLIC_VOICE_BILLING_V1="false", PUBLIC_VOICE_V1="false")
    os.environ.update(getattr(args, "extra_environment", {}))
    return origin


def preview_byok_origin(request, origin):
    server = request.scope.get("server")
    return bool(server and server[0] == "127.0.0.1" and request.client
                and request.client.host == "127.0.0.1"
                and str(request.base_url).rstrip("/") == origin
                and request.headers.get("origin") == origin)


def production_policy():
    """What the web server in front of the application lets a page load. Sent here too, so a page that works here also works there."""
    policy, = re.findall(r'Content-Security-Policy "([^"]+)"', (APP / "infra/Caddyfile").read_text(encoding="utf-8"))
    return policy


def install_preview_access(app, origin, *, offline=False, connected=False):
    from fastapi.responses import JSONResponse, RedirectResponse
    from starlette.middleware import Middleware
    from starlette.middleware.base import BaseHTTPMiddleware

    policy = production_policy()
    if offline:
        policy = ("default-src 'self'; img-src 'self' data:; style-src 'self'; style-src-elem 'self'; "
                  "style-src-attr 'unsafe-inline'; script-src 'self'; frame-src 'none'; connect-src 'self'; "
                  "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")

    async def access(request, call_next):
        if offline and (request.url.path.startswith("/public/v1/byok/") or request.url.path.rstrip("/") == "/public/v1/feedback"):
            return JSONResponse({"detail": {"code": "offline_preview"}}, status_code=403)
        if not (offline or connected) and request.method == "GET" and request.url.hostname == "localhost":
            query = "?" + request.url.query if request.url.query else ""
            return RedirectResponse(origin + request.url.path + query, status_code=307)
        if request.method == "POST" and (request.url.path == "/public/v1/byok/session"
                                         or connected and (request.url.path.startswith("/public/v2/account/") or request.url.path == "/public/v1/feedback")):
            request.state.local_preview_byok = preview_byok_origin(request, origin)
        if (offline or connected) and request.method == "POST" and request.url.path.startswith("/public/v2/activities/"):
            request.state.local_activities = preview_byok_origin(request, origin)
            request.state.local_preview_byok = connected and request.state.local_activities
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = policy
        # Pages change while they are being reviewed; the browser must never show an older one.
        if request.method == "GET" and not request.url.path.startswith(("/public/", "/assets/", "/media/")):
            response.headers["Cache-Control"] = "no-store"
        if request.method == "GET" and request.url.path == "/public/v1/config" and response.status_code == 200:
            body = json.loads(b"".join([chunk async for chunk in response.body_iterator]))
            body["group_chat"]["local_preview"] = True
            if offline:
                body["offline_preview"] = True
            if connected:
                body["local_connected"] = True
                body["local_mail"] = app.state.preview_mail.status()
            if offline or connected:
                wardrobe = getattr(app.state, "preview_wardrobe", None)
                if wardrobe and (catalog := wardrobe.describe()):
                    body["local_wardrobe"] = catalog
                body["offline_openers"] = list(OFFLINE_OPENERS)
            return JSONResponse(body, headers={"Content-Security-Policy": policy, "Cache-Control": "no-store"})
        return response

    app.user_middleware.append(Middleware(BaseHTTPMiddleware, dispatch=access))


def build_app(args):
    origin = environment(args)
    sys.path.insert(0, str(APP))
    from fastapi.responses import JSONResponse, Response, StreamingResponse
    from starlette.middleware import Middleware
    from starlette.middleware.base import BaseHTTPMiddleware
    from scripts.communicator_demo_round import DemoRound, select_demo_speakers, local_conversation
    from backend.snow_app import group_conversation
    from backend.snow_app.group_contracts import GroupError, request_hash, validate_envelope
    from backend.snow_app.group_delivery import GroupDeliveryJournal, durable_document, packet
    from backend.snow_app.group_generation import GroupSources, addressed_speakers
    from backend.snow_app.group_protocol_v2 import apply_continuity, priority_speakers, site_now
    from backend.snow_app.group_memory import attach_group_memories, prepare_group_memories
    from backend.snow_app.voice_marks import mark_round
    from backend.snow_app.public_contracts import DialogueV2ChatRequest, PresenceArrivalV2Request, SceneInvitation
    from backend.snow_app.arrival_ticket import ArrivalTicketExpired
    from backend.snow_app.public_security import PublicSecurityError
    from backend.snow_app.dialogue_v2_service import DialogueV2Service
    from backend.snow_app.public_main import app, _model_request_body, _request_hash

    if args.frontend:
        from starlette.staticfiles import StaticFiles
        folders = {"public_frontend": ("public_frontend", True), "shared_immersive_design": ("frontend/shared",False),
                   "shared_immersive_assets": ("frontend/assets/immersive",False)}
        for route in app.routes:
            if getattr(route, "name", None) in folders:
                folder, html = folders[route.name]
                route.app = StaticFiles(directory=args.frontend/folder, html=html)
    service = app.state.chat_service
    characters = {row["character_id"]: row["display_name"] for row in service.characters()}
    if len(characters) != 22 or any(not row.get("avatar") or not row.get("expression_manifest_url") for row in service.characters()):
        raise RuntimeError("the published character media has not passed verification")
    if service.stickers.verify()["status"] != "ok":
        raise RuntimeError("the sticker catalog has not passed verification")
    registry = GroupSources(service).registry()
    receipts = OrderedDict()
    solo = DialogueV2Service(service, app.state.public_settings)
    def retain(key, digest, result):
        receipts[key] = digest, result, time.monotonic()+600
        if len(receipts)>512:
            receipts.popitem(last=False)

    # Dialogues are authored samples. They illustrate speaker changes and do not claim to quote the game.
    samples = {
        "伊切尔":"我坐在这儿听。你说的那件事，可以再讲一点吗？",
        "克罗瑞娜":"先听听各位的意见。需要我做什么，请尽管开口。",
        "凯茜娅":"哦？这件事倒让我有点好奇。你先说，我听着。",
        "卜卜":"来了来了！我给大家腾个位子，慢慢聊。",
        "奈莉德":"我想先弄清楚，你最在意的是哪一部分。",
        "妮塔":"这活儿听起来不赖。说说看，我们从哪儿开始？",
        "安卡希雅":"收到组队邀请。先听队友发言，再决定下一步。",
        "恩雅":"都坐好了？那就一个个来，大家都有时间说。",
        "晴":"嗯，我在。分析员，这次想从什么地方说起？",
        "猫汐尔":"我听见了。先把大家的话记下来，再一起想办法。",
        "琴诺":"那、那个……我也可以说说我的想法吗？",
        "瑟瑞斯":"我在听。先把事情说清楚，之后一起安排。",
        "米娅":"好呀。我把刚才提到的几件事记在这里，等大家一起挑。",
        "肴":"那我就找个舒服的位置听着。有需要再叫我呀。",
        "胧嫣":"我也到了。刚才说到哪里了？",
        "芙提雅":"我有个想法！先把问题记下来，大家轮流试一种办法。",
        "芬妮":"那就交给我先来。你们听听，这样安排怎么样？",
        "苔丝":"先别急着揭晓答案，让我猜猜你准备了什么。",
        "茉莉安":"既然都到齐了，我也想听听各位的见解。",
        "薇蒂雅":"有意思。你先说你的看法，我们再接着谈。",
        "辰星":"明白。先从眼前这件事说起，免得漏掉细节。",
        "里芙":"收到。先听大家的意见，我在这里。",
    }
    followups=("刚才那一点，我们要继续说下去吗？","我想再听一听刚才那位的想法。","说到这里，还有谁想补充？")
    if set(samples)!=set(characters.values()):
        raise RuntimeError("demo lines must match the published roster")
    offline = getattr(args, "offline", False)
    connected = getattr(args, "connected", False)
    if (offline or connected) and set(OFFLINE_MOMENTS) != set(characters.values()):
        raise RuntimeError("offline guide must cover the full roster")
    usage = {"accounting_status":"confirmed","provider_calls":0,"input_tokens":0,"output_tokens":0,"total_tokens":0}

    async def preview(request, call_next):
        path = request.url.path
        if request.method != "POST" or not any(piece in path for piece in ("/chat/", "/presence/arrival", "/proactive/")):
            return await call_next(request)
        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse({"detail":{"code":"invalid_request"}},422)
        if not isinstance(payload,dict):
            return JSONResponse({"detail":{"code":"invalid_request"}},422)
        data = payload.get("chat") or payload.get("summary") or payload
        if not isinstance(data,dict) or data.get("model") != DEMO_MODEL:
            return await call_next(request)
        while receipts and next(iter(receipts.values()))[2] <= time.monotonic():
            receipts.popitem(last=False)
        if path.startswith("/public/v2/group/"):
            if path not in {"/public/v2/group/chat/stream", "/public/v2/group/chat/summarize", "/public/v2/group/chat/stop"}:
                return await call_next(request)
            operation = "summary" if path.endswith("/summarize") else "chat"
            try:
                data = validate_envelope(payload,operation,wire_bytes=len(await request.body()))
            except GroupError as exc:
                return JSONResponse({"detail":{"code":exc.code}},exc.status)
            key = (request.state.subject_hash,operation,data["request_id"])
            digest = request_hash(payload)
            replay = key in receipts
            if replay and receipts[key][0] != digest:
                return JSONResponse({"detail":{"code":"request_id_conflict"}},409)
            if request.headers.get("X-Snow-Recovery-Only") == "1" and not replay:
                return JSONResponse({"detail":{"code":"request_result_unavailable"}},410)
            instruction = "".join(b.get("text","") for b in data.get("content_blocks",[]))
            stopping = path == "/public/v2/group/chat/stop"
            modern = payload["protocol"] == "public-group-chat-v2"
            if stopping and not modern:
                return JSONResponse({"detail":{"code":"invalid_request"}},422)
            if not stopping and not replay and "演示限流" in instruction:
                return JSONResponse({"detail":{"code":"rate_limit_exceeded","retry_after_seconds":15}},429)
            if not stopping and not replay and "演示失败" in instruction:
                return JSONResponse({"detail":{"code":"generation_validation"}},422)
            if not replay:
                base = dict(protocol=payload["protocol"],request_id=data["request_id"],group_id=data["group_id"],usage=usage,idempotent_replay=False)
                if payload["protocol"].endswith("-v2"):
                    try:
                        base.update(apply_continuity(data, operation, site_now()))
                    except GroupError as exc:
                        return JSONResponse({"detail":{"code":exc.code}},exc.status)
                    if not stopping and data.get("trigger") == "proactive" and not await app.state.async_store.call(
                            "proactive_allowed", request.state.subject_hash, "group"):
                        return JSONResponse({"detail":{"code":"proactive_messages_disabled"}},403)
                if operation == "summary":
                    result = dict(base,summary="本群已经讨论过几轮话题，成员依次交换了想法。",summary_through_seq=data["target_through_seq"])
                else:
                    scope = data.get("participants") or data["members"]
                    if not set(scope) <= characters.keys():
                        return JSONResponse({"detail":{"code":"invalid_group_members"}},422)
                    version2 = payload["protocol"].endswith("-v2")
                    priority = addressed_speakers(data, registry) if version2 else priority_speakers(data)
                    priority = [cid for cid in priority if cid in scope]
                    available = app.state.group_service.sources.available(scope)
                    unavailable = [{"character_id":cid,"reason":"character_data_unavailable"} for cid in scope if cid not in available]
                    priority = [cid for cid in priority if cid in available]
                    candidates = [cid for cid in scope if cid in available]
                    if not candidates and not stopping:
                        return JSONResponse({"detail":{"code":"group_members_unavailable"}},503)
                    conversational = version2 and group_conversation.natural(data)
                    scripted = []
                    if stopping:
                        speakers = []
                    elif conversational:
                        scripted = local_conversation(data, candidates, registry, samples)
                        speakers = [row["character_id"] for row in scripted]
                    elif version2:
                        speakers = select_demo_speakers(data, candidates, priority)
                    else:
                        speakers = list(dict.fromkeys([*priority, *candidates]))[:3]
                    partial = "演示未完" in instruction
                    recall=prepare_group_memories(app.state.public_settings,request.state.subject_hash,data) if "记得" in instruction else {}
                    rows = []
                    demo_sticker = payload["protocol"].endswith("-v2") and ("演示贴纸" in instruction or any(
                        block["type"]=="sticker" for block in data.get("content_blocks",[])))
                    for i,cid in enumerate(speakers[:max(1,len(priority))] if partial else speakers):
                        name = characters[cid]
                        gathering = data["communication_channel"] == "in_person"
                        line = followups[(len(data["recent_history"])+i)%len(followups)] if data.get("trigger")=="continue" else samples[name]
                        if scripted:
                            line = scripted[i]["content_blocks"][0]["text"]
                        if recall.get(cid):
                            line="我记得，"+recalled_demo_line(instruction,[item["value"] for item in recall[cid]])
                        blocks = [{"type":"speech" if gathering else "message","text":line}]
                        if demo_sticker and not gathering:
                            hint=instruction+" 发个表情" if "演示贴纸" in instruction else instruction
                            allowed=service.sticker_candidates(request_id=data["request_id"],character_id=cid,message=hint)
                            if allowed:
                                sticker=allowed[0]
                                blocks=[{"type":"sticker","asset_id":sticker["asset_id"],"caption":sticker.get("caption") or "贴纸"}]
                                demo_sticker=False
                        if gathering and i == 1:
                            blocks.insert(0,{"type":"action","text":"转向刚才说话的人，轻轻点头。"})
                        row = dict(utterance_index=i,character_id=cid,content_blocks=blocks,used_document_ids=[])
                        if gathering:
                            row["performance"] = {"expression_state":["happy","focused","gentle_smile"][i],"stage_motion":["lean_in","none","none"][i]}
                        rows.append(row)
                    result = dict(base,communication_channel=data["communication_channel"],disposition="partial" if partial else "complete",utterances=rows,unavailable_members=unavailable)
                    if payload["protocol"].endswith("-v2"):
                        result["delivery_version"] = 2
                        result["usage"] = {**usage, "calls": []}
                        settings = app.state.public_settings
                        subject = request.state.subject_hash
                        # A retained demo need not keep credentials or the original request object.
                        memory_fields = ("request_id","communication_channel","group_id","members","participants","trigger",
                                         "content_blocks","local_day_key","memories")
                        memory_input = {k:data[k] for k in memory_fields if k in data}
                        mark_round(settings, subject, data["request_id"], result)
                        result = DemoRound(result, lambda state: attach_group_memories(settings, subject, memory_input, state),
                                           pre_stopped=stopping, interval=.43 if conversational else .65)
                retain(key,digest,result)
                if not stopping and "演示恢复" in instruction:
                    return JSONResponse({"detail":{"code":"request_in_progress"}},409)
            result = receipts[key][1]
            if isinstance(result, DemoRound):
                if stopping:
                    return JSONResponse({**result.state(stop=True), "idempotent_replay":replay})
                return StreamingResponse(result.packets(replay), media_type="text/event-stream",
                                         headers={"Cache-Control":"no-store","X-Accel-Buffering":"no"})
            if operation == "summary":
                return JSONResponse({**result,"idempotent_replay":replay})
            async def packets():
                for event in GroupDeliveryJournal(durable_document(result), replay).packets():
                    yield event
                    if not replay:
                        await asyncio.sleep(0.10)
            return StreamingResponse(packets(), media_type="text/event-stream", headers={"Cache-Control":"no-store"})
        cid = data.get("character_id")
        text = samples.get(characters.get(cid), "我在听，接下来想聊什么？")
        if path.endswith("/presence/arrival"):
            result = {"arrival_id": data.get("arrival_id"), "character_id": cid, "reaction": None, "usage": usage}
            if path != "/public/v2/presence/arrival" or not offline:
                return JSONResponse(result)
            try:
                envelope = PresenceArrivalV2Request.model_validate(data)
                subject = request.state.subject_hash
                key = (subject, "arrival", str(envelope.arrival_id))
                digest = _request_hash(_model_request_body(envelope))
                if key in receipts:
                    if receipts[key][0] != digest:
                        return JSONResponse({"detail": {"code": "request_id_conflict"}}, 409)
                    return JSONResponse({**receipts[key][1], "idempotent_replay": True})
                if request.headers.get("X-Snow-Recovery-Only") == "1":
                    return JSONResponse({"detail": {"code": "request_result_unavailable"}}, 410)
                joined = app.state.public_store.request_result("scene-action:" + str(envelope.arrival_id), subject)
                solo.prepare_arrival(envelope, subject, joined)
            except ArrivalTicketExpired:
                return JSONResponse({"detail": {"code": "arrival_ticket_expired"}}, 410)
            except (ValueError, PublicSecurityError):
                return JSONResponse({"detail": {"code": "invalid_arrival_ticket"}}, 422)
            if envelope.arrival_mode == "encounter":
                opening, _ = secrets.choice(OFFLINE_ENCOUNTERS)
                result["reaction"] = {"content_blocks": [{"type": "speech", "text": opening}],
                                      "expression_state": "gentle_smile", "stage_motion": "none"}
            retain(key, digest, result)
            return JSONResponse(result)
        if path.endswith("/summarize"):
            return JSONResponse({"request_id":data.get("request_id"),"summary":"分析员和角色在通讯器中交换了近况。","usage":usage})
        if path.endswith("/stream"):
            channel = data.get("communication_channel","text")
            kind = "speech" if channel == "in_person" else "message"
            expression, motion = "gentle_smile", "none"
            turn = None
            if (offline or connected) and cid in characters:
                turn = offline_turn(characters[cid], data.get("message"), channel)
                if turn:
                    text, expression, motion = turn
            done = dict(content_blocks=[{"type":kind,"text":text}],communication_channel=channel,
                        expression_state=expression,stage_motion=motion,usage=usage,truncated=False)
            if path=="/public/v2/chat/stream":
                subject=request.state.subject_hash
                key=(subject,"solo",data.get("request_id"))
                digest=request_hash(payload)
                if key in receipts:
                    if receipts[key][0]!=digest:
                        return JSONResponse({"detail":{"code":"request_id_conflict"}},409)
                    done=receipts[key][1]
                    text=done["content_blocks"][0]["text"]
                else:
                    if request.headers.get("X-Snow-Recovery-Only")=="1":
                        return JSONResponse({"detail":{"code":"request_result_unavailable"}},410)
                    try:
                        envelope=DialogueV2ChatRequest.model_validate(payload)
                        context,world,frame,intent=solo.validate_chat(envelope,subject)
                    except ValueError:
                        return JSONResponse({"detail":{"code":"invalid_dialogue_context"}},422)
                    chat=envelope.chat
                    if offline and not turn and (continuation := offline_continuation(chat)):
                        text = continuation
                        done["content_blocks"][0]["text"] = text
                    if "记得" in chat.message and context.memories:
                        text="我记得，"+recalled_demo_line(chat.message,[memory.value for memory in context.memories])
                        done["content_blocks"][0]["text"]=text
                    memories=[solo._memory(context,chat.request_id,"user_statement",clause.text)
                              for clause in frame.clauses if clause.completed_ordinary]
                    if channel=="text":
                        memories.extend(solo._communicator_topics(context,chat,frame,memories))
                    action = None
                    # A selected, immediate invitation follows the normal scene transition.
                    # Never infer a move from unstructured sample dialogue.
                    if (intent and chat.movement_location_id and intent.time_scope == "now"
                            and intent.operation not in {"cancel", "defer"} and solo.settings.scene_actions_v2):
                        waiting = channel == "text"
                        context.active_invitation = SceneInvitation(invitation_id=f"invite:{chat.request_id}",
                            location_id=intent.location_id, activity_id=intent.activity_id, time_scope="now",
                            status="accepted") if waiting else None
                        world, action = solo._move(world, chat, intent, waiting=waiting)
                        place = action["location_name"]
                        start = {"里芙": "亲爱的，", "芬妮": "达令，"}.get(characters[cid], "好呀，")
                        text = start + (f"我在{place}等你。" if waiting else f"走吧，我们一起去{place}。")
                        done["content_blocks"][0]["text"] = text
                        done["movement_status"] = action
                        memories.append(solo._memory(context, chat.request_id,
                            "assistant_commitment" if waiting else "shared_scene_event",
                            f"约定在{place}会合" if waiting else f"一起到达{place}", intent.location_id))
                    solo._finish(done,context,world,chat,subject,memories, action)
                    retain(key,digest,done)
            return Response(packet("delta",{"block_index":0,"block_type":kind,"text":text})+packet("done",done),media_type="text/event-stream")
        return JSONResponse({"detail":{"code":"group_feature_disabled"}},409)

    # The regular origin, bounded-body, subject cookie and rate guards run outside this adapter.
    if offline or connected:
        service.mvp.local_conversation_style = True
        app.state.install_preview_activities()
        # The frontend is mounted at / and must remain behind every local API route.
        app.router.routes.sort(key=lambda route: getattr(route, "name", "") == "public_frontend")
    install_preview_access(app, origin, offline=offline, connected=connected)
    app.user_middleware.append(Middleware(BaseHTTPMiddleware,dispatch=preview))
    return app,origin


def install_frozen_companion(app, origin, sidecar, receipt_path, expected_id):
    import importlib.util
    from scripts.prepare_communicator_205 import verify_sidecar

    # Only the frozen child has this layout. Bind the optional module to
    # the exact candidate receipt before importing any of its Python code.
    candidate = APP.parent.parent
    if not expected_id or receipt_path != candidate / "candidate-receipt.json" or APP.parent != candidate / "source":
        raise ValueError("the companion requires a frozen candidate and an exact receipt")
    directory = verify_sidecar(candidate, sidecar.resolve(strict=True), expected_id)
    name = "_snow_review_companion"
    spec = importlib.util.spec_from_file_location(name, directory / "__init__.py",
                                                  submodule_search_locations=[str(directory)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    module.install(app, origin)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8876)
    parser.add_argument("--data-archive",type=Path,default=PUBLIC_DATA)
    parser.add_argument("--data-root",type=Path)
    parser.add_argument("--media",type=Path,default=MEDIA)
    parser.add_argument("--stickers",type=Path,default=STICKERS)
    parser.add_argument("--spine",type=Path,default=APP/"runtime/spine-approved/2026.12.03.05/public")
    parser.add_argument("--receipt",type=Path,help="Frozen local review receipt for manual records")
    parser.add_argument("--frontend",type=Path,help="Frozen fingerprinted public frontend")
    parser.add_argument("--candidate",type=Path,help="Run the verified snapshot with its bundled Spine and frontend")
    parser.add_argument("--voice-sidecar", type=Path, help="Attach the hash-bound local companion to this review candidate")
    parser.add_argument("--receipt-id",help="Require this local review receipt when opening a frozen candidate")
    parser.add_argument("--motion-root",type=Path)
    parser.add_argument("--comparison-port",type=int,default=8899)
    args=parser.parse_args()
    if args.data_root is None:
        args.data_root=(APP/"runtime/communicator-2.0.0"/("session-"+args.candidate.name)/"data-2026.12.01.1"
                        if args.candidate else APP/"runtime/communicator-data/2026.12.01.1")
    if not (args.port == 8863 or 8870 <= args.port <= 65535) or (not args.data_root.is_dir() and not args.data_root.resolve().is_relative_to((APP/"runtime").resolve())):
        parser.error("choose a reserved local review port and a versioned directory under App/runtime")
    if args.candidate:
        sys.path.insert(0,str(APP))
        from scripts.prepare_group_main_candidate import digest, inventory
        from scripts.prepare_communicator_200 import verify_review_bundle
        base=args.candidate.resolve(strict=True)
        receipt_path=base/"candidate-receipt.json"
        rc05 = json.loads(receipt_path.read_bytes()).get("schema") == "communicator-local-review-rc.05"
        if rc05:
            from scripts.prepare_communicator_205 import verify_review_bundle
        elif args.voice_sidecar:
            parser.error("the local companion requires rc.05")
        _,receipt=verify_review_bundle(base,args.receipt_id)
        if not rc05 and (digest(inventory(base/"source"))!=receipt["source_sha256"]
                or digest(inventory(base/"frontend"))!=receipt["frontend_sha256"]):
            raise ValueError("local candidate differs from its receipt")
        data=prepare_data(args.data_archive,args.data_root)
        for label,path in (("data",data),("media",args.media),("stickers",args.stickers)):
            if hashlib.sha256((path/"manifest.json").read_bytes()).hexdigest()!=receipt["external_inputs"][label+"_manifest"]:
                raise ValueError("external release does not match the candidate: "+label)
        frozen=base/"source/App/scripts/serve_communicator_200.py"
        command=[sys.executable,"-I","-B",str(frozen),"--port",str(args.port),"--spine",str(base/"spine/public"),
                  "--data-archive",str(args.data_archive.resolve()),"--data-root",str(data.resolve()),
                  "--media",str(args.media.resolve()),"--stickers",str(args.stickers.resolve()),"--receipt",str(receipt_path),
                  "--frontend",str(base/"frontend"),"--motion-root",str(base/"motion-review"),
                  "--comparison-port",str(args.comparison_port)]
        if args.voice_sidecar:
            command.extend(["--voice-sidecar",str(args.voice_sidecar.resolve(strict=True)), "--receipt-id",receipt["receipt_id"]])
        raise SystemExit(subprocess.run(command,cwd=frozen.parents[2]).returncode)
    logging.disable(logging.CRITICAL)
    app,origin=build_app(args)
    if args.voice_sidecar:
        install_frozen_companion(app, origin, args.voice_sidecar, args.receipt, args.receipt_id)
    if args.motion_root:
        from scripts.serve_spine_motion_review import server_for
        comparison=server_for(args.spine.parent,args.motion_root,args.comparison_port)
        threading.Thread(target=comparison.serve_forever,daemon=True).start()
    import uvicorn
    print(f"小吉终端 2.0.0 · 演示 · {origin}/",flush=True)
    uvicorn.run(app,host="127.0.0.1",port=args.port,access_log=False,log_config=None,proxy_headers=False)


if __name__ == "__main__":
    main()
