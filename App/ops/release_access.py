"""Render sealed gateway policies. This module never activates a policy."""
from __future__ import annotations

from enum import Enum
from hashlib import sha256
import json
from pathlib import Path

from ops import owner_access
from ops.windows_test_210 import WINDOWS_TEST_210, WindowsTest210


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
INSTALLERS_210 = (
    "/downloads/android/Xiaoji-2.1.0-13.apk",
    "/downloads/desktop/Xiaoji-2.1.0-win32-x64.exe",
    "/downloads/desktop/Xiaoji-2.1.0-darwin-arm64.dmg",
    "/downloads/desktop/Xiaoji-2.1.0-darwin-x64.dmg",
)
FILMS = ("/official/media/film/720p.mp4", "/official/media/film/1080p.mp4")
POSTER = "/official/media/film/poster.webp"

# Hash of the small, fixed fallback in the production HTML. Keep the global
# policy intact, including on every API, owner, privacy and download route.
ANDROID_LETTER_HASH = "sha256-8KK6u38OqVAp35TCxzZlb6+2PV8B/2jL70KAXNijh4k="


def android_letter_policy(gateway: bytes) -> str:
    prefix = 'Content-Security-Policy "'
    [policy] = [line.strip()[len(prefix):-1] for line in gateway.decode().splitlines()
                if line.strip().startswith(prefix) and line.endswith('"')]
    if policy.count("script-src 'self' ") != 1:
        raise ValueError("Unexpected application script policy")
    return policy.replace("script-src 'self' ", f"script-src 'self' '{ANDROID_LETTER_HASH}' ")


def _android_documents(gateway: bytes) -> str:
    return """@android_letter_document {
    method GET HEAD
    path / /index.html
}
header @android_letter_document {
    Content-Security-Policy "__DOCUMENT_POLICY__"
    match {
        status 200
        header Content-Type text/html
        header Content-Type text/html;*
    }
}
""".replace("__DOCUMENT_POLICY__", android_letter_policy(gateway))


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


def _installers_210(policy: str, test: WindowsTest210 | None) -> str:
    """Reserve the entire desktop namespace, then allow only exact original targets."""
    _, windows, *mac = INSTALLERS_210
    paths = INSTALLERS_210
    test_header = ""
    if test is not None:
        # Keep the unsigned NSIS package separate from all release and updater paths.
        paths = (*paths, WINDOWS_TEST_210)
        windows += " " + WINDOWS_TEST_210
        test_header = (
            f"\t\t@windows_test_210 path {WINDOWS_TEST_210}\n"
            "\t\theader @windows_test_210 {\n"
            f'\t\t\t>X-Snow-Windows-Test "{test.marker}"\n'
            "\t\t\tmatch {\n"
            "\t\t\t\tstatus 200\n"
            f"\t\t\t\theader Content-Length {test.size}\n"
            "\t\t\t}\n"
            "\t\t}\n"
        )
    edits = (
        ("'/downloads/android/*')", "'/downloads/android/*', '/downloads/desktop', '/downloads/desktop/*')"),
        ("(?:official|downloads/android)", "(?:official|downloads/android|downloads/desktop)"),
        (repr(FORMAL_APK), ", ".join(map(repr, (FORMAL_APK, *paths)))),
        ("@script path *.js *.mjs", (
            f"@installer_210 path {' '.join(paths)}\n"
            '\t\theader @installer_210 Content-Disposition '
            '"attachment; filename={http.request.uri.path.file}"\n'
            f"\t\t@windows_210 path {windows}\n"
            "\t\theader @windows_210 Content-Type application/vnd.microsoft.portable-executable\n"
            f"\t\t@mac_210 path {' '.join(mac)}\n"
            "\t\theader @mac_210 Content-Type application/x-apple-diskimage\n"
            f"{test_header}"
            "\t\t@script path *.js *.mjs"
        )),
    )
    for old, new in edits:
        if policy.count(old) != 1:
            raise ValueError("Unexpected 2.1.0 gateway input")
        policy = policy.replace(old, new)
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
           legacy_public: bool = False, installers_210: bool = False, android_letters: bool = False,
           windows_test_210: WindowsTest210 | None = None) -> dict[str, bytes]:
    """Produce root-only files in memory. Reproduce old public seals for rollback only.

    For 2.1.0 use render(infra, sticker, secret, audience=Audience.RESTRICTED,
    formal=True, installers_210=True). Select Audience.PUBLIC for the public policy.
    This seals routes only. Stage independently accepted, signed regular files under
    private/downloads and retain the previous packages and Android feed for rollback.
    For the separate unsigned Windows test only, pass windows_test_210 from
    ops.windows_test_210.verify_windows_test_210. Omit it to withdraw that route.
    Never log the returned files or include them in public artifacts.
    """
    if not isinstance(audience, Audience):
        raise ValueError("Explicit audience required")
    if type(formal) is not bool:
        raise ValueError("Explicit release selection required")
    if type(legacy_public) is not bool or (legacy_public and audience is not Audience.PUBLIC):
        raise ValueError("Invalid legacy public profile")
    if type(installers_210) is not bool or (installers_210 and (not formal or legacy_public)):
        raise ValueError("Invalid 2.1.0 installer profile")
    if type(android_letters) is not bool or (android_letters and (audience is not Audience.PUBLIC or not installers_210)):
        raise ValueError("Invalid Android letter fallback profile")
    if windows_test_210 is not None and (type(windows_test_210) is not WindowsTest210 or not installers_210):
        raise ValueError("Invalid Windows test profile")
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
    if installers_210:
        policy = _installers_210(policy, windows_test_210)
    if android_letters:
        policy = _android_documents(files["Caddyfile"]) + policy
    files["access.caddy"] = policy.encode()
    seals = json.loads(files["sealed.json"])
    seals["access.caddy"] = sha256(files["access.caddy"]).hexdigest()
    files["sealed.json"] = (json.dumps(seals, sort_keys=True) + "\n").encode()
    return files
