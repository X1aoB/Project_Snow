"""Ephemeral browser handoff for the sealed owner gateway. This never signs in an account."""
from __future__ import annotations

import asyncio
from hashlib import sha256
import re
import secrets
from time import monotonic

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

PREPARE = "/_owner/prepare"
ENTER = "/_owner/enter"
SCOPE = "x-snow-owner-flow"
ORIGIN = "https://snow.xiaob.dev"
LIFETIME = 45
LIMIT = 8
NOCACHE = {"Cache-Control": "private, no-store"}


class OwnerEntry:
    """One Uvicorn worker per colour. A restart or a colour change invalidates pending tickets."""

    def __init__(self, clock=monotonic):
        self.clock = clock
        self.pending: dict[bytes, tuple[str, float]] = {}

    @staticmethod
    def denied() -> Response:
        return Response(status_code=404, headers=NOCACHE)

    async def handle(self, request: Request) -> Response:
        prepare = request.url.path == PREPARE
        flow = "prepare" if prepare else "enter"
        mime = "application/json" if prepare else "application/x-www-form-urlencoded"
        if (request.method != "POST" or request.url.query or request.headers.getlist(SCOPE) != [flow]
                or request.headers.getlist("content-type") != [mime]):
            return self.denied()
        origins = request.headers.getlist("origin")
        if len(origins) != 1 or (prepare and origins != [ORIGIN]):
            return self.denied()
        if not prepare and (not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{3,4}", origins[0])
                            or request.headers.get("sec-fetch-mode") != "navigate"
                            or request.headers.get("sec-fetch-dest") != "document"):
            return self.denied()

        body = bytearray()
        try:
            async with asyncio.timeout(3):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 96:
                        return self.denied()
                    body.extend(chunk)
        except TimeoutError:
            return self.denied()

        now = self.clock()
        self.pending = {k: v for k, v in self.pending.items() if v[1] > now}
        if prepare:
            match = re.fullmatch(rb'\{"port":([1-9][0-9]{3,4})\}', body)
            if not match or not 1024 <= int(match[1]) <= 65535 or len(self.pending) >= LIMIT:
                return self.denied()
            token = secrets.token_hex(32)
            source = f"http://127.0.0.1:{int(match[1])}"
            self.pending[sha256(token.encode()).digest()] = (source, now + LIFETIME)
            return JSONResponse({"ticket": token}, headers=NOCACHE)

        match = re.fullmatch(rb"ticket=([0-9a-f]{64})", body)
        if not match:
            return self.denied()
        key = sha256(match[1]).digest()
        entry = self.pending.get(key)
        if not entry or entry[0] != origins[0]:
            return self.denied()
        del self.pending[key]  # No yield between the check and consumption.
        return Response(status_code=204, headers={**NOCACHE, "X-Snow-Owner-Granted": "once"})
