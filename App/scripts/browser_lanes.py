"""Run the browser tests in parallel processes, on Chrome or on the old engines the apps still meet.

Run from App, in an isolated checkout with synthetic fixtures (scripts/prepare_ci_runtime.py):

    python scripts/browser_lanes.py --freeze                           every browser test, Chrome
    python scripts/browser_lanes.py --engine chromium91 --engine webkit    the committed replay list
    python scripts/browser_lanes.py tests/browser/test_groups.py -k quote   part of it, any engine
    python scripts/browser_lanes.py --failed runtime/browser-lanes/<run>    only what failed there

Each lane is a separate, serial pytest process with its own site, database and browser, so the
JUnit report still records the engine that really ran. Work is cut into parts of similar length by
the seconds in tests/browser/lanes.json. Nothing is retried: a flaky test shows. A test that hangs
is reported alone, and the rest of its part goes on in a new process.
--freeze runs in a copy of the present files, so the work can go on while the tests run.
The old engines are never downloaded; --engines-root (or SNOW_TEST_ENGINES) names the directory
with wv91/ (Chromium 91 and its Playwright driver) and wk210/ (Playwright's WebKit).
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET

if __package__:
    from .ci_suites import APP, browser_seconds, discover
else:
    from ci_suites import APP, browser_seconds, discover

LANES = APP / "tests/browser/lanes.json"
# Python, the site and the browser need about 15 seconds before the first test of a part.
PART_SECONDS = 150
# A lane keeps about two processors busy. More lanes than this only make every test slower.
DEFAULT_LANES = max(1, min(5, (os.cpu_count() or 2) // 2))
OUTCOMES = {"PASSED": "passed", "XFAIL": "passed", "XPASS": "passed", "SKIPPED": "skipped", "FAILED": "failure", "ERROR": "error"}
STARTED = re.compile(r"^(\S+\.py::.+?)(?: (" + "|".join(OUTCOMES) + r")\b.*| Timeout \(.*| )?$", re.M)


def functions(path: Path) -> list[str]:
    """Test functions in file order, without importing the module."""
    return [node.name for node in ast.parse(path.read_text(encoding="utf8")).body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")]


def part_seconds(total: float, lanes: int) -> float:
    """Whole rounds for every lane: long parts, because each starts anew, but two rounds to even out a wrong guess."""
    share = total / lanes
    rounds = max(2 if share > 60 else 1, -(-int(share) // PART_SECONDS))
    return max(20, share / rounds)


def split(files: list[Path], lanes: int, app: Path = APP) -> list[tuple[float, list[str]]]:
    """Cut long modules between their test functions, then pack everything into parts of similar length."""
    units, size = [], part_seconds(sum(browser_seconds(path, app) for path in files), lanes)
    for path in files:
        seconds, name = browser_seconds(path, app), path.as_posix()
        tests = functions(app / path)
        pieces = min(len(tests), -(-int(seconds) // int(size)))
        if pieces < 2:
            units.append((seconds, [name]))
            continue
        for index in range(pieces):
            chunk = tests[index * len(tests) // pieces:(index + 1) * len(tests) // pieces]
            units.append((seconds * len(chunk) / len(tests), [f"{name}::{test}" for test in chunk]))
    return pack(units, size)


def pack(units: list[tuple[float, list[str]]], size: float) -> list[tuple[float, list[str]]]:
    count = max(1, round(sum(seconds for seconds, _ in units) / size))
    loads, parts = [0.0] * count, [[] for _ in range(count)]
    for seconds, tests in sorted(units, key=lambda unit: (-unit[0], unit[1])):
        least = loads.index(min(loads))
        loads[least] += seconds
        parts[least].extend(tests)
    return sorted(((load, part) for load, part in zip(loads, parts) if part), key=lambda part: -part[0])


def replay_parts(targets: list[str], lanes: int, app: Path = APP) -> list[tuple[float, list[str]]]:
    """A replay target is a module or one test in it. Weigh a single test as its share of the module."""
    grouped: dict[str, list[str]] = {}
    for target in targets:
        module, _, test = target.partition("::")
        if not (app / module).is_file() or (test and test.split("[")[0] not in functions(app / module)):
            raise ValueError("replay target does not exist: " + target)
        grouped.setdefault(module, []).append(target)
    units = []
    for module, tests in grouped.items():
        seconds = browser_seconds(Path(module), app)
        share = seconds / max(1, len(functions(app / module)))
        units.append((seconds, [module]) if module in tests else (share * len(tests), tests))
    return pack(units, part_seconds(sum(seconds for seconds, _ in units), lanes))


def engine_environment(name: str, root: Path | None) -> tuple[dict[str, str | None], list[str]]:
    """The variables and pytest options that make one lane use this engine, or raise FileNotFoundError."""
    if name == "chrome":
        return {"PROJECT_SNOW_PLAYWRIGHT_CHANNEL": "chrome", "PROJECT_SNOW_TEST_CHROMIUM_91": None}, []
    engine = json.loads(LANES.read_text(encoding="utf8"))["engines"][name]
    options = ["-p", "scripts.browser_engine_pytest", "--snow-browser=" + engine["browser"],
               "--snow-browser-version=" + engine["version"]]
    if root is None:
        raise FileNotFoundError(f"{name}: provide --engines-root or SNOW_TEST_ENGINES")
    paths = {key: root / value for key, value in engine["paths"].items()}
    for path in paths.values():
        if not path.exists():
            raise FileNotFoundError(f"{name}: missing {path}")
    env = {key: str(path) for key, path in paths.items()}
    if "PYTHONPATH" in env and os.getenv("PYTHONPATH"):
        env["PYTHONPATH"] += os.pathsep + os.environ["PYTHONPATH"]
    return {"PROJECT_SNOW_PLAYWRIGHT_CHANNEL": None, "PROJECT_SNOW_TEST_CHROMIUM_91": None, **env}, options


def child_environment(changes: dict[str, str | None]) -> dict[str, str]:
    env = {**os.environ, "RUN_PUBLIC_E2E": "1", "PYTHONUTF8": "1"}
    for key in ("PUBLIC_DATABASE_URL", "TEST_POSTGRES_URL", "SNOW_DRILL_PG_BIN"):
        env.pop(key, None)
    for key, value in changes.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def report(path: Path) -> list[dict]:
    """The test cases in one lane's JUnit file. A lane that died leaves none."""
    if not path.is_file():
        return []
    rows = []
    for case in ET.parse(path).getroot().iter("testcase"):
        state = next((kind for kind in ("failure", "error", "skipped") if case.find(kind) is not None), "passed")
        # "tests.test_logic.SomeTests" is a class in a module. A module that did not load has only a name.
        where, name = (case.get("classname") or case.get("name", "")).split("."), case.get("name", "")
        last = max((i for i, part in enumerate(where) if part.startswith("test_")), default=len(where) - 1)
        file = "/".join(where[:last + 1]) + ".py"
        test = "::".join([file, *where[last + 1:], name]) if case.get("classname") else file
        rows.append({"id": test, "module": file, "seconds": float(case.get("time") or 0), "state": state})
    return rows


