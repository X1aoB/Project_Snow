"""Loopback be.01 review. Count every external model HTTP attempt before sending it."""
import argparse
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, time, timedelta
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import httpx

APP = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(APP))
from scripts import serve_communicator_200 as preview
from scripts.prepare_backend_candidate import check_candidate
from scripts.prepare_communicator_200 import fingerprint
from scripts.prepare_group_main_candidate import verify_source_tree
from ops.verify_spine_release import verify as verify_spine

LIMIT = 30
REVIEW = Path.home() / ".codex/worktrees/snow-200-backend/App/runtime/be-review"
SPINE = Path.home() / ".codex/worktrees/snow-group-main/Project_Snow/App/runtime/communicator-2.0.0/rc.05/spine"


class ReviewClock:
    """A reversible midnight for group-continuity review; credentials keep real expiry time."""
    def __init__(self):
        self.zone = ZoneInfo("Asia/Hong_Kong")
        self.day = datetime.now(self.zone).date()
        self.phase = "system"

    def now(self):
        if self.phase == "before":
            return datetime.combine(self.day, time(23, 59), self.zone)
        if self.phase == "after":
            return datetime.combine(self.day + timedelta(days=1), time(0, 1), self.zone)
        return datetime.now(self.zone)


class ReviewBudget:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS budget (id INTEGER PRIMARY KEY CHECK(id=1), sent INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO budget VALUES (1, 0)")

    def used(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT sent FROM budget WHERE id=1").fetchone()[0]

    def check(self, request):
        if request.url.host in {"127.0.0.1", "localhost", "::1"}:
            return
        if request.method == "GET" and request.url.path.rstrip("/").endswith("/models"):
            return
        if request.method != "POST" or not request.url.path.rstrip("/").endswith("/chat/completions"):
            raise httpx.RequestError("unsupported external review request")
        with closing(sqlite3.connect(self.path)) as db, db:
            changed = db.execute("UPDATE budget SET sent=sent+1 WHERE id=1 AND sent<?", (LIMIT,))
            if changed.rowcount != 1:
                raise httpx.RequestError("local review call limit reached")

    @contextmanager
    def enforce(self):
        sync = httpx.HTTPTransport.handle_request
        asynchronous = httpx.AsyncHTTPTransport.handle_async_request

        def checked(transport, request):
            self.check(request)
            return sync(transport, request)

        async def checked_async(transport, request):
            self.check(request)
            return await asynchronous(transport, request)

        with patch.object(httpx.HTTPTransport, "handle_request", checked), patch.object(
                httpx.AsyncHTTPTransport, "handle_async_request", checked_async):
            yield


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--receipt-id", required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--port", type=int, choices=range(8870, 8880), default=8870)
    args = parser.parse_args()
    from fastapi.responses import JSONResponse
    import uvicorn

    logging.disable(logging.CRITICAL)
    receipt, _ = check_candidate(args.receipt.parent, args.receipt_id)
    if args.receipt.name != "candidate-receipt.json":
        raise ValueError("expected the frozen candidate receipt")
    verify_source_tree(args.repo.resolve(), receipt["source_tree"], APP.parent)
    for directory, expected in ((preview.MEDIA, "9739c993d5fea7ac2cb6395ba4b23f4c26d1da1a93a6c8255e0c373fa580cd60"),
                                (preview.STICKERS, "6ed54ffbb6feffb7ecf145074a574ae45ecc37a6b04a63220a4c08a2616bb2d1")):
        if hashlib.sha256((directory / "manifest.json").read_bytes()).hexdigest() != expected:
            raise ValueError("rc.05 media input changed")
    pin = (APP / "ops/candidate-flags/2.0.0-spine.sha256").read_text().split()[0]
    verify_spine(SPINE.resolve(), pin)
    budget = ReviewBudget(REVIEW / "model-attempts.sqlite3")
    with tempfile.TemporaryDirectory(dir=REVIEW) as tmp, budget.enforce():
        frontend = Path(tmp) / "frontend"
        fingerprint(APP.parent, frontend)
        clock = ReviewClock()
        # The demo route captures site_now while build_app creates its handlers.
        with patch("backend.snow_app.group_protocol_v2.site_now", clock.now):
            app, _ = preview.build_app(SimpleNamespace(port=args.port, receipt=args.receipt, data_archive=preview.PUBLIC_DATA,
                media=preview.MEDIA, stickers=preview.STICKERS, data_root=REVIEW/"data-2026.12.01.1",
                spine=SPINE/"public", frontend=frontend))

        @app.middleware("http")
        async def review_budget(request, call_next):
            if request.method == "POST" and request.url.path == "/review-tools/site-clock":
                if not preview.preview_byok_origin(request, f"http://127.0.0.1:{args.port}"):
                    return JSONResponse({"error": "loopback_origin_required"}, status_code=403)
                phase = request.query_params.get("phase")
                if phase not in {"before", "after", "system"}:
                    return JSONResponse({"error": "invalid_phase"}, status_code=422)
                clock.phase = phase
                return JSONResponse({"phase": phase, "site_day": clock.now().date().isoformat()})
            if request.method == "GET" and request.url.path == "/review-tools/model-budget.json":
                return JSONResponse({"attempts": budget.used(), "limit": LIMIT}, headers={"Cache-Control": "no-store"})
            response = await call_next(request)
            if clock.phase != "system" and request.url.path == "/public/v1/config" and response.status_code == 200:
                body = json.loads(b"".join([chunk async for chunk in response.body_iterator]))
                body["group_chat"]["review_day"] = clock.now().date().isoformat()
                return JSONResponse(body, headers={"Cache-Control": "no-store"})
            return response

        with ExitStack() as sites:
            for module in ("public_main", "group_routes", "group_protocol_v2"):
                sites.enter_context(patch("backend.snow_app." + module + ".site_now", clock.now))
            uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, log_config=None, proxy_headers=False)


if __name__ == "__main__":
    main()
