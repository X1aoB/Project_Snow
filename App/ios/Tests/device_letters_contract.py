"""Run the Swift device-letter client against two in-process synthetic ASGI applications."""

from __future__ import annotations

import asyncio
import base64
import importlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import threading
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
APP = HERE.parents[1]
LEGACY = "fc74895023d46093d51fa695264dbb482815ef33"


def swift_sources():
    """Use exact native request, session and error handling. Substitute the clock, WebKit and wire."""
    source = (HERE.parent / "App/PrivateHTTP.swift").read_text(encoding="utf8")

    def region(start: str, end: str) -> str:
        return source[source.index(start):source.index(end)]

    methods = region("    enum Failure:", "    static let shared")
    methods += region("    @MainActor private func request(", "    @MainActor private func pushRequest(")
    methods += region("    @MainActor func deviceLetter(", "    /// User-initiated")
    clock = "Int64(Date().timeIntervalSince1970 * 1000)"
    assert methods.count(clock) == 1
    methods = methods.replace(clock, "client.now")
    harness = """
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
final class PrivateHTTP {
    let client: Transport
    init(client: Transport) { self.client = client }
    @MainActor private func cookie() async -> (name: String, value: String)? {
        (SnowPolicy.sessionCookie, client.token)
    }
""" + methods + "}\n"
    return {
        "PrivateHTTPHarness.swift": harness,
        "DeviceLetterInterop.swift": (HERE / "DeviceLetterInterop.swift").read_text(encoding="utf8"),
    }


@contextmanager
def legacy():
    """Import 2.0.0 code and its static character registry in a separate namespace."""
    name = "legacy_snow_" + uuid4().hex
    prefix = "App/backend/snow_app/"
    knowledge = "App/config/public_knowledge/"
    source = subprocess.check_output(["git", "archive", LEGACY, prefix, knowledge], cwd=APP.parent)
    with tempfile.TemporaryDirectory() as folder:
        module_root = Path(folder) / "backend"
        package = module_root / name
        with tarfile.open(fileobj=io.BytesIO(source)) as archive:
            for entry in archive:
                if not entry.isfile():
                    continue
                if entry.name.startswith(knowledge) and entry.name.endswith(".json"):
                    path = Path(folder) / entry.name.removeprefix("App/")
                elif entry.name.startswith(prefix) and entry.name.endswith((".py", "/mvp_character_registry.json")):
                    path = package / entry.name.removeprefix(prefix)
                else:
                    continue
                assert path.resolve().is_relative_to(Path(folder).resolve())
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(archive.extractfile(entry).read())
        sys.path.insert(0, str(module_root))
        try:
            yield importlib.import_module(name + ".public_main")
        finally:
            sys.path.remove(str(module_root))
            for key in tuple(sys.modules):
                if key.startswith(name + ".") or key == name:
                    del sys.modules[key]