def interrupted(log: str) -> list[dict]:
    """The last test can print PASSED just before its teardown kills the process."""
    seen = {test: OUTCOMES.get(outcome, "") for test, outcome in STARTED.findall(log)}
    open_ones = [test for test, state in seen.items() if not state]
    if seen and not open_ones:
        last = next(reversed(seen))
        if seen[last] in ("passed", "skipped"):
            seen[last] = "error"
    return [{"id": test, "module": test.split("::")[0], "seconds": 0, "state": state or "error", "interrupted": True}
            for test, state in seen.items() if state or test == open_ones[-1]]


def run_part(name: str, tests: list[str], output: Path, env: dict[str, str], options: list[str]) -> list[dict]:
    cases: list[dict] = []
    for attempt in range(1 + len(tests) * 50):
        junit, log = (output / f"{name}{f'-after-{attempt}' if attempt else ''}{kind}" for kind in (".xml", ".log"))
        command = [sys.executable, "-m", "pytest", "--tb=short", "-p", "no:cacheprovider", *options]
        with log.open("w", encoding="utf8") as stream:
            code = subprocess.run([*command, "-v", f"--junitxml={junit}", *tests], cwd=APP, env=env,
                                  stdout=stream, stderr=subprocess.STDOUT).returncode
        found = report(junit)
        cases += found
        if junit.is_file():
            if code not in (0, 5) and not any(case["state"] in ("failure", "error") for case in found):
                cases.append({"id": tests[0], "module": tests[0].split("::")[0], "seconds": 0, "state": "error"})
            break
        # The process died, most likely in a test that hung (faulthandler_timeout). The others still count.
        done = interrupted(log.read_text(encoding="utf8", errors="replace"))
        if not done:
            cases += [{"id": test, "module": test.split("::")[0], "seconds": 0, "state": "error"} for test in tests]
            break
        cases += done
        listed = subprocess.run([*command, "--collect-only", "-q", *tests], cwd=APP, env=env, capture_output=True,
                                encoding="utf8", errors="replace").stdout.splitlines()
        seen = {case["id"] for case in cases}
        tests = [line for line in listed if ".py::" in line and line not in seen]
        if not tests:
            break
    return cases


