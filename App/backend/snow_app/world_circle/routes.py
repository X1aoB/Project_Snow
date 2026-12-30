"""Only explicit same-origin requests by the currently signed-in player."""
from fastapi import Request

from ..accounts.routes import problem, signed_in
from ..content_filter import filter_pin
from . import PREFIX, moderation
from . import contracts as api
from .store import READS, Square, transact


def install(app, settings, gate):
    if not settings.world_circle_v1:
        return

    if settings.world_direct_v1:
        from . import reviewer

        @app.post(PREFIX + "/review-notice")
        async def review_notice(request: Request, payload: api.Rules):
            session = signed_in(request)
            if request.headers.getlist("X-Snow-Record-Session") != [session.session_id]:
                raise problem("record_session_changed", 409)
            if request.query_params or "X-Snow-Recovery-Only" in request.headers:
                raise problem("invalid_request")
            return await gate.runtime.run(reviewer.notices, gate.accounts, session)

    def register(name, model, operation):
        async def endpoint(request: Request, payload: model):
            session = signed_in(request)
            if session.closing or request.headers.getlist("X-Snow-Record-Session") != [session.session_id]:
                raise problem("record_session_changed", 409)
            if request.query_params or ("X-Snow-Recovery-Only" in request.headers and operation not in READS):
                raise problem("invalid_request")
            return await gate.runtime.run(
                transact,
                gate.accounts,
                session,
                operation,
                payload,
                None if settings.world_direct_v1 else settings.world_filter_path,
                filter_sha256=None if settings.world_direct_v1 else filter_pin(settings),
                direct=settings.world_direct_v1,
                review_enabled=None if settings.allow_insecure_dev else settings.world_review_v1,
            )

        app.post(PREFIX + "/" + name, name="world_" + name)(endpoint)

    register("rules", api.Rules, Square.rules)
    register("accept", api.Accept, Square.accept)
    register("profile", api.Profile, Square.profile)
    register("feed", api.Page, Square.feed)
    register("detail", api.Detail, Square.detail)
    register("post", api.Post, Square.publish)
    register("comment", api.Comment, Square.publish)
    register("like", api.Like, Square.like)
    register("delete", api.Target, Square.delete)
    register("notifications", api.Page, Square.notifications)
    register("read", api.Read, Square.read)
    register("blocks", api.Page, Square.blocks)
    register("block", api.Block, Square.block)
    register("report", api.Report, moderation.report)
    register("cases", api.Page, moderation.cases)
    register("appeal", api.Appeal, moderation.appeal)
