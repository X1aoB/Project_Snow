"""Write public_frontend/assets-manifest.json: every script and style the pages can load, dependencies first.

The production build renames each of these files after its content and rewrites the literal paths that point to it.
So a file that is missing here would be cached under a name that never changes, and a path that is not a plain string
could not be rewritten. Run this after adding, removing or renaming a file in public_frontend.

    python App/scripts/build_asset_manifest.py
    python App/scripts/build_asset_manifest.py --check
"""
from __future__ import annotations

import argparse
import json
import posixpath
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
PAGES = ("index.html", "privacy/index.html")
# Served by the API under a fixed address, or meant to be downloaded by name.
BY_NAME = ("statistics/", "downloads/")
# Loaded by the stage checks of a running candidate, not by a page.
TOOLS = ("modules/character-stage/task-fairness.mjs",)
PICTURES = ("assets/avatars/longyan-neutral-96.webp", "assets/avatars/longyan-neutral-200.webp")
SHARED = ("xiaoji-icon.png", "xiaoji-icon-192.png", "xiaoji-icon-32.png", "xiaoji-icon-64.png", "xiaoji-icon.ico")
LITERAL = re.compile(r"""(["'`])((?:/|\.{1,2}/)[A-Za-z0-9_./-]+\.(?:js|mjs|css|webp|png|ico))\1""")


def references(text: str, url: str, known: set[str]) -> set[str]:
    found = {posixpath.normpath(posixpath.join(posixpath.dirname(url), target)) for _, target in LITERAL.findall(text)}
    return (found & known) - {url}


def build(app: Path = APP) -> dict:
    root = app / "public_frontend"
    code = {f"/{path.relative_to(root).as_posix()}": path for pattern in ("*.js", "*.mjs", "*.css") for path in root.rglob(pattern)
            if not path.relative_to(root).as_posix().startswith(BY_NAME) and not re.search(r"\.[0-9a-f]{12,64}$", path.stem)}
    files = {**code, **{f"/{name}": root / name for name in PICTURES}, **{f"/shared/brand/{name}": app / "frontend/shared/brand" / name for name in SHARED}}
    known = set(files)
    needs = {url: references(path.read_text(encoding="utf-8"), url, known) if url in code else set() for url, path in files.items()}
    in_pages = set().union(*(references((root / page).read_text(encoding="utf-8"), f"/{page}", known) for page in PAGES))

    wanted, open_urls = set(), [*in_pages, *(f"/{name}" for name in TOOLS)]
    while open_urls:
        url = open_urls.pop()
        if url not in wanted:
            wanted.add(url)
            open_urls.extend(needs[url])
    wanted |= {url for url in files if url not in code}
    if unused := sorted(set(code) - wanted):
        raise ValueError("no page loads these files: " + ", ".join(unused))

    ordered: list[str] = []
    waiting = {url: needs[url] & wanted for url in sorted(wanted)}
    while waiting:
        ready = [url for url, rest in waiting.items() if rest <= set(ordered)]
        if not ready:
            raise ValueError("these files load each other, so none can be named first: " + ", ".join(sorted(waiting)))
        ordered.extend(ready)
        for url in ready:
            del waiting[url]
    return {"schema_version": "project-snow-frontend-build-1", "assets": [
        {"source": files[url].relative_to(app).as_posix(), "public_url": url,
         **({"dependencies": sorted(needs[url])} if needs[url] else {}),
         **({} if url in in_pages else {"required_html": False})} for url in ordered]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="fail when the checked-in list is out of date")
    args = parser.parse_args()
    target, text = APP / "public_frontend/assets-manifest.json", json.dumps(build(), ensure_ascii=False, indent=2) + "\n"
    if args.check:
        if target.read_text(encoding="utf-8") != text:
            raise SystemExit("assets-manifest.json is out of date: run App/scripts/build_asset_manifest.py")
    else:
        target.write_text(text, encoding="utf-8", newline="\n")
    print(f"{text.count('public_url')} files")


if __name__ == "__main__":
    main()
