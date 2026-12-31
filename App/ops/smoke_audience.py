"""Identify the sealed gateway before choosing the post-switch smoke checks."""
from __future__ import annotations

from base64 import b64decode
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    # The release runner uses -I. Only import from the checked-out controller.
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from ops import owner_access, release_access
from ops.windows_test_210 import MARKER, WINDOWS_TEST_210, WindowsTest210, verify_windows_file


def _test_package(policy: bytes) -> WindowsTest210 | None:
    # Extract only the two bounded pins. identify() checks every byte of the
    # regenerated policy, Caddyfile and seals before these pins can be used.
    match = re.search(rb'>X-Snow-Windows-Test "' + re.escape(MARKER.encode())
                      + rb' ([1-9][0-9]{0,9}) ([0-9a-f]{64})"', policy)
    return WindowsTest210(match[2].decode("ascii"), int(match[1])) if match else None


def _matches(files: dict[str, bytes], expected: dict[str, bytes]) -> bool:
    if files == expected:
        return True
    # 2.0 seals also cover Caddyfile. Preserve the exact previous gateway and
    # require byte-for-byte equality of the entire corresponding profile.
    if sha256(files["Caddyfile"]).hexdigest() != release_access.GATEWAY_2_0:
        return False
    seals = json.loads(expected["sealed.json"])
    seals["Caddyfile"] = release_access.GATEWAY_2_0
    return files == {**expected, "Caddyfile": files["Caddyfile"],
                     "sealed.json": (json.dumps(seals, sort_keys=True) + "\n").encode()}


def identify(files: dict[str, bytes]) -> str:
    """A valid seal proves integrity, but does not determine the audience."""
    infra = Path(__file__).resolve().parents[1] / "infra"
    images = re.findall(rb'src="data:image/png;base64,([A-Za-z0-9+/=]+)"', files["page/waiting.html"])
    values = set(re.findall(rb"__Host-snow-owner=([a-f0-9]{64})", files["access.caddy"]))
    if len(values) != 1 or len(images) != 1:
        raise ValueError("Ambiguous gateway inputs")
    sticker = b64decode(images[0], validate=True)
    secret = values.pop().decode("ascii")
    # The pre-publication owner gateway also remains a valid rollback target.
    if _matches(files, owner_access.render(infra, sticker, secret)):
        return release_access.Audience.RESTRICTED.value
    # Installer routes require the current gateway. Never pair them with a
    # rollback Caddyfile, even if the mixed files have been resealed.
    pin = _test_package(files["access.caddy"])
    if files == release_access.render(infra, sticker, secret, audience=release_access.Audience.PUBLIC,
                                      formal=True, installers_210=True, android_letters=True, windows_test_210=pin):
        return release_access.Audience.PUBLIC.value
    for audience in release_access.Audience:
        if files == release_access.render(
                infra, sticker, secret, audience=audience, formal=True, installers_210=True,
                windows_test_210=pin):
            return audience.value
    for formal in (False, True):
        for audience in release_access.Audience:
            if _matches(files, release_access.render(infra, sticker, secret, audience=audience, formal=formal)):
                return audience.value
        public = release_access.Audience.PUBLIC
        if _matches(files, release_access.render(
                infra, sticker, secret, audience=public, formal=formal, legacy_public=True)):
            return public.value
    raise ValueError("Unrecognized gateway profile")


def selected(root: Path, configuration: Path) -> str:
    from routing import owner_overlay

    overlay = owner_overlay(root, configuration)
    if overlay is None:
        return "plain"
    files = {name: (overlay.parent / name).read_bytes() for name in (
        "Caddyfile", "access.caddy", "overlay.json", "page/waiting.html", "sealed.json"
    )}
    audience = identify(files)
    if pin := _test_package(files["access.caddy"]):
        verify_windows_file(root / "private" / WINDOWS_TEST_210[1:], pin)
    return audience


if __name__ == "__main__":
    try:
        print(selected(Path(sys.argv[1]), Path(sys.argv[2])))
    except Exception:
        # Neither the policy text nor a decoder exception may reach release logs.
        sys.exit("Unable to verify the gateway audience")
