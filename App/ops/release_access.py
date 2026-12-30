"""Render sealed gateway policies. This module never activates a policy."""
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
BASE_GATEWAY = "e07ccedb39afb7b8a5b997247cc03dc618449abe92ca7a1574dcec2c37870663"
# Recognition of existing rollback seals only. Rendering always requires BASE_GATEWAY.
GATEWAY_2_0 = "bb55f10a5f7d7b5940452f577f1e34e8ec153f93cf83872b2fe23c0621a47caf"
APK = "/downloads/android/Xiaoji-2.0.0-11.apk"
LAST_APK = "/downloads/android/Xiaoji-2.0.0-10.apk"
OLD_APK = "/downloads/android/Xiaoji-2.0.0-9.apk"
FORMAL_APK = "/downloads/android/Xiaoji-2.0.0-12.apk"
FILMS = ("/official/media/film/720p.mp4", "/official/media/film/1080p.mp4")
POSTER = "/official/media/film/poster.webp"

# The outer deferred handler runs last on the way out, after the default
# noindex header. Match the original target, before any route can rewrite it.
PUBLIC_DOCUMENTS = """@indexable_document {
    method GET HEAD
    expression `{http.request.orig_uri} in ['/', '/privacy/']`
}
header @indexable_document {
    -X-Robots-Tag
    match {
        status 200
        header Content-Type text/html
        header Content-Type text/html;*
    }
}
"""


def _formal(policy: str) -> str:
    """Extend #146, retaining the live APK while the new feed is still staged."""
    paths = " ".join(FILMS)
    edits = (
        (repr(APK), ", ".join(map(repr, (APK, FORMAL_APK, POSTER, *FILMS)))),
        ("img-src 'self'; connect-src 'self';", "img-src 'self'; connect-src 'self'; media-src 'self';"),
        ("@script path *.js *.mjs", (
            f"@formal_apk path {FORMAL_APK}\n"
            '\t\theader @formal_apk Content-Disposition "attachment; filename=Xiaoji-2.0.0.apk"\n'
            "\t\t@script path *.js *.mjs"
        )),
        ("request_header -Range\n\t\trequest_header -If-Range\n\t\theader >Accept-Ranges none", (
            f"@film path {paths}\n"
            "\t\theader @film Content-Type video/mp4\n"
            f"\t\t@whole_file not path {paths}\n"
            "\t\trequest_header @whole_file -Range\n"
            "\t\trequest_header @whole_file -If-Range\n"
            "\t\theader @whole_file >Accept-Ranges none"
        )),
    )
    for old, new in edits:
        if policy.count(old) != 1:
            raise ValueError("Unexpected formal gateway input")
        policy = policy.replace(old, new)
    # A denied range request receives the complete waiting page. Its local file
    # server would otherwise apply the film's range to the HTML error body.
    policy = policy.replace("rewrite * /waiting.html", (
        "request_header -Range\n\t\trequest_header -If-Range\n"
        "\t\theader >Accept-Ranges none\n\t\trewrite * /waiting.html"
    ))
    return policy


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


def render(infra: Path, sticker: bytes, secret: str, *, audience: Audience, formal: bool = False,
           legacy_public: bool = False) -> dict[str, bytes]:
    """Produce root-only files in memory. Reproduce old public seals for rollback only."""
    if not isinstance(audience, Audience):
        raise ValueError("Explicit audience required")
    if type(formal) is not bool:
        raise ValueError("Explicit release selection required")
    if type(legacy_public) is not bool or (legacy_public and audience is not Audience.PUBLIC):
        raise ValueError("Invalid legacy public profile")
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
        if not legacy_public:
            policy = PUBLIC_DOCUMENTS + policy
    if formal:
        policy = _formal(policy)
    files["access.caddy"] = policy.encode()
    seals = json.loads(files["sealed.json"])
    seals["access.caddy"] = sha256(files["access.caddy"]).hexdigest()
    files["sealed.json"] = (json.dumps(seals, sort_keys=True) + "\n").encode()
    return files
