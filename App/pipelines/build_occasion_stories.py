"""Project only individually approved original scenes. Does not write the review file."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

APP_ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(APP_ROOT))

from backend.snow_app.occasion_stories import RELEASE, validated_rows


REVIEW = APP_ROOT / "pipelines/review/occasion_stories.v1.json"


def project(path: Path = REVIEW) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {"schema_version": 1, "source": "original_occasion_dialogue", "stories": validated_rows(data, authoring=True)}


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
        raise SystemExit("Occasion release differs from approved source rows")
