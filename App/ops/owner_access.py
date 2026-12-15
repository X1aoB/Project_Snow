"""Build the owner-only site from reviewed assets. Never write the token to stdout."""
from __future__ import annotations

from base64 import b64encode
from hashlib import sha256
from pathlib import Path
import json
import re

STICKER_DIGEST = "5dcc6919a536bf102e57e38eaa05d0d81029439d4d4667c086ce68e7d7542271"
OWNER = "/srv/project-snow/runtime/routing/owner"
OVERLAY = {"services": {"caddy": {"volumes": [f"{OWNER}/Caddyfile:/etc/caddy/Caddyfile:ro"]}}}


def render(infra: Path, sticker: bytes, secret: str) -> dict[str, bytes]:
    """The site and credentials are root-only deployment artifacts, outside git."""
    if sha256(sticker).hexdigest() != STICKER_DIGEST:
        raise ValueError("Waiting sticker differs from the reviewed public asset")
    if not re.fullmatch("[0-9a-f]{64}", secret):
        raise ValueError("Invalid owner secret")
    template = (infra / "owner-waiting.html").read_text(encoding="utf-8")
    policy = (infra / "owner-access.caddy").read_text(encoding="utf-8")
    config = (infra / "Caddyfile").read_text(encoding="utf-8")
    if (template.count("__STICKER__") != 1 or template.count("<style>") != 1
            or policy.count("__OWNER_TOKEN__") != 2 or policy.count("__STYLE_HASH__") != 1
            or "import /etc/project-snow-routing/owner/access.caddy" not in config):
        raise ValueError("Incomplete private site")
    css = template.split("<style>", 1)[1].split("</style>", 1)[0]
    style_hash = b64encode(sha256(css.encode()).digest()).decode("ascii")
    page = template.replace("__STICKER__", b64encode(sticker).decode("ascii"))
    access = policy.replace("__OWNER_TOKEN__", secret).replace("__STYLE_HASH__", style_hash)
    files = {
        "Caddyfile": config.encode(),
        "access.caddy": access.encode(),
        "page/waiting.html": page.encode(),
        "overlay.json": (json.dumps(OVERLAY, sort_keys=True) + "\n").encode(),
    }
    checksums = {name: sha256(content).hexdigest() for name, content in files.items()}
    files["sealed.json"] = (json.dumps(checksums, sort_keys=True) + "\n").encode()
    return files