@asynccontextmanager
async def servers():
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    sys.path.insert(0, str(APP))
    import httpx
    from sqlalchemy import text

    from backend.snow_app.public_security import issue_byok_credential
    from tests.test_device_letters import DeviceFixture
    from tests.test_public_api import _settings

    # Only ASGI transports are allowed. The fixture's completion function is an AsyncMock.
    async with AsyncExitStack() as stack:
        stack.callback(sys.path.remove, str(APP))
        stack.enter_context(patch("socket.socket.connect", side_effect=AssertionError("unexpected network")))
        stack.enter_context(patch("tests.test_dialogue_v2_service._settings",
                                  return_value=replace(_settings(), allow_insecure_dev=False)))
        scene = DeviceFixture(methodName="runTest")
        stack.callback(scene.doCleanups)
        await scene.asyncSetUp()
        stack.push_async_callback(scene.asyncTearDown)
        old = stack.enter_context(legacy())
        original = scene.app.state
        previous = old.create_app(
            scene.settings, old.Settings(Path("unused"), Path("unused"), False, "", []),
            old.PublicStore("", engine=scene.store.engine), original.chat_service, original.dialogue_v2_service
        )
        previous.state.account_gate.accounts._clock = scene.clock
        for resource in (previous.state.account_gate.runtime, previous.state.async_store, previous.state.provider_http):
            stack.push_async_callback(resource.close)
        origin = scene.settings.public_origin

        async def client(app):
            return await stack.enter_async_context(
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=origin, trust_env=False)
            )

        new, old = await client(scene.app), await client(previous)
        assert scene.gate.cookie == previous.state.account_gate.cookie == "__Host-snow_session"
        expiry = scene.accounts.now_ms() + 105 * 60_000
        with scene.store.begin() as db:
            db.execute(text("UPDATE acct_session SET expires_ms=:ms WHERE session_id=:s"),
                       {"ms": expiry, "s": scene.owner.session_id})
        cookie = scene.gate.cookie + "=" + scene.owner.token
        accounts = []
        for transport in (old, new):
            response = await transport.get("/public/v2/account", headers={"Cookie": cookie})
            assert response.status_code == 200 and response.json()["signed_in"]
            accounts.append(response.json()["history_scope"])
            config = await transport.get("/public/v1/config", headers={"Cookie": cookie})
            assert config.status_code == 200
            feature = config.json()["proactive_messages"]["letters"].get("device")
            assert feature == ({"enabled": True, "notice_version": "device-letter-cost-1",
                                "inbox_days": 30} if transport is new else None)
        assert accounts[0] == accounts[1]
        token, deadline = issue_byok_credential(
            scene.settings, anonymous_id=scene.accounts.resolve(scene.owner.token).subject_id,
            provider="openai", api_key="synthetic-device-only", retention="2h",
        )
        local = scene.clock.now.astimezone(ZoneInfo("Asia/Shanghai"))
        quiet = {"enabled": True, "timeZone": "Asia/Shanghai",
                 "start": (local + timedelta(hours=3)).strftime("%H:%M"),
                 "end": (local + timedelta(hours=7)).strftime("%H:%M")}
        fixture = dict(owner=accounts[0], session=scene.owner.session_id, token=scene.owner.token,
                       installation=scene.installation["installation_id"], now=scene.accounts.now_ms(),
                       line=dict(provider="openai", model="local-test", credential=token, retention="2h",
                                 expiresAt=int(deadline.timestamp() * 1000)), quiet=quiet)
        yield scene, new, old, fixture, expiry


def receive(reader):
    while raw := reader.readline(32768):
        if raw.startswith(b"INTEROP "):
            payload = raw[8:].strip()
            if re.fullmatch(rb"failed(?: line [0-9]{1,5}| decoding)?", payload):
                raise AssertionError("Swift " + payload.decode())
            return payload
    raise AssertionError("Swift probe stopped")


def respond(writer, document):
    writer.write(base64.b64encode(json.dumps(document).encode()) + b"\n")
    writer.flush()


