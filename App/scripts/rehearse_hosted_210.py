"""Exercise 2.1.0 hosted letters and Heim with a throwaway Windows PostgreSQL cluster.

No URL, worker profile, account or credential is accepted. Run this test-only tool
in its own interpreter with -I -B. The real workers use their normal poll timers.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import multiprocessing
import os
import secrets
import subprocess
import sys
import tempfile
import time
import tomllib
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import create_engine, text

APP = Path(__file__).resolve().parents[1]
PORT = 57785
HOST = "127.0.0.1"
OWNER = "snow_group_test"
HEIM_MODULE = "backend.snow_app.heim_circle.worker"
ORIGIN = "https://synthetic.invalid"
LETTERS = "/public/v2/letters/background"
INBOX = "/public/v2/letters/inbox"
HEIM = "/public/v2/heim"
AUTO = HEIM + "/auto"
SYSTEM = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "TZ")


def require(ok, step):
    if not ok:
        raise RuntimeError(step)


def _isolate():
    # Drop inherited DSNs (including libpq settings), proxies, dotenv and all application secrets.
    system = {k: os.environ[k] for k in SYSTEM if k in os.environ}
    os.environ.clear()
    os.environ.update(system, PYTHON_DOTENV_DISABLED="1")
    sys.path.insert(0, str(APP))
    logging.disable(logging.CRITICAL)


def _command(*args, env=None):
    subprocess.run([sys.executable, "-B", *args], env=env, cwd=APP, check=True, timeout=90,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _check_cluster(root, tools, identity):
    marker = json.loads((root / "cluster-owner.json").read_text(encoding="utf-8"))
    data = root / "cluster"
    expected = dict(app=str(APP), data=str(data), tool_root=str(tools), port=PORT, host=HOST)
    require(root.parent == APP / "runtime" and root.name.startswith("hosted-210-")
            and marker == expected and data.resolve() == data == Path(identity[0]).resolve()
            and tuple(identity[1:]) == (HOST, PORT, OWNER, "postgres", "off"), "cluster ownership")


@contextmanager
def cluster(pg_bin):
    require(pg_bin.name == "bin" and not pg_bin.drive.startswith("\\\\")
            and (pg_bin / "pg_ctl.exe").is_file(), "PostgreSQL bin")
    tools = pg_bin.resolve(strict=True).parent
    runtime = APP / "runtime"
    runtime.mkdir(exist_ok=True)
    require(runtime.resolve() == runtime, "private scratch directory")
    with tempfile.TemporaryDirectory(prefix="hosted-210-", dir=runtime) as tmp:
        root = Path(tmp)
        helper = ("-I", APP / "scripts/group_local_postgres.py")
        args = ("--tool-root", tools, "--data-root", root, "--port", str(PORT))
        _command(*helper, "start", *args)
        try:
            yield root, tools
        finally:
            _command(*helper, "stop", *args)


def _setup(root, tools):
    from backend.snow_app import api_role
    from ops.letter_worker import launch
    from tests.test_data_release import _build_fixture
    from tests.test_postgres_integration import migrate

    url = f"postgresql+psycopg://{OWNER}@{HOST}:{PORT}/postgres"
    engine = create_engine(url, connect_args={"connect_timeout": 3})
    password = secrets.token_urlsafe(32)
    try:
        with engine.connect() as db:
            identity = db.execute(text("""SELECT current_setting('data_directory'),host(inet_server_addr()),
                inet_server_port(),current_user,current_database(),current_setting('fsync')""")).one()
            _check_cluster(root, tools, identity)
        migrate(engine)
        with engine.connect() as db:
            revision = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        api_role.allow_sign_in(url, password)
    finally:
        engine.dispose()

    data = _build_fixture(root, "fixture")
    for name, value in (("password", password), ("accounts", "test:" + secrets.token_urlsafe(32)),
                        ("state", secrets.token_urlsafe(32))):
        (root / name).write_text(value, "ascii")
    config = root / "synthetic.toml"
    config.write_text(f"""enabled = true
