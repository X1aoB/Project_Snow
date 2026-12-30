"""Publish individually reviewed scenes or the pinned 2.1.0 manuscript. Never edit the source."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(APP_ROOT))

from backend.snow_app.occasion_stories import (  # noqa: E402
    MANUSCRIPT,
    RELEASE,
    SOURCE,
    direct_adoption,
    read_bundle,
    validated_rows,
)

REVIEW = APP_ROOT / MANUSCRIPT


def project(path: Path = REVIEW) -> dict:
    data = read_bundle(path)
    result = {"schema_version": 1, "source": SOURCE, "stories": validated_rows(data, authoring=True)}
    if adoption := direct_adoption(data):
        result["direct_adoption"] = adoption
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    op = parser.add_mutually_exclusive_group(required=True)
    op.add_argument("--write", action="store_true")
    op.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = json.dumps(project(), ensure_ascii=False, indent=2) + "\n"
    if args.write:
        RELEASE.write_text(content, encoding="utf-8", newline="\n")
    elif RELEASE.read_text(encoding="utf-8") != content:
        raise SystemExit("Occasion release differs from the current source and publication rules")