async def exercise(reader, writer):
    assert receive(reader) == b"ready"
    async with servers() as (scene, new, old, fixture, expiry):
        respond(writer, fixture)
        steps = (
            "account stale-session challenge lost-consent revoke challenge consent legacy-revoked revoke "
            "challenge consent feature-off revoke challenge consent lost-clock retry-clock "
            "stale-clock lost-send old-receipt receipt timeout revoke receipt challenge consent "
            "old-send receipt receipt expired"
        ).split()
        routes = {
            "stale-session": "challenge", "lost-consent": "consent", "lost-clock": "clock",
            "retry-clock": "clock", "stale-clock": "clock", "lost-send": "send", "old-receipt": "receipt",
            "timeout": "send", "old-send": "send", "expired": "clock",
            "legacy-revoked": "clock", "feature-off": "clock",
        }
        sent, statuses = [], []
        clock, calls = None, 0
        for step in steps:
            raw = receive(reader)
            assert raw not in (b"failed", b"passed"), "Swift stopped before " + step
            packet = json.loads(base64.b64decode(raw, validate=True))
            assert packet["step"] == step, "unexpected transition at " + step
            action = routes.get(step, step)
            origin = scene.settings.public_origin
            assert packet["url"] == origin + (
                "/public/v2/account" if step == "account" else "/public/v2/letters/device/" + action
            )
            headers = {key.lower(): value for key, value in packet["headers"].items()}
            assert headers["cookie"] == scene.gate.cookie + "=" + fixture["token"]
            assert headers["accept"] == "application/json"
            body = base64.b64decode(packet.get("body", ""), validate=True)
            if step == "account":
                assert packet["method"] == "GET" and not body
            else:
                assert packet["method"] == "POST" and headers["origin"] == origin
                assert headers["content-type"] == "application/json"
                assert headers["x-snow-phone-letters"] == "1"
                assert (headers["x-snow-record-session"] == fixture["session"]) == (step != "stale-session")
                data = json.loads(body)
                assert data["installation_id"] == fixture["installation"]
                if action in ("receipt", "revoke"):
                    assert not {"x-snow-time-zone", "x-snow-quiet"}.intersection(headers)
                    assert set(data) == ({"installation_id", "request_id"} if action == "receipt"
                                         else {"installation_id"})
                else:
                    quiet = fixture["quiet"]
                    changed = step in ("lost-clock", "retry-clock", "lost-send", "timeout", "legacy-revoked",
                                       "feature-off")
                    assert headers["x-snow-time-zone"] == (quiet["timeZone"] if changed else "UTC")
                    assert headers["x-snow-quiet"] == (quiet["start"] + "-" + quiet["end"] if changed else "off")
                    assert all(data[k] == fixture["line"][k] for k in ("provider", "credential", "model"))
                if action == "send":
                    assert data["request_id"] not in sent
                    sent.append(data["request_id"])
                if action == "receipt":
                    assert data["request_id"] == sent[-1]
            elapsed = packet["now"] - scene.accounts.now_ms()
            assert elapsed >= 0
            scene.clock.pass_time(milliseconds=elapsed)
            if step == "timeout":
                scene.model.side_effect = TimeoutError("synthetic outcome unknown")
            if step == "legacy-revoked":
                old.cookies.clear()
                revoke = await old.post("/public/v2/letters/hosted/revoke", headers={
                    key: headers[key] for key in ("cookie", "origin", "x-snow-record-session", "x-snow-phone-letters")
                }, json={})
                assert revoke.status_code == 200 and revoke.json() == {"enabled": False}
            client = old if step.startswith("old-") else new
            client.cookies.clear()
            if step == "feature-off":
                object.__setattr__(scene.settings, "background_letters_enabled", False)
            try:
                response = await client.request(packet["method"], packet["url"], content=body, headers=headers)
            finally:
                if step == "feature-off":
                    object.__setattr__(scene.settings, "background_letters_enabled", True)
            code = response.status_code
            print(step, code, "mock calls", scene.model.await_count, flush=True)
            expected = {"stale-session": 409, "stale-clock": 403, "expired": 401,
                        "old-receipt": 404, "old-send": 404, "legacy-revoked": 403, "feature-off": 403}
            assert code == expected.get(step, 200), "unexpected HTTP status at " + step
            if step in ("lost-send", "timeout"):
                calls += 1
            assert scene.model.await_count == calls
            if code == 200 and action != "account":
                assert response.headers["cache-control"] == "no-store"
                result = response.json()
                if action in ("challenge", "consent", "clock"):
                    assert result["expires_ms"] == expiry
                if step == "lost-clock":
                    clock = result
                if step == "retry-clock":
                    assert result == clock
                if action in ("send", "receipt"):
                    statuses.append(result["status"])
            respond(writer, {"code": code, "body": base64.b64encode(response.content).decode(),
                             "drop": step in ("lost-consent", "lost-clock", "lost-send")})
        assert receive(reader) == b"passed"
        assert statuses == ["completed", "completed", "unknown", "unknown", "missing", "missing"]
        assert len(sent) == 3 and len(scene.query("SELECT 1 FROM public_proactive_attempt")) == 2
        assert len(scene.query("SELECT 1 FROM acct_letter_inbox")) == 1
        assert all(call.kwargs["max_provider_http_calls"] == 1 for call in scene.model.await_args_list)
        print(len(steps), "Swift requests verified, 3 unique sends, 2 mock calls, 1 inbox row")


def main():
    if not __debug__:
        raise RuntimeError("Contract checks require Python assertions")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        sources = sorted((HERE.parent / "Core").glob("*.swift"))
        for name, data in swift_sources().items():
            path = root / name
            path.write_text(data, encoding="utf8")
            sources.append(path)
        binary = root / "Probe"
        environment = os.environ.copy()
        if sys.platform == "darwin":
            environment["MACOSX_DEPLOYMENT_TARGET"] = "13.0"
        subprocess.run(["swiftc", "-swift-version", "5", "-parse-as-library",
                        *map(str, sources), "-o", str(binary)], check=True, env=environment)
        with subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            timer = threading.Timer(120, proc.kill)
            timer.start()
            try:
                asyncio.run(exercise(proc.stdout, proc.stdin))
                assert proc.wait(timeout=10) == 0
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()


if __name__ == "__main__":
    main()
