"""Read-only, same-origin delivery of explicitly prepared local wardrobe assets."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from starlette.responses import FileResponse, Response

PREFIX = "/_local/wardrobe/"
VERSION = r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}\.[0-9]{1,4}"
OBJECT = r"objects/[0-9a-f]{64}\.(?:json|webp|png|atlas)"


class PreviewWardrobe:
    def __init__(self, root: Path):
        self.root = root
        self.opened: set[str] = set()

    def _asset(self, version: str, name: str):
        if re.fullmatch(VERSION, version) and re.fullmatch(OBJECT, name):
            file = self.root / version / "public" / name
            if file.resolve() == file and file.is_file() and 0 < file.stat().st_size <= 16 * 1024 * 1024:
                return file
        return None

    def describe(self):
        # An unfinished build cannot replace the active set. Keep the prior version readable
        # for clients that still have it open. No original material or executable modules here.
        try:
            active = self.root / "active.json"
            if active.resolve() != active or active.stat().st_size > 1024:
                return None
            pointer = json.loads(active.read_text(encoding="utf-8"))
            version, ref = pointer["version"], pointer["manifest"]
            name = "objects/" + ref["sha256"] + ".json"
            file = self._asset(version, name)
            if (not file or ref["path"] != name or file.stat().st_size != ref["bytes"]
                    or hashlib.sha256(file.read_bytes()).hexdigest() != ref["sha256"]):
                return None
            self.opened.add(version)
            return {"base": PREFIX + version + "/", "manifest": {"path": name, "bytes": ref["bytes"], "sha256": ref["sha256"]}}
        except (ValueError, TypeError, KeyError, OSError, RuntimeError):
            return None

    def response(self, scope):
        version, _, name = scope["path"].removeprefix(PREFIX).partition("/")
        if scope["method"] in ("GET", "HEAD") and version in self.opened:
            try:
                file = self._asset(version, name)
                if file:
                    return FileResponse(file, headers={"Cache-Control": "private, max-age=86400, immutable",
                                        "Cross-Origin-Resource-Policy": "same-origin", "X-Content-Type-Options": "nosniff",
                                        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"})
            except (OSError, RuntimeError, ValueError):
                pass
        return Response(status_code=404)
