"""Private service only. No review method is registered on the public app."""
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from ..accounts.keys import KeyRing
from ..accounts.routes import EmptyRequest
from ..accounts.store import AccountError, AccountStore
from ..public_store import PublicStoreUnavailable
from . import ADMIN_PREFIX, moderation, reviewer
from . import contracts as api
from .access import Database


def review(accounts, operation, payload):
    with accounts._begin() as db:
        return operation(Database(db, accounts, write=operation is moderation.decide), payload)


def install(app, settings, store, authorize):
    if settings.world_direct_v1:
        # Direct publishing never admits the local development/feedback credential.
        return
    if not (settings.world_circle_v1 and settings.accounts_v1 and settings.account_keys and store.engine):
        return
    scoped = settings.world_review_v1
    if not scoped and not settings.allow_insecure_dev:
        # A production feedback credential must never open a moderation queue.
        return
    accounts = AccountStore(store.engine, KeyRing(settings.account_keys))
    private = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
               "X-Content-Type-Options": "nosniff", "Cross-Origin-Resource-Policy": "same-origin",
               "Content-Security-Policy": "default-src 'none'; connect-src 'self'; script-src 'self'; "
                                          "style-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                                          "form-action 'none'"}
    assets = {"console": ("console.html", "text/html"), "console.js": ("console.js", "text/javascript"),
              "console.css": ("console.css", "text/css")}

    @private.middleware("http")
    async def boundary(request: Request, call_next):
        # Only an empty sign-in shell is available before verification. No capability in
        # the URL, cookie, generated HTML or public app. The existing service binds to loopback.
        name = request.url.path.rsplit("/", 1)[-1]
        if request.method == "GET" and name in assets:
            if (request.url.hostname not in {"127.0.0.1", "localhost", "::1"} or request.query_params
                    or request.url.path != request.scope["root_path"].rstrip("/") + "/" + name):
                return JSONResponse({"detail": "forbidden"}, 403, headers=headers)
            file, mime = assets[name]
            if name == "console" and scoped:
                page = Path(__file__).with_name(file).read_text(encoding="utf-8")
                return HTMLResponse(page.replace("<body>", '<body data-entry="pair">'), headers=headers)
            return FileResponse(Path(__file__).with_name(file), media_type=mime, headers=headers)
        credentials = request.headers.getlist("Authorization")
        origins = request.headers.getlist("Origin")
        try:
            if (len(credentials) != 1 or not credentials[0].isascii()
                    or (origins and origins != [f"{request.url.scheme}://{request.url.netloc}"])):
                raise HTTPException(403)
            if scoped:
                if (
                    request.url.hostname not in {"127.0.0.1", "localhost", "::1"}
                    or len(request.headers.getlist("Host")) != 1
                ):
                    raise HTTPException(403)
                scheme, _, secret = credentials[0].partition(" ")
                pairing = name == "exchange"
                if (scheme != ("SnowPair" if pairing else "SnowReview")
                        or not (reviewer.PAIR if pairing else reviewer.KEY).fullmatch(secret)):
                    raise HTTPException(403)
                request.state.review_key = secret
            else:
                if not credentials[0].startswith("Bearer "):
                    raise HTTPException(403)
                authorize(request)
        except HTTPException:
            return JSONResponse({"detail": "forbidden"}, 403, headers=headers)
        if request.query_params:
            return JSONResponse({"detail": "invalid_request"}, 422, headers=headers)
        response = await call_next(request)
        response.headers.update(headers)
        return response

    @private.exception_handler(RequestValidationError)
    async def bad_input(_request, _exc):
        return JSONResponse({"detail": "invalid_request"}, 422)

    @private.exception_handler(PublicStoreUnavailable)
    @private.exception_handler(AccountError)
    async def unavailable(_request, _exc):
        return JSONResponse({"detail": "world_unavailable"}, 503)

    if scoped:
        @private.post("/exchange")
        def exchange(request: Request, payload: EmptyRequest):
            return reviewer.exchange(accounts, request.state.review_key)

        @private.post("/leave")
        def leave(request: Request, payload: EmptyRequest):
            return reviewer.operate(accounts, request.state.review_key, None, None)

        @private.post("/status")
        def status(request: Request, payload: EmptyRequest):
            return reviewer.operate(accounts, request.state.review_key, reviewer.status, None)

    def perform(request, operation, payload):
        if scoped:
            return reviewer.operate(accounts, request.state.review_key, operation, payload)
        return review(accounts, operation, payload)

    @private.post("/cases")
    def cases(request: Request, payload: api.Queue):
        return perform(request, moderation.queue, payload)

    @private.post("/reports")
    def reports(request: Request, payload: api.ReportPage):
        return perform(request, moderation.reports, payload)

    @private.post("/decide")
    def decide(request: Request, payload: api.Decision):
        return perform(request, moderation.decide, payload)

    app.mount(ADMIN_PREFIX, private)