def run(parts, lanes: int, output: Path, env: dict[str, str], options: list[str], label: str) -> list[dict]:
    waiting: queue.SimpleQueue = queue.SimpleQueue()
    for number, part in enumerate(parts, 1):
        waiting.put((number, part[1]))
    rows, lock = [], threading.Lock()
    broken = []

    def lane():
        while True:
            try:
                number, tests = waiting.get_nowait()
            except queue.Empty:
                return
            name, start = f"{label}-{number:02d}", time.monotonic()
            try:
                cases = run_part(name, tests, output, env, options)
            except Exception as exc:
                # join() alone cannot surface failed subprocess launches or invalid reports.
                with lock:
                    broken.append((name, type(exc).__name__))
                continue
            failed = [case for case in cases if case["state"] in ("failure", "error")]
            with lock:
                rows.extend(cases)
                print(f"  {name}  {time.monotonic() - start:5.0f}s  {len(cases):3d} tests"
                      + (f"  {len(failed)} FAILED  {output / (name + '.log')}" if failed else ""), flush=True)

    threads = [threading.Thread(target=lane) for _ in range(min(lanes, len(parts)))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if broken:
        raise RuntimeError(f"Browser lanes could not complete: {sorted(broken)}")
    return rows


def evidence(rows: list[dict], output: Path, label: str) -> dict:
    """One JUnit file and the browser properties every lane recorded for itself."""
    root, seen = ET.Element("testsuites", name=label), set()
    for path in sorted(output.glob(label + "-*.xml")):
        for suite in ET.parse(path).getroot().iter("testsuite"):
            root.append(suite)
            observed = tuple(sorted((p.get("name"), p.get("value")) for p in suite.iter("property")
                                    if p.get("name", "").startswith("snow.browser.")))
            if observed:
                seen.add(observed)
    # Restore interrupted rows in JUnit too, without copying console output.
    interrupted_rows = [row for row in rows if row.get("interrupted")]
    if interrupted_rows:
        recovered = ET.SubElement(root, "testsuite", name=f"{label}-interrupted", tests=str(len(interrupted_rows)),
                                  errors=str(sum(row["state"] == "error" for row in interrupted_rows)),
                                  failures=str(sum(row["state"] == "failure" for row in interrupted_rows)),
                                  skipped=str(sum(row["state"] == "skipped" for row in interrupted_rows)))
        for row in interrupted_rows:
            module, _, test = row["id"].partition("::")
            case = ET.SubElement(recovered, "testcase", classname=module.removesuffix(".py").replace("/", "."),
                                 name=test, time="0")
            if row["state"] != "passed":
                ET.SubElement(case, row["state"], message="Worker ended before its JUnit report was written")
    ET.ElementTree(root).write(output / (label + ".xml"), encoding="utf-8", xml_declaration=True)
    if len(seen) > 1:
        raise RuntimeError(f"{label}: the lanes did not run the same browser: {seen}")
    counts = {state: sum(row["state"] == state for row in rows) for state in ("passed", "failure", "error", "skipped")}
    return {"tests": len(rows), **counts, "observed": dict(next(iter(seen), ()))}


def record_seconds(rows: list[dict], path: Path = LANES) -> None:
    """Refresh the committed module weights from a complete Chrome run. A failure says nothing about the time."""
    data = json.loads(path.read_text(encoding="utf8"))
    totals: dict[str, float] = {}
    failed = {Path(row["module"]).stem for row in rows if row["state"] in ("failure", "error")}
    for row in rows:
        totals[Path(row["module"]).stem] = totals.get(Path(row["module"]).stem, 0) + row["seconds"]
    data["seconds"] = {name: data["seconds"].get(name) or max(1, round(value)) if name in failed else max(1, round(value))
                       for name, value in sorted(totals.items())}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8", newline="\n")


def freeze(target: Path) -> Path:
    """Copy tracked and new files with the same commit behind them, then prepare the synthetic runtime there."""
    def git(*command, cwd=APP) -> str:
        return subprocess.run(["git", *command], cwd=cwd, check=True, capture_output=True, encoding="utf8").stdout
    source = Path(git("rev-parse", "--show-toplevel").strip())
    git("clone", "--quiet", "--shared", "--no-checkout", str(source), str(target))
    names = git("ls-files", "-co", "--exclude-standard", "-z", cwd=source).split("\0")
    for name in filter(None, names):
        if (source / name).is_file():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / name, target / name)
    git("reset", "--quiet", cwd=target)
    copy = target / APP.relative_to(source)
    subprocess.run([sys.executable, "scripts/prepare_ci_runtime.py"], cwd=copy, check=True, stdout=subprocess.DEVNULL)
    return copy


