"""Read-only source / immutable bundle preflight. Never inject the QA preview.

Run from App: python -B -m scripts.check_pwa_candidate [--bundle .build/public-ui]
This verifies packaging, not installation, browser behavior or human acceptance.
"""
from __future__ import annotations

import argparse
import json
from html.parser import HTMLParser
from pathlib import Path

from backend.snow_app import pwa
from backend.snow_app.frontend_identity import FrontendIdentity
from scripts.measure_first_screen import LIMIT, first_screen
from scripts.prepare_public_frontend import verify_bundle

APP = Path(__file__).resolve().parents[1]


class _Head(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside = False
        self.links = {}
        self.meta = {}

    def handle_starttag(self, tag, attrs):
        if tag == "head":
            self.inside = True
        if not self.inside:
            return
        attr = dict(attrs)
        if tag == "link":
            for rel in (attr.get("rel") or "").lower().split():
                self.links.setdefault(rel, []).append(attr.get("href"))
        if tag == "meta":
            self.meta[(attr.get("name") or "").lower()] = attr.get("content")

    def handle_endtag(self, tag):
        if tag == "head":
            self.inside = False


def inspect_inputs(root: Path, *, packaged=False) -> dict:
    frontend = root / "public_frontend"
    identity = None
    if packaged:
        verified = verify_bundle(root)
        identity = FrontendIdentity(verified["track"], verified["version"], verified["bundle_sha256"])
        if (identity.track, identity.version) != ("current", "2.1.0"):
            raise ValueError("wrong web-app candidate")
    html = (frontend / "index.html").read_text("utf-8")
    head = _Head()
    head.feed(html)
    head.close()
    source = pwa.WorkerSource.load(frontend)
    bundle = pwa.WebBundle.build(frontend, root / "frontend/shared/brand", identity, source)
    clean = not any(needle in html or (source and (needle in source.script or needle in source.offline))
                    for needle in ("/__pwa__/", "__snowPwaProbe", "QA build ", "tests/fixtures/"))
    checks = {
        "manifest_link": head.links.get("manifest") == [pwa.MANIFEST],
        "apple_icon": head.links.get("apple-touch-icon") == ["/pwa/icon-180.png"],
        "apple_capable": head.meta.get("apple-mobile-web-app-capable") == "yes",
        "safe_area": "viewport-fit=cover" in (head.meta.get("viewport") or "").replace(" ", ""),
        "worker_ready": bundle.worker is not None,
        "no_preview_hooks": clean,
    }
    result = {"scope": "package" if packaged else "source", "release": bundle.release, "checks": checks}
    if not packaged:
        size = sum(first_screen(frontend).values())
        result["first_screen_bytes"] = size
        result["remaining_bytes"] = LIMIT - size
        checks["first_screen_budget"] = size <= LIMIT
    result["pending"] = [key for key, passed in checks.items() if not passed]
    result["preflight_passed"] = not result["pending"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path)
    args = parser.parse_args()
    try:
        report = inspect_inputs(args.bundle or APP, packaged=args.bundle is not None)
    except (OSError, ValueError, KeyError, TypeError):
        report = {"preflight_passed": False, "pending": ["invalid_or_incomplete_bundle"]}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["preflight_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
