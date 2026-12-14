"""How much a visitor downloads before the first page can show, each file compressed on its own with gzip -9.

Counted are index.html, the styles and scripts it names, and whatever those import directly. Anything loaded later
with import() is left out. The limit is the one 1.x had: 131,154 bytes plus the 60 KiB its second interface was allowed.
"""
from __future__ import annotations

import gzip
import json
import posixpath
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "public_frontend"
LIMIT = 131_154 + 60 * 1024
IMPORT = re.compile(r"""(?:^|[;\n])\s*(?:(?:import|export)\b[^"'`;()]*?\bfrom\s*|import\s*)["']([^"']+)["']""")


def first_screen(root: Path = ROOT) -> dict[str, int]:
    page = (root / "index.html").read_text(encoding="utf-8")
    waiting = re.findall(r'<link rel="(?:stylesheet|modulepreload)" href="([^"]+)"', page) + re.findall(r'<script[^>]* src="([^"]+)"', page)
    sizes: dict[str, int] = {}

    def weigh(url: str, text: str) -> None:
        sizes[url] = len(gzip.compress(text.replace("\r\n", "\n").encode("utf-8"), 9, mtime=0))

    weigh("/index.html", page)
    while waiting:
        url = waiting.pop()
        if url in sizes:
            continue
        text = (root / url.lstrip("/")).read_text(encoding="utf-8")
        weigh(url, text)
        if not url.endswith(".css"):
            waiting += [posixpath.normpath(posixpath.join(posixpath.dirname(url), target)) for target in IMPORT.findall(text)]
    return dict(sorted(sizes.items(), key=lambda item: -item[1]))


if __name__ == "__main__":
    measured = first_screen()
    total = sum(measured.values())
    print(json.dumps({"total": total, "limit": LIMIT, "left": LIMIT - total, "files": measured}, indent=2))
    sys.exit(total > LIMIT)
