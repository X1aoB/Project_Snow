"""Discover disjoint Python suites for hosted CI and the local check runner."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

if __package__:
    from .ci_test_layout import APP, SUITES, TEST_PATTERNS, TEST_ROOTS, suite_for
else:
    from ci_test_layout import APP, SUITES, TEST_PATTERNS, TEST_ROOTS, suite_for


def discover(app: Path = APP) -> dict[str, list[Path]]:
    suites = {name: [] for name in SUITES}
    for root in TEST_ROOTS:
        paths = {path for pattern in TEST_PATTERNS for path in (app / root).rglob(pattern) if path.is_file()}
        for path in sorted(paths):
            suites[suite_for(path, app)].append(path.relative_to(app))
    return suites


def browser_seconds(path: Path, app: Path = APP) -> int:
    """Measured seconds of a browser module; a new one gets a stable estimate instead of being lost.

    `python scripts/browser_lanes.py --record` refreshes the measurements.
    """
    weights = app / "tests/browser/lanes.json"
    seconds = json.loads(weights.read_text(encoding="utf8"))["seconds"] if weights.is_file() else {}
    return seconds.get(path.stem) or 5 * max(1, (app / path).read_text(encoding="utf8").count("\ndef test_"))


def browser_shards(files: list[Path], count: int, app: Path = APP) -> list[list[Path]]:
    if not 1 <= count <= len(files) or len(set(files)) != len(files):
        raise ValueError("invalid browser partition")
    # Whole modules share the same Playwright site.
    weights = {path: browser_seconds(path, app) for path in files}
    loads = [0] * count
    parts = [[] for _ in loads]
    for path in sorted(files, key=lambda p: (-weights[p], p.as_posix())):
        least = loads.index(min(loads))
        parts[least].append(path)
        loads[least] += weights[path]
    return [sorted(part) for part in parts]


def pytest_xdist_make_scheduler(config, log):
    """Keep file fixtures together, but never run the item that killed a worker again."""
    if config.getvalue("dist") != "loadfile":
        return None
    from xdist.scheduler.loadfile import LoadFileScheduling

    class BrowserFiles(LoadFileScheduling):
        def remove_node(self, node):
            # xdist 3.8's loadfile scheduler returns the first unfinished item
            # as a crash *and* puts it back in the queue. The controller already
            # records that error. Only the subsequent items still need a worker.
            crashed = None
            for scope, items in self.assigned_work.pop(node).items():
                pending = [name for name, complete in items.items() if not complete]
                if pending and crashed is None:
                    crashed = pending.pop(0)
                if pending:
                    self.workqueue[scope] = dict.fromkeys(pending, False)
            if crashed is not None:
                self.schedule()
            return crashed

    return BrowserFiles(config, log)


def run_suite(suite: str, *, junit: Path | None = None, workers: int = 2,
              list_only: bool = False, shard: str = "") -> int:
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
    if suite == "postgres":
        if not env.get("TEST_POSTGRES_URL"):
            raise ValueError("postgres suite requires an explicit synthetic TEST_POSTGRES_URL")
        env["PUBLIC_DATABASE_URL"] = env["TEST_POSTGRES_URL"]
    else:
        env.pop("TEST_POSTGRES_URL", None)
        env.pop("PUBLIC_DATABASE_URL", None)
        env.pop("SNOW_DRILL_PG_BIN", None)
    if suite == "browser":
        env.update(RUN_PUBLIC_E2E="1", PROJECT_SNOW_PLAYWRIGHT_CHANNEL="chrome")
    args = [sys.executable, "-m", "pytest", "-q", "--durations=10", "-m", "not runtime_data"]
    if workers > 1 and suite != "postgres":
        distribution = "worksteal" if suite == "portable" else "loadfile"
        args.extend(["-n", str(workers), "--dist", distribution])
        if suite == "browser":
            args.extend(["-p", "scripts.ci_suites"])
    if junit:
        args.append("--junitxml=" + str(junit.resolve()))
    return subprocess.run([*args, *(str(path) for path in files)], cwd=APP, env=env).returncode


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("suite", choices=SUITES)
    parser.add_argument("--junit", type=Path)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--shard", default="", help="1-based browser shard, for example 1/5")
    args = parser.parse_args()
    return run_suite(args.suite, junit=args.junit, list_only=args.list, workers=args.workers, shard=args.shard)


if __name__ == "__main__":
    raise SystemExit(main())
