"""Online owner operations. No grants, impersonation, cookies-only access or private feed queries."""
from fastapi import HTTPException, Request

from ..accounts.routes import problem
from . import PREFIX, mode, moderation, reviewer
from . import contracts as api

HEADER = "X-Snow-World-Session"
OWNER = PREFIX + "/owner"


def install(app, accounts, run, review_owner, empty):
    def register(name, model, operation):
        async def endpoint(request: Request, payload: model):
            session, _ = await review_owner(request)
            keys = request.headers.getlist(HEADER)
            if len(keys) != 1 or not reviewer.ONLINE.fullmatch(keys[0]):
                raise problem("review_unavailable", 403)
            try:
                return await run(reviewer.operate, accounts, keys[0], operation, payload, session=session)
            except HTTPException as exc:
                if exc.status_code == 403:
                    raise problem("review_unavailable", 403) from None
                raise

        app.post(OWNER + "/" + name, name="world_owner_" + name)(endpoint)

    register("entries", api.OwnerPage, moderation.entries)
    register("mode", api.Mode, mode.change)
    register("cleanup", api.Cleanup, moderation.cleanup)
    register("cases", api.Queue, moderation.queue)
    register("reports", api.ReportPage, moderation.reports)
    register("decide", api.Decision, moderation.decide)
    register("status", empty, reviewer.status)
    register("leave", empty, None)
