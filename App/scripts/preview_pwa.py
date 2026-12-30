"""Run from App with python -B -m scripts.preview_pwa. Loopback fixtures only.

No frontend source is written, no existing account is used, and these hooks are
never imported by the shipping service. Production has no QA or mutation route.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import sys
import threading
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response

from backend.snow_app import pwa


def _isolate():
    # Only the disposable preview process. Do not retain request diagnostics
    # or the synthetic session's activity in the redirected terminal output.
    logging.disable(logging.CRITICAL)
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    for key in tuple(os.environ):
        if key.startswith(("PUBLIC_", "PROJECT_SNOW_", "SNOW_", "SMTP_", "NEO4J_", "QDRANT_",
                           "TURNSTILE_", "OPENAI_", "DASHSCOPE_", "QWEN_", "DEEPSEEK_", "ANTHROPIC_",
                           "AZURE_OPENAI_", "PG", "TEST_POSTGRES")) or key.upper() in {
                               "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "DATABASE_URL", "REDIS_URL"}:
            del os.environ[key]

    def local_only(event, args):
        if event not in {"socket.connect", "socket.getaddrinfo"}:
            return
        address = args[1][0] if event == "socket.connect" else args[0]
        if address != "localhost" and not ipaddress.ip_address(address).is_loopback:
            raise RuntimeError("Non-loopback access disabled for the preview")

    sys.addaudithook(local_only)


APP = Path(__file__).resolve().parents[1]
FIXTURES = APP / "tests" / "fixtures"
FRONTEND = APP / "public_frontend"
BRAND = APP / "frontend" / "shared" / "brand"
SHELL = {"/", "/index.html"}


def _test_document():
    """The page as it ships. Only the acceptance driver is added."""
    html = (FRONTEND / "index.html").read_text("utf-8")
    if html.count("</head>") != 1:
        raise RuntimeError("The preview needs one document head")
    return html.replace("</head>", '<script defer src="/__pwa__/probe.js"></script></head>')


class Trial:
    """The tests may swap a complete server snapshot in-process, never via HTTP."""

    def __init__(self, folder):
        # Import the synthetic site only after the CLI's environment isolation.
        from tests.browser.site import POLICY, Site

        self.csp = (re.sub(r"\s+https://[^\s;]+", "", POLICY).replace("frame-src;", "frame-src 'none';")
                    + "; worker-src 'self'; manifest-src 'self'")
        self.site = Site(folder, app_version="2.1.0")
        self.origin = self.site.origin
        self.maintenance = False
        self.script = (FIXTURES / "pwa" / "probe.js").read_bytes()
        self.document = _test_document()
        self.new_visitor()
        self.change_build(0)
        self.site.app.state.web_bundle = lambda: self.bundle
        self.site.app.add_middleware(_Preview, trial=self)

    def new_visitor(self):
        """One anonymous visitor may connect a line ten times an hour, so each test brings its own."""
        from backend.snow_app.public_main import _anonymous_cookie_name, new_anonymous_id

        self.cookie = f"{_anonymous_cookie_name(self.site.app.state.public_settings)}={new_anonymous_id()}"

    def change_build(self, number: int, *, worker=True):
        """Another release of the shipping templates, or one that has no worker at all."""
        source = pwa.WorkerSource.load(FRONTEND)
        assert source is not None
        source = replace(source, script=source.script + f"\n// QA build {number}\n") if worker else None
        self.bundle = pwa.WebBundle.build(FRONTEND, BRAND, None, source)


class _Preview:
    def __init__(self, app, trial):
        self.app = app
        self.trial = trial

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        trial = self.trial
        headers = Headers(scope=scope)
        path, method = scope["path"], scope["method"]
        writing = method not in {"GET", "HEAD"}
        if (headers.get("host") != trial.origin.removeprefix("http://")
                or (writing and headers.get("origin") != trial.origin)
                or headers.get("sec-fetch-site") == "cross-site"
                or path.startswith(("/public/v1/byok/", "/public/v1/subscription/"))
                or (writing and path.startswith(("/public/v2/account/", "/public/v1/feedback")))):
            denied = Response(status_code=403, headers={"Cache-Control": "no-store"})
            return await denied(scope, receive, send)

        async def protected(message):
            if message["type"] == "http.response.start":
                result = MutableHeaders(scope=message)
                if "set-cookie" in result:
                    del result["set-cookie"]
                result["Content-Security-Policy"] = pwa.WORKER_CSP if path == pwa.WORKER else trial.csp
                result["Permissions-Policy"] = pwa.PERMISSIONS
                result["Referrer-Policy"] = "no-referrer"
                result["X-Snow-Preview"] = "synthetic-pwa"
                if path in SHELL or path.startswith("/__pwa__/"):
                    result["Cache-Control"] = "no-store"
            await send(message)

        if path in SHELL and method == "GET":
            response = (Response("QA maintenance", status_code=503) if trial.maintenance
                        else Response(trial.document, media_type="text/html"))
            return await response(scope, receive, protected)
        if path == "/__pwa__/probe.js" and method == "GET":
            return await Response(trial.script, media_type="text/javascript")(scope, receive, protected)

        # Cookies are shared across loopback ports. Never consume or set one.
        scope = dict(scope)
        outgoing = MutableHeaders(scope=scope)
        outgoing["cookie"] = trial.cookie
        if path == "/__pwa__/demo" and method == "POST":
            from tests.browser.site import KEY

            if headers.get("content-length", "0") != "0" or "transfer-encoding" in headers:
                return await Response(status_code=400)(scope, receive, protected)
            # Only the built-in synthetic value can enter the fake provider.
            payload = json.dumps(dict(provider="deepseek", api_key=KEY, retention="tab",
                                      accepted_transit_notice=True, accepted_cost_notice=True,
                                      accepted_local_history_notice=True, turnstile_token="")).encode()
            scope["path"] = "/public/v1/byok/session"
            scope["raw_path"] = scope["path"].encode()
            scope["query_string"] = b""
            outgoing["content-length"] = str(len(payload))
            outgoing["content-type"] = "application/json"
            # Consume the browser's empty final message before substituting
            # JSON. A disconnect watcher must never see a second http.request.
            first = await receive()
            if first.get("body") or first.get("more_body") or first["type"] != "http.request":
                return await Response(status_code=400)(scope, receive, protected)
            original, pending = receive, True

            async def demo_request():
                nonlocal pending
                if pending:
                    pending = False
                    return {"type": "http.request", "body": payload, "more_body": False}
                return await original()

            receive = demo_request
        return await self.app(scope, receive, protected)


@contextmanager
def preview():
    with TemporaryDirectory(prefix="snow-pwa-") as tmp:
        trial = Trial(Path(tmp))
        with trial.site.running():
            yield trial


if __name__ == "__main__":
    _isolate()
    with preview() as running:
        print(running.origin + "/", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
