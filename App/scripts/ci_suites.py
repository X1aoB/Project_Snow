"""Discover disjoint Python suites for hosted CI and the local check runner."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

if __package__:
    from .ci_test_layout import APP, SUITES, suite_for
else:
    from ci_test_layout import APP, SUITES, suite_for


def discover(app: Path = APP) -> dict[str, list[Path]]:
    suites = {name: [] for name in SUITES}
    for directory in (app / "tests", app / "scripts"):
        paths = set(directory.rglob("test_*.py")) | set(directory.rglob("*_test.py"))
        for path in sorted(paths):
            suites[suite_for(path, app)].append(path.relative_to(app))
    return suites


# Whole modules share the same Playwright site. The largest measured modules
# have explicit weights; new ones get a stable estimate instead of being lost.
_BROWSER_SECONDS = {
    "test_preview_feedback": 68, "test_pages": 35, "test_scenery": 37,
    "test_preview_voices": 36, "test_conversation": 29, "test_records": 26,
    "test_local_interactions": 24, "test_local_activities": 18,
    "test_voice_draw": 16, "test_voice": 15, "test_groups": 12,
    "test_notes_1210": 10, "test_notes_1209": 9, "test_release_home": 10,
}


def browser_shards(files: list[Path], count: int, app: Path = APP) -> list[list[Path]]:
    if not 1 <= count <= len(files) or len(set(files)) != len(files):
        raise ValueError("invalid browser partition")
    def weight(path):
        if path.stem in _BROWSER_SECONDS:
            return _BROWSER_SECONDS[path.stem]
        return max(2, len((app / path).read_bytes().replace(b"\r\n", b"\n")) // 1024)
    loads = [0] * count
    parts = [[] for _ in loads]
    for path in sorted(files, key=lambda p: (-weight(p), p.as_posix())):
        least = loads.index(min(loads))
        parts[least].append(path)
        loads[least] += weight(path)
    return [sorted(part) for part in parts]


def run_suite(suite: str, *, junit: Path | None = None, workers: int = 2,
              include_nightly: bool = False, list_only: bool = False, shard: str = "") -> int:
    files = discover()[suite]
    if shard:
        index, count = map(int, shard.split("/"))
        if suite != "browser" or not 1 <= index <= count:
            raise ValueError("invalid browser shard")
        files = browser_shards(files, count)[index - 1]
        print(f"Browser shard {index}/{count}:", *(path.name for path in files), flush=True)
    if list_only:
        print("\n".join(path.as_posix() for path in files))
        return 0
    if not files:
        raise ValueError(f"empty {suite} suite")
    env = os.environ.copy()
    env.pop("RUN_PUBLIC_E2E", None)
    if suite == "postgres" and not env.get("TEST_POSTGRES_URL"):
        raise ValueError("postgres suite requires an explicit synthetic TEST_POSTGRES_URL")
    if suite != "postgres":
        env.pop("TEST_POSTGRES_URL", None)
    if suite == "browser":
        env.update(RUN_PUBLIC_E2E="1", PROJECT_SNOW_PLAYWRIGHT_CHANNEL="chrome")
    args = [sys.executable, "-m", "pytest", "-q", "--durations=10",
            "-m", "not runtime_data" if include_nightly else "not runtime_data and not nightly"]
    if workers > 1 and suite != "postgres":
        distribution = "worksteal" if suite == "portable" else "loadfile"
        args.extend(["-n", str(workers), "--dist", distribution])
    if junit:
        args.append("--junitxml=" + str(junit.resolve()))
    return subprocess.run([*args, *(str(path) for path in files)], cwd=APP, env=env).returncode


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("suite", choices=SUITES)
    parser.add_argument("--junit", type=Path)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--nightly", action="store_true")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--shard", default="", help="1-based browser shard, for example 1/3")
    args = parser.parse_args()
    return run_suite(args.suite, junit=args.junit, list_only=args.list, workers=args.workers,
                     include_nightly=args.nightly, shard=args.shard)


if __name__ == "__main__":
    raise SystemExit(main())
