"""Run from App with python -B -m scripts.preview_circles. Synthetic, loopback only.

Clock controls and identities exist only on the temporary ASGI applications.
This module and its launcher are not part of the public bundle.
"""
from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import os
import secrets
import socket
import sys
import threading
import time
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from getpass import getpass
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

if __name__ == "__main__":
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    for _key in tuple(os.environ):
        if _key.startswith(("PUBLIC_", "PROJECT_SNOW_", "SMTP_", "NEO4J_", "QDRANT_", "TURNSTILE_")):
            del os.environ[_key]

import uvicorn
from fastapi import FastAPI, HTTPException
from starlette.responses import JSONResponse, Response

from backend.snow_app.accounts.routes import DOCUMENTS
from backend.snow_app.accounts.store import DAY_MS, AccountStore
from backend.snow_app.heim_circle import auto, generation, plan, topics, weather
from backend.snow_app.world_circle import ADMIN_PREFIX, admin, moderation, reviewer, rules
from backend.snow_app.world_circle import contracts as api
from backend.snow_app.world_circle.store import Square, transact
from tests.browser.site import Site
from tests.test_accounts_store import Clock, sign_up
from tests.test_world_store import synthetic_words

APP = Path(__file__).resolve().parents[1]
RESERVED = {8766, 8796, 8797, 8798, 8878, 8879, 8881, 8890, 8895, 8900, 8901, 8902}
ADMIN = ADMIN_PREFIX + "/console"
SCENES = {"day": (21, "平日"), "rain": (22, "下雨"), "birthday": (23, "角色生日"),
          "festival": (25, "星祈节"), "warned": (21, "收到警告"), "muted": (21, "禁言中")}
PREVIEW = "/__circle-preview"
DEMO = "synthetic-preview"


def _seed(accounts, calendar, terms):
    players = {}
    for scene in SCENES:
        login = sign_up(accounts, f"{scene}@example.test", "演示分析员", remember=True)
        accounts.accept(login.account_id, DOCUMENTS)
        accounts.save_line(login.account_id, provider="openai", secret={"api_key": secrets.token_urlsafe(24)},
                           retention="tab", lifetime_ms=25*DAY_MS)
        accounts.choose_model(login.account_id, DEMO)
        players[scene] = login

    def play(who, operation, payload):
        session = accounts.resolve(players[who].token)
        return transact(accounts, session, operation, payload, terms, direct=terms is None)

    def post(who, body, title=None):
        item = api.Post(request_id=str(uuid4()), text=body, title=title)
        return play(who, Square.publish, item)["post"]["post_id"]

    # Leave the default player without a public identity or rules acceptance.
    for who, nickname in (("warned", "书页之间"), ("muted", "小石子"),
                          ("rain", "初霁"), ("birthday", "纸船"), ("festival", "松枝")):
        version = rules.DIRECT_VERSION if terms is None else rules.VERSION
        play(who, Square.accept, api.Accept(version=version, accepted=True))
        play(who, Square.profile, api.Profile(nickname=nickname))
    visible = post("rain", "在旧书架的最上层找到一本空白手账。第一张贴纸贴在哪里好？", "手账的第一页")
    play("birthday", Square.publish, api.Comment(request_id=str(uuid4()), post_id=visible,
                                                text="我会贴在右下角，把中间留给今天的日期。"))
    play("festival", Square.like, api.Like(post_id=visible, liked=True))
    post("festival", "会客室的灯亮了\n有人想一起去看看吗？")
    for author, note, action in (
        ("warned", "合成示例，等待核实的重复招募。", "warn"),
        ("muted", "合成示例，管理员已处理。", "mute_30d"),
        ("rain", "合成示例，等待复核的活动公告。", "warn"),
        ("birthday", "合成示例，待处理的举报。", ""),
    ):
        item = post(author, note, "玩家举报示例" if terms is None else "演示审核流程")
        reporter = "festival" if author == "rain" else "rain"
        report = api.Report(post_id=item, reason="spam", text="合成举报说明")
        case = play(reporter, moderation.report, report)["case_id"]
        if action:
            admin.review(accounts, moderation.decide, api.Decision(case_id=case, action=action,
                                                                   reason="spam", text="预览用处理记录"))
        if author == "rain":
            play(author, moderation.appeal, api.Appeal(case_id=case, text="这是一次模拟申诉，请再核对。"))
        calendar.pass_time(seconds=1)
    return players


