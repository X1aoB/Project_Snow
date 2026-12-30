"""The native browser has no access to the Windows secret or the account session of another client."""
from __future__ import annotations

import json
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
from threading import Thread

from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import Route

from backend.snow_app.owner_entry import ENTER, LIFETIME, ORIGIN, PREPARE, SCOPE, OwnerEntry
from ops import owner_access
from scripts import open_owner_browser as launch
from tests.test_owner_deployment import FIXTURE, HOST, SAMPLE, gateway

LOCAL = "http://127.0.0.1:43210"
VISIT = {"Origin": LOCAL, "Content-Type": "application/x-www-form-urlencoded",
         "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
OWNER = {"Origin": ORIGIN, "Content-Type": "application/json", "Cookie": launch.COOKIE + "=" + SAMPLE}


def test_single_use_and_local_binding(tmp_path, monkeypatch):
    clock = [10.]
    bridge = OwnerEntry(lambda: clock[0])
    routes = [Route(url, bridge.handle, methods=["POST"]) for url in (ENTER, PREPARE)]
    test = TestClient(Starlette(routes=routes))
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())

    def backend(handler):
        headers = dict(handler.headers.items())
        data = handler.rfile.read(int(headers.get("Content-Length", 0)))
        assert SAMPLE not in str(headers) and not headers.get("Cookie")
        if handler.path == ENTER:
            assert "Authorization" not in headers
        result = test.post(handler.path, headers=headers, content=data)
        handler.send_response(result.status_code)
        for name, value in result.headers.items():
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(result.content)

    # Reuse one asyncio portal across the gateway's short-lived HTTP
    # handlers. Stop the gateway before closing the client and event loop.
    with test, gateway(tmp_path, handoff=backend) as (port, calls):
        def send(path, body, headers):
            with closing(HTTPConnection("127.0.0.1", port, timeout=4)) as client:
                client.request("POST", path, body, {"Host": HOST, **headers})
                response = client.getresponse()
                content = response.read()
                assert SAMPLE.encode() not in content
                if response.status != 200 or path == PREPARE:
                    assert not response.headers.get("Set-Cookie")
                return response.status, response.headers, content

        def issue():
            status, headers, page = send(PREPARE, '{"port":43210}', OWNER)
            assert status == 200 and "no-store" in headers["Cache-Control"]
            return "ticket=" + json.loads(page)["ticket"]

        assert send(PREPARE, '{"port":43210}', {**OWNER, "Cookie": "", SCOPE: "prepare"})[0] == 503
        assert not calls
        for invalid in ('{"port":80}', '{"port":65536}', '{"port":43210,"admin":true}'):
            assert send(PREPARE, invalid, OWNER)[0] == 404
        token = issue()
        for bad in ({"Origin": "https://example.invalid"}, {"Sec-Fetch-Mode": "cors"},
                    {"Sec-Fetch-Dest": "iframe"}, {"Content-Type": "application/json"}):
            assert send(ENTER, token, {**VISIT, **bad, SCOPE: "enter"})[0] == 503
        assert send(ENTER, token, {**VISIT, "Origin": LOCAL + "0"})[0] == 503
        assert send(ENTER, token, {**VISIT, "Origin": LOCAL[:-1] + "1"})[0] == 403
        assert send(ENTER, token + "&anything", VISIT)[0] == 403
        assert send(ENTER, token + "x" * 150, VISIT)[0] == 403
        other = {**VISIT, "Cookie": "acct=other", "Authorization": "unused"}
        status, headers, content = send(ENTER, token, other)
        assert status == 200 and headers.get_all("Set-Cookie") == [
            f"{launch.COOKIE}={SAMPLE}; Path=/; Secure; HttpOnly; SameSite=Strict"]
        assert "no-store" in headers["Cache-Control"] and "X-Snow-Owner-Granted" not in headers
        assert b"/#home" in content and send(ENTER, token, VISIT)[0] == 403
        expiring = issue()
        clock[0] += LIFETIME
        assert send(ENTER, expiring, VISIT)[0] == 403
        assert not bridge.pending
        log = (tmp_path / "caddy.log").read_text(encoding="utf-8")
        assert token not in log and expiring not in log and SAMPLE not in log


def test_handoff_serves_one_navigation_only():
    with launch.Handoff(("127.0.0.1", 0), launch.LocalNavigation) as server:
        server.ticket = SAMPLE
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def visit(path, **override):
                with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=2)) as client:
                    headers = {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate",
                               "Sec-Fetch-Dest": "document", **override}
                    client.request("GET", path, headers=headers)
                    reply = client.getresponse()
                    return reply.status, reply.headers, reply.read()
            path = server.navigation
            assert visit("/")[0] == 404 and visit(path, Host="example.invalid")[0] == 404
            assert visit(path, **{"Sec-Fetch-Site": "cross-site"})[0] == 404
            status, headers, content = visit(path)
            assert status == 200 and "no-store" in headers["Cache-Control"]
            assert b'form autocomplete="off"' in content and b'method="post"' in content
            assert content.count(SAMPLE.encode()) == 1 and not server.ticket
            assert visit(path)[0] == 404
        finally:
            server.shutdown()
            thread.join(2)
