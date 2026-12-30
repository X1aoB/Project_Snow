"""Loopback-only fixtures, derived from the web regression server with simulated voices."""

from __future__ import annotations

import hashlib
import json
import secrets
from pathlib import Path

from mobile.personal.media import SCENE_PIN

APP = Path(__file__).resolve().parents[2]
GROUP_REPLIES = {
    "芬妮": "我准备好啦！今天先去哪里？",
    "里芙": "我在听。我们可以一起商量。",
    "米娅": "等我一下，我把东西收好就来。",
}
PROVIDERS = ("openai", "deepseek", "dashscope", "zhipu", "moonshot", "anthropic", "xai", "gemini", "relay")
RELAY = "https://relay.example.com/v1"
MEDIA_PINS = {
    "media": "9739c993d5fea7ac2cb6395ba4b23f4c26d1da1a93a6c8255e0c373fa580cd60",
    "sticker": "6ed54ffbb6feffb7ecf145074a574ae45ecc37a6b04a63220a4c08a2616bb2d1",
}


def offline(event, _args):
    # asyncio's Windows socketpair connects to an ephemeral loopback port.
    if event == "socket.connect" and isinstance(_args[1], tuple) and _args[1][0] in {"127.0.0.1", "::1"}:
        return
    if event in {"socket.connect", "socket.sendto", "socket.getaddrinfo", "socket.gethostbyname"}:
        raise PermissionError("mobile fixture cannot contact external services")


def media_settings(spine=None, scenes=None, portraits=None, stickers=None):
    from ops.verify_spine_release import verify

    result = {}
    if spine:
        pin = (APP / "ops/candidate-flags/2.0.0-spine.sha256").read_text(encoding="ascii").strip()
        verify(spine.resolve(strict=True), pin)
        result.update(spine_stage_root=spine.resolve() / "public", spine_stage_v1=True)
    if scenes:
        if hashlib.sha256((scenes / "manifest.json").read_bytes()).hexdigest() != SCENE_PIN:
            raise ValueError("scene manifest does not match this candidate")
        # create_app verifies each file via SceneArt before serving a single image.
        result.update(scene_art_root=scenes.resolve(strict=True))
    for name, path in (("media", portraits), ("sticker", stickers)):
        if path:
            if hashlib.sha256((path / "manifest.json").read_bytes()).hexdigest() != MEDIA_PINS[name]:
                raise ValueError(f"{name} manifest does not match this candidate")
            result[f"{name}_root"] = path.resolve(strict=True)
            result[f"{name}_version"] = path.name
    return result


def build(folder, **options):
    from starlette.responses import JSONResponse, Response

    from backend.snow_app.config import GROUP_FEATURES
    from scripts.serve_local_200 import DemoBailian, demo_voice_library
    from tests.browser.site import KEY, NAMES, Site

    instance = secrets.token_hex(12)

    class PhoneSite(Site):
        async def _in_front(self, request, call_next):
            if (
                request.headers.get("host") != self.origin.split("://")[1]
                or request.headers.get("origin", self.origin) != self.origin
                or request.headers.get("sec-fetch-site") == "cross-site"
            ):
                return Response(status_code=403)
            path = request.url.path
            request.state.local_activities = path.startswith("/public/v2/activities/")
            if path == "/public/v1/byok/session" and request.method == "POST":
                try:
                    payload = await request.json()
                except ValueError:
                    return Response(status_code=400)
                if not isinstance(payload, dict) or payload.get("api_key") != KEY:
                    return JSONResponse({"detail": {"code": "provider_credential_rejected"}}, status_code=403)
                if payload.get("provider") == "relay" and payload.get("base_url") != RELAY:
                    return JSONResponse({"detail": {"code": "relay_url_invalid"}}, status_code=422)
            reply = await super()._in_front(request, call_next)
            if path in {"/public/v1/config", "/public/v1/health/live"} and reply.status_code == 200:
                config = json.loads(b"".join([part async for part in reply.body_iterator]))
                config["mobile_preview"] = {"instance": instance}
                if path.endswith("/config"):
                    config["mobile_preview"].update(sample=KEY, relay=RELAY, activities=True, tones=True)
                headers = {
                    k: v for k, v in reply.headers.items() if k not in {"content-length", "content-type"}
                }
                reply = JSONResponse(config, headers={**headers, "cache-control": "no-store"})
            # A preview keeps the same localhost origin across upgrades. Do not
            # mix modules from two service builds. Hashed media keeps its cache.
            if path == "/" or path.endswith((".html", ".css", ".js", ".mjs", ".json")):
                reply.headers["cache-control"] = "no-store"
            return reply

    library = demo_voice_library(folder)
    site = PhoneSite(
        folder,
        app_version="2.1.0-internal.13",
        group_features=GROUP_FEATURES,
        voice_v1=False,
        voice_draw_v1=True,
        voice_library_root=library,
        subscription_enabled=False,
        enabled_providers=PROVIDERS,
        admin_token=secrets.token_urlsafe(32),
        credential_key=secrets.token_bytes(32),
        qq_key=secrets.token_bytes(32),
        state_hmac_key=secrets.token_bytes(32),
        ip_hmac_key=secrets.token_bytes(32),
        **media_settings(**options),
    )
    # Site already routes HTTP and the task protocol to a local vendor. Replace
    # its silent audio with generated PCM so the same mouth renderer runs here.
    site.vendor = DemoBailian()
    # Distinct replies make it possible to check the order of the timeline,
    # conversation preview and mouth animation on an actual phone.
    lines = {NAMES[name]: reply for name, reply in GROUP_REPLIES.items()}
    site.group_line = lambda speaker: lines.get(speaker, "大家好呀。")
    site.app.state.install_preview_activities()
    site.app.router.routes.sort(key=lambda route: getattr(route, "name", "") == "public_frontend")
    return site