class Scenes:
    def __init__(self, site, terms):
        self.site = site
        self.gate = site.app.state.account_gate
        self.clock = self.gate.accounts._clock = Clock()
        self.year = max(2027, datetime.now(UTC).year + 1)
        self.clock.now = datetime(self.year, 12, 19, tzinfo=UTC)
        self.players = _seed(self.gate.accounts, self.clock, terms)
        self.times = {}
        self.active = ""
        self.select("day")
        self.calls = 0
        self.lock = asyncio.Lock()
        self.real_plan = plan.daily

    def select(self, scene):
        if self.active:
            self.times[self.active] = self.clock.now
        self.active = scene
        day, _ = SCENES[scene]
        start = datetime(self.year, 12, day, 0, 0, tzinfo=UTC) - timedelta(hours=8)
        self.clock.now = self.times.get(scene, start)

    @property
    def login(self):
        return self.players[self.active]

    def info(self, offset=480):
        local = self.clock.now + timedelta(minutes=offset)
        return {"scene": self.active, "now": local.strftime("%m 月 %d 日 %H:%M"), "calls": self.calls}

    async def advance(self, request):
        if (request.headers.get("origin") != self.site.origin
                or request.headers.get("content-type") != "application/json"):
            return Response(status_code=403)
        async with self.lock:
            try:
                body = await request.json()
            except (ValueError, UnicodeError):
                return Response(status_code=400)
            if not isinstance(body, dict) or not isinstance(body.get("action"), str):
                return Response(status_code=400)
            action = body["action"]
            if action in SCENES:
                self.select(action)
                return JSONResponse(self.info())
            if action not in ("next", "hour", "state"):
                return Response(status_code=400)
            if action == "state":
                return JSONResponse(self.info())
            session = await self.gate.runtime.run(self.gate.accounts.resolve, self.login.token)
            state = await self.site.app.state.heim_auto.state(session)
            if not state["enabled"]:
                return JSONResponse({"stop": "请先在海姆圈开启自动互动。可直接使用模拟天气。"})
            offset = state["offset"]
            now, due = state["server_ms"], state["next_ms"]
            until = min(now + 3600000, due) if action == "hour" else due
            if plan.local_time(until, offset).date() != plan.local_time(now, offset).date():
                return JSONResponse({**self.info(offset), "stop": "今天的排期已看完。"})
            self.clock.pass_time(milliseconds=max(0, until-now))
            return JSONResponse(self.info(offset))

    def daily(self, *args, **kwargs):
        # Pin one example topic in the demo. Other slots follow the real planner.
        tasks = self.real_plan(*args, **kwargs)
        target = {"rain": "weather", "birthday": "birthday", "festival": "festival"}.get(self.active)
        if target and tasks:
            index = next((i for i, row in enumerate(tasks) if row["topic"] == target), None)
            if index is not None:
                # Move the actual birthday actor with her topic without changing time slots.
                head, example = tasks[0], tasks[index]
                head["due_ms"], example["due_ms"] = example["due_ms"], head["due_ms"]
                tasks[0], tasks[index] = example, head
            elif target in ("festival", "weather"):
                tasks[0]["topic"] = target
        return tasks

    def simulated(self, account_id, day):
        return "小雨，风很轻" if self.active == "rain" else "多云，微风"

    async def fixed_weather(self, city, due_ms):
        return "小雨，18℃" if self.active == "rain" else "多云，16℃"

    async def model(self, *args, system_prompt="", **kwargs):
        index = self.calls
        self.calls += 1
        prompts = topics._POST_TOPICS
        if prompts["weather"] in system_prompt and self.active == "rain":
            text = "雨滴从伞尖滑下来，刚好落在鞋带上。"
        elif prompts["festival"] in system_prompt:
            text = "星祈节的纸星星，折到第五颗总算像样了。"
        elif prompts["birthday"] in system_prompt:
            text = "生日愿望要是能分期许就好了。"
        else:
            text = LINES[index % len(LINES)]
        return json.dumps({"text": text}, ensure_ascii=False), {"prompt_tokens": 128, "completion_tokens": 20,
                                                               "total_tokens": 148}


LINES = (
    "窗边那盆薄荷长出第三片叶子了。", "正好能夹进手账里。", "下午的茶换成了乌龙。", "这页的空白留给涂鸦吧。",
    "鞋柜边有一枚蓝色的纽扣。", "杯垫翻过来居然还有图案。", "我更喜欢浅蓝色。", "终于找到那本食谱啦。",
    "今天练习的曲子，最难的是停顿。", "橘子分成了刚好八瓣。",
    "剩下的丝带绑在笔袋上也好看。", "原来还有这种用法。",
    "差一点就把书签也折进去了。", "手电筒的电池还有一半。",
    "我画的兔子怎么有点像猫？", "再加一双长耳朵试试。",
    "给植物换了个位置。", "想起小时候看的图画书了。", "难怪走廊里闻得到香气。", "最后一颗糖是桃子味的。",
    "桌子边的小格子正合适。", "抬头才发现已经这么晚了。", "铅笔削得有点尖。", "下次换一张更大的纸吧。",
    "窗帘的影子刚好落在椅背上。", "拍成照片好像也不错。", "我投红色一票。", "刚才路过还以为是个小摆件。",
    "换个方向试试看？", "这个颜色搭配挺特别。", "拿来当钥匙扣也可以。", "今天最满意的就是这一笔了。",
)