providers = ["openai"]
data_version = "fixture"
data_root = {json.dumps(str(data))}
state_key_id = "fixture"
state_hmac_key_file = {json.dumps(str(root / 'state'))}
account_keys_file = {json.dumps(str(root / 'accounts'))}
https_proxy = "http://localhost:1"
[database]
host = "{HOST}"
port = {PORT}
name = "postgres"
password_file = {json.dumps(str(root / 'password'))}
[apns]
enabled = false
team_id = ""
key_id = ""
topic = ""
private_key_file = ""
""", encoding="utf-8")
    letters = launch.environment(tomllib.loads(config.read_text(encoding="utf-8")))
    # Do not inherit the unrelated scene/letter switches in the Heim worker.
    common = {k: v for k, v in letters.items() if k not in {
        "PUBLIC_BACKGROUND_LETTERS_ENABLED", "PUBLIC_SCENE_ACTIONS_V2", "PUBLIC_PROACTIVE_MESSAGES_ENABLED"}}
    heim = dict(common, PUBLIC_HEIM_CIRCLE_V1="true", PUBLIC_HEIM_AUTO_V1="true",
                PUBLIC_HEIM_AUTO_WORKER_V1="true", PUBLIC_WEATHER_V1="true",
                PUBLIC_WORLD_CIRCLE_V1="true", PUBLIC_WORLD_DIRECT_V1="true")
    api = dict(heim | letters, PUBLIC_ORIGIN=ORIGIN,
               PUBLIC_CREDENTIAL_KEY=secrets.token_urlsafe(32), PUBLIC_IP_HMAC_KEY=secrets.token_urlsafe(32),
               PUBLIC_MEDIA_ROOT=str(root / "media"), PUBLIC_STICKER_ROOT=str(root / "stickers"))
    for mode in ("--validate", "--check"):
        _command("-I", launch.__file__, "--config", config, mode, env=letters)
    _command("-s", "-m", launch.MODULE, "--check", env=letters)
    _command("-s", "-m", HEIM_MODULE, "--check", env=heim)
    return revision, api, {"letters": letters, "heim": heim}


def _reply(kind, counts, request):
    # Inspect the constructed HTTP requests just before transport. Nothing is logged or forwarded.
    if (kind in ("api", "heim") and request.method == "GET"
            and str(request.url.copy_with(query=None)) == "https://api.open-meteo.com/v1/forecast"):
        require(not ({"authorization", "cookie", "x-forwarded-for", "referer"} & set(request.headers))
                and not request.content and dict(request.url.params) == {
                    "latitude": "31.2", "longitude": "121.5",
                    "current": "weather_code,temperature_2m", "timeformat": "unixtime",
                }, "weather privacy")
        counts["weather"] += 1
        return httpx.Response(200, json={
            "current": {"time": int(time.time()) - 300, "weather_code": 61, "temperature_2m": 18},
            "current_units": {"temperature_2m": "°C"},
        })
    require(kind in ("letters", "heim") and request.method == "POST"
            and str(request.url) == "https://api.openai.com/v1/chat/completions", "unexpected HTTP")
    body = json.loads(request.content)
    require(body["model"] == "synthetic" and not {"plugins", "tools", "web_search_options",
            "enable_search"}.intersection(body), "completion schema")
    answer = "我刚泡好了一杯热茶。"
    if kind == "heim":
        facts = json.loads(body["messages"][-1]["content"])["事实"]
        require(facts.get("天气") == "小雨，约18℃" and "上海" not in str(facts), "weather in post")
        answer = json.dumps({"text": "下雨了，窗台上都是小水珠。"}, ensure_ascii=False)
    counts["model"] += 1
    return httpx.Response(200, json={
        "choices": [{"message": {"content": answer}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 24, "completion_tokens": 7, "total_tokens": 31, "provider_calls": 42},
    })


def _offline(kind):
    counts = Counter()

    def guard(event, args):
        if event in ("socket.connect", "socket.getaddrinfo"):
            host = args[1][0] if event == "socket.connect" else args[0]
            if host not in (HOST, "::1"):
                counts["unexpected"] += 1
                raise PermissionError("network disabled")

    async def mock(transport, request):
        try:
            return _reply(kind, counts, request)
        except Exception:
            counts["unexpected"] += 1
            raise

    sys.addaudithook(guard)
    httpx.AsyncHTTPTransport.handle_async_request = mock
    return counts


def _worker(kind, env, stopping, pipe):
    _isolate()
    os.environ.update(env)
    counts = _offline(kind)
    if kind == "heim":
        from backend.snow_app.heim_circle.worker import serve
    else:
        from backend.snow_app.accounts.letter_worker import serve

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(serve(stop=stop))
        while not task.done() and not stopping.is_set():
            await asyncio.sleep(.05)
        stop.set()
        await task

    try:
        asyncio.run(run())
        pipe.send(dict(counts))
    except Exception:
        pipe.send({"worker_failed": 1})
    finally:
        pipe.close()


@contextmanager
def workers(profiles):
    ctx = multiprocessing.get_context("spawn")
    stopping = ctx.Event()
    children, totals = {}, {}
    try:
        for kind, env in profiles.items():
            parent, child = ctx.Pipe(duplex=False)
            process = ctx.Process(target=_worker, args=(kind, env, stopping, child), daemon=True)
            process.start()
            child.close()
            children[kind] = process, parent
        yield totals
    finally:
        stopping.set()
        for process, _ in children.values():
            process.join(timeout=15)
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        for kind, (process, pipe) in children.items():
            if process.exitcode == 0 and pipe.poll():
                totals[kind] = pipe.recv()
            pipe.close()
            process.close()


def _login(gate, client):
    from backend.snow_app.accounts.routes import DOCUMENTS

    account = gate.accounts
    email = "hosted@example.test"
    proof = account.start_code(email)
    user = account.register(email, "合成账号", "synthetic password 1", challenge_id=proof.challenge_id,
                            code=proof.code, platform="web", label="合成设备")
    account.accept(user.account_id, DOCUMENTS)
    line = account.save_line(user.account_id, provider="openai", secret={"api_key": "synthetic"},
                             retention="7d", lifetime_ms=604_800_000)
    account.choose_model(user.account_id, "synthetic")
    client.cookies.set(gate.cookie, user.token)
    client.headers.update({"Origin": ORIGIN, "X-Snow-Record-Session": user.session_id,
                           "X-Snow-Phone-Letters": "1", "X-Snow-Time-Zone": "UTC"})
    return dict(credential="acct1." + line["line_id"], provider="openai", model="synthetic")


def _weather_post(*args, **kwargs):
    from backend.snow_app.mvp_policy import MVP_CHARACTERS

    return [dict(kind="post", character_id=MVP_CHARACTERS[0].character_id,
                 due_ms=int(time.time() * 1000) + 500, topic="weather", player=False,
                 post_id=None, comment_id=None, chain=[],
                 short=False, forced=False)]


def _heartbeats(engine):
    with engine.connect() as db:
        values = db.exec_driver_sql("""SELECT purpose, verified_at, expires_at FROM public_verification
            WHERE purpose IN ('letter_worker_v1', 'heim_worker_v1')""").all()
    require({r.purpose for r in values} == {"letter_worker_v1", "heim_worker_v1"}
            and all((r.expires_at - r.verified_at).total_seconds() == 45 for r in values), "heartbeat TTL")
    return {r.purpose: r.verified_at for r in values}


def _receipts(engine, count):
    with engine.connect() as db:
        privileges = db.exec_driver_sql("""SELECT current_user, rolsuper, rolcreatedb, rolcreaterole,
            has_table_privilege('alembic_version', 'INSERT, UPDATE, DELETE'),
            has_table_privilege('acct_admin', 'INSERT, UPDATE, DELETE')
            FROM pg_roles WHERE rolname=current_user""").one()
        require(tuple(privileges) == ("project_snow_api", False, False, False, False, False), "API role")
        tables = ("acct_letter_inbox", "acct_heim_auto_call", "acct_heim_entry", "public_proactive_attempt")
        for table in tables:
            require(db.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one() == count, table)
        limits = dict(db.exec_driver_sql("""SELECT scope,SUM(count) FROM public_rate_limit
                        WHERE scope IN ('chat_hour','chat_day') GROUP BY scope""").all())
        require(limits == ({"chat_hour": count, "chat_day": count} if count else {}), "chat budgets")
        require(not db.exec_driver_sql("SELECT 1 FROM acct_apns_dispatch").first(), "no push")
        if count:
            receipt = db.execute(text("""SELECT response_json FROM public_request_cache
                WHERE request_id LIKE 'bg-letter:%'""")).scalar_one()
            require(json.loads(receipt) == {"status": "completed", "model_called": True,
                    "usage": {"provider_calls": 1}}, "letter metadata only")


async def _exercise(app, client, profiles, counts):
    from backend.snow_app.heim_circle import plan, weather

    gate = app.state.account_gate
    engine = gate.accounts.engine
    line = _login(gate, client)

    async def request(path, body=None, status=200):
        reply = await (client.get(path) if body is None else client.post(path, json=body))
        require(reply.status_code == status, path)
        return reply.json()

    async def states():
        return await request(LETTERS), await request(AUTO + "/status", {})

    config = await request("/public/v1/config")
    flags = ("auto_enabled", "worker_enabled", "weather_enabled")
    require(config["app_version"] == "2.1.0" and all(config["heim_circle"][key] for key in flags)
            and config["proactive_messages"]["letters"]["background"]["enabled"],
            "synthetic API profile")
    require(not any(item["worker_available"] for item in await states()), "check has no heartbeat")
    stamp = gate.accounts.now_ms()
    readings = await asyncio.gather(*(weather.current("上海", stamp) for _ in range(30)))
    require(readings == ["小雨，约18℃"] * 30 and counts == {"weather": 1}, "weather-only requests")
    _receipts(engine, 0)

    with workers(profiles) as totals:
        async with asyncio.timeout(40):
            while True:
                letters, heim = await states()
                if letters["worker_available"] and heim["worker_available"]:
                    break
                await asyncio.sleep(.5)
        first = _heartbeats(engine)
        require(not letters["enabled"] and not heim["enabled"], "heartbeat grants no permissions")
        permit = dict(**line, nonce=letters["nonce"], notice_version="background-letter-cost-1",
                      accepted_cost_notice=True)
        consent = dict(**line, nonce=heim["nonce"], notice_version="heim-auto-v1", accepted_cost_notice=True,
                       background=True, city="上海", offset=(12 - time.gmtime().tm_hour) * 60,
                       quiet_start=1380, quiet_end=480)
        await request(LETTERS, permit | {"accepted_cost_notice": False}, 403)
        await request(AUTO + "/enable", consent | {"accepted_cost_notice": False}, 422)
        _receipts(engine, 0)
        require((await request(LETTERS, permit))["enabled"], "letter consent")
        require(not (await request(AUTO + "/status", {}))["enabled"], "separate consent")
        # Limit the first day's draw to one due weather post. Keep real queue, locks and generation.
        with patch.object(plan, "daily", _weather_post):
            enabled = await request(AUTO + "/enable", consent)
        require(enabled["enabled"] and enabled["background"] and enabled["hosted"], "Heim consent")
        async with asyncio.timeout(40):
            while True:
                inbox = (await request(INBOX))["items"]
                usage = (await request(AUTO + "/usage", {}))["items"]
                if inbox and usage and usage[0]["status"] != "pending":
                    break
                await asyncio.sleep(.5)
        for items in (inbox, usage):
            require(len(items) == 1 and items[0]["status"] == "completed"
                    and items[0]["usage"]["provider_calls"] == 1
                    and items[0]["usage"]["total_tokens"] == 31, "provider accounting")
        _receipts(engine, 1)
        async with asyncio.timeout(20):
            while any(ts <= first[key] for key, ts in _heartbeats(engine).items()):
                await asyncio.sleep(.25)

    require(totals == {"letters": {"model": 1}, "heim": {"model": 1, "weather": 1}}, "worker counts")
    # Observe actual expiry, without revoking grants, editing timestamps or deleting presence rows.
    async with asyncio.timeout(50):
        while any(item["worker_available"] for item in await states()):
            await asyncio.sleep(1)
    require((await request(INBOX))["items"] == inbox, "offline inbox")
    require((await request(AUTO + "/usage", {}))["items"] == usage, "offline usage")
    receipt = await request(HEIM + "/receipt", {"request_id": usage[0]["request_id"]})
    require(receipt["post"] and receipt["idempotent_replay"], "offline post receipt")
    require(not (await request(LETTERS + "/revoke", {}))["enabled"], "offline letter revoke")
    require((await request(AUTO + "/status", {}))["enabled"], "independent revocation")
    off = await request(AUTO + "/disable", {})
    require(not off["enabled"], "offline Heim revoke")
    for path, body, error in (
        (LETTERS, permit, "background_worker_unavailable"),
        (AUTO + "/enable", consent | {"nonce": off["nonce"]}, "heim_auto_worker_unavailable"),
    ):
        reply = await request(path, body, 503)
        require(reply["detail"]["code"] == error, "missing worker blocks grants")
    _receipts(engine, 1)
    require(counts == {"weather": 1}, "no extra requests")
    return {"mock_http": {"api": dict(counts), **totals}, "weather_lookups": len(readings),
            "letters": len(inbox), "heim_posts": len(usage), "heartbeat_ttl": 45, "expired_and_revoked": True}


async def _api(env, profiles):
    os.environ.update(env)
    counts = _offline("api")
    from backend.snow_app.public_main import app

    async with (app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client):
        return await _exercise(app, client, profiles, counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", required=True, type=Path)
    args = parser.parse_args()
    _isolate()
    try:
        with cluster(args.postgres_bin) as (root, tools):
            revision, api, profiles = _setup(root, tools)
            result = asyncio.run(_api(api, profiles))
    except Exception as exc:
        # Never include request data, SQL, a DSN or subprocess command in error output.
        trace = exc.__traceback__
        frames = []
        while trace:
            if trace.tb_frame.f_code.co_filename == __file__:
                frames.append(str(trace.tb_lineno))
            trace = trace.tb_next
        print("Rehearsal failed", type(exc).__name__, "/".join(frames), file=sys.stderr)
        return 1
    print(json.dumps({"synthetic": True, "revision": revision, **result}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