def run_frozen(script: str, output: Path, *more: str, bring_back: Path | None = None) -> int:
    """Give this command once more, to a copy of the present files, and remove the copy afterwards."""
    # A short path outside the project: Windows still limits the length of a file name.
    tree = Path(tempfile.mkdtemp(prefix="snow-tree-")) / "t"
    try:
        copy = freeze(tree)
        given = [part for part in sys.argv[1:] if part != "--freeze"]
        code = subprocess.run([sys.executable, str(copy / script), *given, "--output", str(output), *more]).returncode
        if bring_back:
            shutil.copy2(copy / bring_back.relative_to(APP), bring_back)
        return code
    finally:
        shutil.rmtree(tree.parent, onexc=lambda remove, name, _: (os.chmod(name, 0o700), remove(name)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    parser.add_argument("targets", nargs="*", help="modules or test ids; default: all (Chrome) or the replay list")
    parser.add_argument("--engine", action="append", choices=("chrome", "chromium91", "webkit"))
    parser.add_argument("--lanes", type=int, default=DEFAULT_LANES)
    parser.add_argument("--engines-root", type=Path, default=os.getenv("SNOW_TEST_ENGINES"))
    parser.add_argument("--output", type=Path, help="default: runtime/browser-lanes/<time>")
    parser.add_argument("--failed", type=Path, help="rerun the failures of this earlier output directory")
    parser.add_argument("--record", action="store_true", help="after a full Chrome run, store the new module seconds")
    parser.add_argument("--freeze", action="store_true", help="run in a copy of the present files, removed afterwards")
    parser.add_argument("-k", default="", help="pytest name filter")
    args = parser.parse_args()
    engines = args.engine or ["chrome"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = (args.output or APP / "runtime/browser-lanes" / stamp).resolve()
    if args.freeze:
        return run_frozen("scripts/browser_lanes.py", output, bring_back=LANES if args.record else None)
    output.mkdir(parents=True, exist_ok=False)
    everything = not args.targets and not args.k and not args.failed
    summary, code = {}, 0
    for engine in engines:
        start = time.monotonic()
        try:
            changes, options = engine_environment(engine, Path(args.engines_root) if args.engines_root else None)
        except FileNotFoundError as error:
            print(error, flush=True)
            summary[engine], code = {"environment": str(error)}, code or 2
            continue
        targets = list(args.targets)
        if args.failed:
            earlier = json.loads((args.failed / "summary.json").read_text(encoding="utf8"))
            targets = earlier["engines"].get(engine, {}).get("failed", [])
            if not targets:
                continue
        if targets:
            parts = replay_parts([Path(target.partition("::")[0]).as_posix() + "".join(target.partition("::")[1:])
                                  for target in targets], args.lanes)
        elif engine == "chrome":
            parts = split(discover()["browser"], args.lanes)
        else:
            data = json.loads(LANES.read_text(encoding="utf8"))
            parts = replay_parts(data["replay"] + data["engines"][engine]["also"], args.lanes)
        options = [*options, "-m", "not runtime_data", *(["-k", args.k] if args.k else [])]
        print(f"{engine}: {len(parts)} parts on {min(args.lanes, len(parts))} lanes, "
              f"about {sum(part[0] for part in parts) / 60:.0f} min of work", flush=True)
        rows = run(parts, args.lanes, output, child_environment(changes), options, engine)
        result = evidence(rows, output, engine)
        failed = sorted({row["id"] for row in rows if row["state"] in ("failure", "error")})
        summary[engine] = {**result, "seconds": round(time.monotonic() - start), "failed": failed}
        if failed or not result["passed"]:
            code = 1
        for test in failed:
            print("  FAILED", test)
        slowest = sorted(rows, key=lambda row: -row["seconds"])[:8]
        print(f"{engine}: {result['passed']} passed, {len(failed)} failed, {result['skipped']} skipped "
              f"in {summary[engine]['seconds']} s\n" + "\n".join(f"  {r['seconds']:5.1f}s {r['id']}" for r in slowest), flush=True)
        if args.record and engine == "chrome" and everything:
            record_seconds(rows)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=APP, text=True, capture_output=True).stdout.strip()
    clean = not subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=APP, text=True,
                               capture_output=True).stdout.strip()
    (output / "summary.json").write_text(json.dumps({"sha": sha, "clean": clean, "engines": summary},
                                                    ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print("Report:", output)
    return code


if __name__ == "__main__":
    if shutil.which("git") is None:
        raise SystemExit("git is required")
    raise SystemExit(main())