def _shell(response, content):
    skipped = {"content-length", "etag", "content-encoding", "last-modified", "set-cookie"}
    headers = {k: v for k, v in response.headers.items() if k.lower() not in skipped}
    headers["cache-control"] = "no-store"
    return Response(content, headers=headers, media_type="text/html")


def _prepare_reviewer(scene, password):
    """A separate local mode. Never rewind a proof or change identities while reviewing."""
    accounts = scene.gate.accounts
    address = "day@example.test"
    accounts.set_password(scene.login.account_id, "", password)
    accounts.appoint(address)
    reviewer.owner_grant(accounts, address, action="grant")
    start, tick = scene.clock(), time.monotonic()

    def running():
        return start + timedelta(seconds=time.monotonic() - tick)

    scene.clock = accounts._clock = running


def _install_controls(scene, *, owner=False):
    reviewing = scene.site.app.state.public_settings.world_review_v1 or owner
    site = scene.site
    config = json.dumps({key: label for key, (_, label) in SCENES.items()}, ensure_ascii=False)
    script = (Path(__file__).with_name("circle_preview_controls.js").read_text("utf-8")
              .replace("/*SCENES*/{}", config))
    index = (APP / "public_frontend/index.html").read_text("utf-8").replace(
        "</head>", f'<script src="{PREVIEW}.js"></script></head>')

    @site.app.middleware("http")
    async def preview(request, call_next):
        if request.headers.get("host") != site.origin.removeprefix("http://"):
            return Response(status_code=403)
        if reviewing and request.url.path in {PREVIEW, PREVIEW + ".js"}:
            return Response(status_code=404)
        if request.url.path == PREVIEW and request.method == "POST":
            return await scene.advance(request)
        if request.url.path == PREVIEW + ".js":
            return Response(script, media_type="application/javascript",
                            headers={"Cache-Control": "no-store"})
        # Never consume or overwrite an existing localhost session, even from a different port.
        headers = [item for item in request.scope["headers"] if item[0].lower() != b"cookie"]
        headers.append((b"cookie", f"{scene.gate.cookie}={scene.login.token}".encode("ascii")))
        request.scope["headers"] = headers
        review_action = reviewing and request.method == "POST" and request.url.path in {
            "/public/v2/account/review-unlock", "/public/v2/account/review-lock",
        }
        if owner and request.method == "POST" and request.url.path == "/public/v2/account/code":
            review_action = True  # only the synthetic owner has a local delivery route
        if request.url.path.startswith(("/public/v1/byok/", "/public/v1/subscription/")) or (
            request.method != "GET" and request.url.path.startswith("/public/v2/account/")
            and not review_action
        ):
            return JSONResponse({"detail": {"code": "preview_read_only"}}, status_code=403)
        response = await call_next(request)
        if "set-cookie" in response.headers:
            del response.headers["set-cookie"]
        if (not reviewing and request.url.path in ("/", "/index.html") and request.method == "GET"
                and response.status_code == 200):
            return _shell(response, index)
        return response


@contextmanager
def _private(scene):
    site = scene.site
    reviewing = site.app.state.public_settings.world_review_v1
    key = None if reviewing else secrets.token_urlsafe(32)
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    host = "127.0.0.1:" + str(listener.getsockname()[1])
    if listener.getsockname()[1] in RESERVED:
        listener.close()
        raise RuntimeError("本机分配的端口已保留，请重启预览。")

    def authorize(request):
        if not key or not hmac.compare_digest(request.headers.get("authorization", ""), "Bearer " + key):
            raise HTTPException(403)

    # Both synthetic services share the same clock. Only the ordinary scenario
    # preview pre-fills a demo bearer. Reviewer mode uses the real one-time handoff.
    from types import SimpleNamespace
    def store(engine, keys):
        return AccountStore(engine, keys, clock=scene.clock)

    with patch.object(admin, "AccountStore", store):
        demo_db = SimpleNamespace(engine=site.test_database)
        admin.install(app, site.app.state.public_settings, demo_db, authorize)

    @app.middleware("http")
    async def local(request, call_next):
        if request.headers.get("host") != host:
            return Response(status_code=403)
        response = await call_next(request)
        if key and request.url.path == ADMIN and request.method == "GET" and response.status_code == 200:
            content = Path(admin.__file__).with_name("console.html").read_text("utf-8")
            return _shell(response, content.replace('id="token"', f'id="token" value="{key}"'))
        return response

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", log_level="critical", proxy_headers=False,
                                            access_log=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    try:
        thread.start()
        deadline = time.monotonic() + 15
        while thread.is_alive() and not server.started and time.monotonic() < deadline:
            time.sleep(.02)
        if not server.started:
            raise RuntimeError("本机审核服务未启动。")
        yield f"http://{host}{ADMIN}"
    finally:
        server.should_exit = True
        thread.join(8)
        listener.close()


