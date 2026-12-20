"""Render the reviewed 2.0.0 gateway for Android 11. This module never activates a policy."""
from __future__ import annotations

from enum import Enum
from hashlib import sha256
import json
from pathlib import Path

from ops import owner_access


class Audience(Enum):
    RESTRICTED = "restricted"
    PUBLIC = "public"


# A change to the private policy requires review before it can be opened.
BASE_POLICY = "d562be567b993bc35093256bcee808e23cd34f7593ecbc7eeba4159d692b7667"
BASE_GATEWAY = "bb55f10a5f7d7b5940452f577f1e34e8ec153f93cf83872b2fe23c0621a47caf"
APK = "/downloads/android/Xiaoji-2.0.0-11.apk"
LAST_APK = "/downloads/android/Xiaoji-2.0.0-10.apk"
OLD_APK = "/downloads/android/Xiaoji-2.0.0-9.apk"


def _open(policy: str) -> str:
    """Replace only the waiting handler. Keep the guarded launcher, file rules and cookie stripping."""
    start = policy.index("@visitor not header_regexp owner_cookie ")
    stop = policy.index("# This point is reachable only", start)
    end = policy.index("@versioned_art {", stop)
    condition = policy[start:stop].splitlines()[0].removeprefix("@visitor ")
    # Only a previously authorized launcher can request a one-time handoff.
    # The existing redemption route runs first and still consumes a valid ticket.
    # Personal subscription pairing and ordinary account auth remain application checks.
    return policy[:start] + f"""@internal path /api /api/* /admin /admin/* /internal /internal/* /docs /redoc /openapi.json
respond @internal 404
@restricted {{
    path /_owner /_owner/* {OLD_APK} {LAST_APK}
    {condition}
}}
respond @restricted 404
# Public documents and API responses still use the existing no-store policy.
""" + policy[end:]


def render(infra: Path, sticker: bytes, secret: str, *, audience: Audience) -> dict[str, bytes]:
    """Produce root-only files in memory. The default #145 renderer remains restricted."""
    if not isinstance(audience, Audience):
        raise ValueError("Explicit audience required")
    template = (infra / "owner-access.caddy").read_text(encoding="utf-8")
    if sha256(template.encode()).hexdigest() != BASE_POLICY:
        raise ValueError("Unreviewed base policy")
    files = owner_access.render(infra, sticker, secret)
    if sha256(files["Caddyfile"]).hexdigest() != BASE_GATEWAY:
        raise ValueError("Unreviewed base gateway")
    policy = files["access.caddy"].decode()
    # The two substitutions by owner_access.render must leave the reviewed matcher intact.
    matcher = next(line for line in template.splitlines() if line.startswith("@visitor "))
    if policy.splitlines().count(matcher.replace("__OWNER_TOKEN__", secret)) != 1:
        raise ValueError("Unexpected rendered policy")
    if policy.count(repr(LAST_APK)) != 1 or APK in policy:
        raise ValueError("Unexpected Android allowlist")
    policy = policy.replace(repr(LAST_APK), f"{LAST_APK!r}, {APK!r}")
    if audience is Audience.PUBLIC:
        policy = _open(policy)
    files["access.caddy"] = policy.encode()
    seals = json.loads(files["sealed.json"])
    seals["access.caddy"] = sha256(files["access.caddy"]).hexdigest()
    files["sealed.json"] = (json.dumps(seals, sort_keys=True) + "\n").encode()
    return files