@contextmanager
def preview(*, reviewer_password=None, direct=False, owner=False):
    if reviewer_password is not None and (direct or owner):
        raise ValueError("Private handoff and online management require separate previews")
    direct = direct or owner
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory(prefix="xiaoji-circles-")))
        stack.enter_context(patch.dict(os.environ, {"PYTHON_DOTENV_DISABLED": "1", "DATA_ROOT": str(root),
                                                     "APP_RUNTIME": str(root)}))
        terms = None if direct else synthetic_words(root)
        site = Site(root, app_version="2.1.0", heim_circle_v1=True, heim_auto_v1=True, weather_v1=True,
                    heim_auto_worker_v1=False, world_circle_v1=True, world_filter_path=terms,
                    world_review_v1=reviewer_password is not None, world_direct_v1=direct,
                    proactive_messages_enabled=False, background_letters_enabled=False)
        if site.listener.getsockname()[1] in RESERVED:
            site.listener.close()
            raise RuntimeError("本机分配的端口已保留，请重启预览。")
        stack.callback(site.app.state.public_store.engine.dispose)
        stack.callback(site.test_database.dispose)
        stack.callback(site.listener.close)
        site.app.state.public_store.create_schema()
        scene = Scenes(site, terms)
        if reviewer_password is not None:
            _prepare_reviewer(scene, reviewer_password)
            del reviewer_password
        if owner:
            # The test address receives only a loopback code, never SMTP.
            _prepare_reviewer(scene, secrets.token_urlsafe(32))
            site.app.state.local_code_delivery = lambda email: "test" if email == "day@example.test" else None
        _install_controls(scene, owner=owner)
        repository = site.app.state.chat_service.repository
        stack.enter_context(patch.object(repository, "graph_edges", return_value=[]))
        stack.enter_context(patch.object(auto, "simple_completion", scene.model))
        stack.enter_context(patch.object(generation, "simple_completion", scene.model))
        stack.enter_context(patch.object(weather, "current", scene.fixed_weather))
        stack.enter_context(patch.object(weather, "simulated", scene.simulated))
        stack.enter_context(patch.object(plan, "daily", scene.daily))
        stack.enter_context(site.running())
        private = None if direct else stack.enter_context(_private(scene))
        yield scene, private


def main():
    parser = argparse.ArgumentParser(description="小吉终端「新鲜事」合成预览，仅限本机。")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reviewer", action="store_true", help="演示现任审核员的账号验证与私有审核台")
    mode.add_argument("--direct", action="store_true", help="2.1.0 双圈直发，合成玩家与模拟时间")
    mode.add_argument("--owner", action="store_true", help="2.1.0 站长管理，临时合成账号和页内验证码")
    args = parser.parse_args()
    password = None
    if args.reviewer:
        if not sys.stdin.isatty():
            parser.error("审核演示需要交互终端，请勿用管道或命令行传密码。")
        password = getpass("为本次合成审核员设置 8 至 128 字的临时密码，请勿使用真实密码　")
        if not 8 <= len(password) <= 128:
            parser.error("临时密码长度应为 8 至 128 字。")
    with preview(reviewer_password=password, direct=args.direct, owner=args.owner) as (scene, private):
        del password
        print("小吉终端 2.1.0 ·「新鲜事」合成预览。仅供本机检查，不要填写真实资料。")
        print("玩家页面", scene.site.origin + "/#home")
        if private:
            print("私有审核", private)
        if args.owner:
            print("在「我的」或「账号与记录」打开世界圈管理，选邮箱验证码。仅使用页面显示的本地验证码。")
        elif args.reviewer:
            print("在「我的」或「账号与记录」打开审核中心，用邮箱密码重新验证。仅本次演示有效。")
        else:
            print("选择场景后，在海姆圈确认演示线路，再用「下一项」或「看完今天」。")
        print("按 Ctrl+C 退出。", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
