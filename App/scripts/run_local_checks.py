"""Run CI's synthetic suites locally without installing tools or contacting services.

Example: python scripts/run_local_checks.py --tier full --freeze --postgres-bin <pgsql/bin> --engines-root <dir>
Run in an isolated checkout. Outputs a JUnit index, per-suite JUnit, a log per check and a short report.

Checks that do not depend on each other run side by side, each in its own process. The browser tests
come last and take every lane: Chrome, then the old engines of the apps when --engines-root names them.
--freeze checks a copy of the present files, so the work can go on meanwhile.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from importlib.util import find_spec
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET

from browser_lanes import DEFAULT_LANES, run_frozen
from ci_suites import APP, run_suite
from classify_changes import classify, changed_files, suites_for
from prepare_ci_runtime import prepare

ROOT = APP.parent
LEGACY = "625df63f40d3622864f43323cd0fa9e6f72aff9a"
# How many lanes a check keeps busy (one, if it is not named here). The longest start first.
WIDTH = {"portable": 3, "contracts": 2}
FIRST = ("portable", "postgres", "contracts", "desktop", "data")


def working_files(base: str) -> list[str]:
    committed = changed_files(base, "HEAD", ROOT)
    # Without the option Git writes one line about CRLF per changed file into every log.
    current = subprocess.check_output(["git", "-c", "core.safecrlf=false", "diff", "--name-only", "--no-renames", "-z", "HEAD"], cwd=ROOT)
    new = subprocess.check_output(["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=ROOT)
    return [*committed, *(p.decode("utf8") for p in (current + new).split(b"\0") if p)]


def check_fixtures(directory: Path) -> None:
    expected = prepare(app_root=directory, registry_path=APP / "backend/snow_app/mvp_character_registry.json")
    if (APP / "runtime/manifest.json").exists():
        raise ValueError("use an isolated checkout with synthetic data only")
    for name in expected.values():
        path = Path(name)
        existing = APP / path.relative_to(directory)
        if existing.exists() and existing.read_text(encoding="utf8") != path.read_text(encoding="utf8"):
            raise ValueError("existing fixture differs from the generated synthetic fixture: " + existing.name)
    prepare()


def command(args: list[str], cwd: Path = APP) -> int:
    return subprocess.run(args, cwd=cwd).returncode


@contextmanager
def temporary_postgres(bin_path: Path, port: int):
    runtime = APP / "runtime"
    runtime.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="local-ci-pg-", dir=runtime) as directory:
        helper = [sys.executable, str(APP / "scripts/group_local_postgres.py")]
        options = ["--tool-root", str(bin_path.resolve().parent), "--data-root", directory, "--port", str(port)]
        settings = dict(TEST_POSTGRES_URL=f"postgresql+psycopg://snow_group_test@127.0.0.1:{port}/postgres",
                        TEST_OLD_APP_REF="502ec99412bef843c37e4b31a53df8fa9faeb33c",
                        TEST_PREVIOUS_APP_REF="b6f2e4088590eede60085cbed43258a4233d3ae2",
                        SNOW_DRILL_PG_BIN=str(bin_path.resolve()))
        previous = {key: os.environ.get(key) for key in settings}
        subprocess.run([*helper, "start", *options], check=True)
        try:
            os.environ.update(settings)
            yield
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            subprocess.run([*helper, "stop", *options], check=True)


def legacy_reader(directory: Path) -> Path:
    archive = subprocess.check_output(["git", "archive", LEGACY, "App/backend"], cwd=ROOT)
    directory.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        source.extractall(directory, filter="data")
    return directory / "App"


def ios_contracts() -> int:
    if any(find_spec(name) is None for name in ("openstep_parser", "tree_sitter", "tree_sitter_swift")):
        raise FileNotFoundError(
            "iOS project checks: install dependencies with pip install --require-hashes -r requirements-ios-test.txt"
        )
    return command([sys.executable, "-B", "ios/Tools/check_project.py"]) or command(
        [sys.executable, "-B", "ios/Tests/line_contract.py"]
    )


def frontend_tests() -> int:
    node = shutil.which("node")
    if not node:
        raise FileNotFoundError("node")
    code = 0
    for entry in ("public_frontend/app.js", "public_frontend/dialogue-context.js"):
        code = command([node, "--check", entry]) or code
    for folder in ("tests", "mobile/tests", "ios/Tests", "public_frontend_src/tests"):
        files = sorted((APP / folder).glob("*.test.mjs"))
        if not files:
            raise ValueError(f"empty frontend test directory: {folder}")
        cwd = APP / "public_frontend_src" if folder == "public_frontend_src/tests" else APP
        code = command([node, "--test", *(str(path) for path in files)], cwd) or code
    return code


def frontend_build(directory: Path, dependencies: Path | None) -> int:
    source = APP / "public_frontend_src"
    modules = dependencies or source / "node_modules"
    if not modules.is_dir():
        raise FileNotFoundError("frontend typecheck/build: provide --frontend-modules matching package-lock.json")
    lock = json.loads((source / "package-lock.json").read_text(encoding="utf8"))
    if json.loads((modules.parent / "package-lock.json").read_text(encoding="utf8")) != lock:
        raise ValueError("frontend dependency lock does not match this checkout")
    clone = directory / "public_frontend_src"
    shutil.copytree(source, clone, ignore=shutil.ignore_patterns("node_modules"))
    shutil.copytree(modules, clone / "node_modules")
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise FileNotFoundError("npm")
    if command([npm, "run", "check"], clone) or command([npm, "run", "build"], clone):
        return 1
    generated = directory / "public_frontend/modules/runtime.js"
    expected = APP / "public_frontend/modules/runtime.js"
    return int(generated.read_text(encoding="utf8") != expected.read_text(encoding="utf8"))


def desktop_tests(electron: Path | None, directory: Path) -> int:
    client = APP / "client"
    modules = client / "node_modules"
    if not modules.is_dir() and electron:
        # Use the installed npm tree associated with the explicitly selected Electron binary.
        modules = electron.resolve().parents[2]
    if not (modules / "app-builder-lib").is_dir():
        raise FileNotFoundError("desktop tests: provide an Electron installation with the locked builder dependencies")
    fixture = directory / "desktop"
    shutil.copytree(client, fixture, ignore=shutil.ignore_patterns("node_modules", "dist", "generated"))
    source = modules.parent
    for relative in ("package-lock.json", "tools/node-gyp-tar/index.cjs", "tools/node-gyp-tar/package.json"):
        if (source / relative).read_text(encoding="utf8") != (fixture / relative).read_text(encoding="utf8"):
            raise ValueError(f"cached desktop dependency input differs: {relative}")
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise FileNotFoundError("npm")
    env = {**os.environ, "NODE_PATH": str(modules.resolve()), "npm_config_offline": "true"}
    for args in ([npm, "test"], ["node", "--test", "mac/*.test.cjs"]):
        result = subprocess.run(args, cwd=fixture, env=env)
        if result.returncode:
            return result.returncode
    return 0


def desktop_smoke(electron: Path | None) -> int:
    client = APP / "client"
    binary = electron or client / "node_modules/electron/dist" / ("electron.exe" if os.name == "nt" else "electron")
    if not binary.is_file():
        raise FileNotFoundError("desktop brand smoke: provide --electron pointing to the pinned binary")
    expected = json.loads((client / "package.json").read_text(encoding="utf8"))["devDependencies"]["electron"]
    if (binary.parent / "version").read_text(encoding="utf8").strip() != expected:
        raise ValueError("Electron binary version does not match client/package.json")
    return command([str(binary.resolve()), "brand-smoke.js"], client)


def browser_checks(args, output: Path) -> list[tuple[str, str, float, str]]:
    """Chrome runs everything. The old engines repeat what depends on the engine (tests/browser/lanes.json)."""
    engines = ("chrome", "chromium91", "webkit") if args.engines_root else ("chrome",)
    options = [part for engine in engines for part in ("--engine", engine)]
    if args.engines_root:
        options += ["--engines-root", str(args.engines_root)]
    command([sys.executable, "scripts/browser_lanes.py", "--lanes", str(args.lanes), "--output", str(output / "browser"), *options])
    results = json.loads((output / "browser/summary.json").read_text(encoding="utf8"))["engines"]
    rows = []
    for engine, result in results.items():
        if "environment" in result:
            rows.append(("browser " + engine, "environment", 0, result["environment"]))
            continue
        broken = result["failed"]
        detail = f"{result['passed']} 项通过" + (f"，{len(broken)} 项失败：" + "、".join(broken[:5]) if broken else "")
        rows.append(("browser " + engine, "failed" if broken or not result["passed"] else "passed", result["seconds"], detail))
    if not args.engines_root and args.tier == "full":
        rows.append(("browser chromium91 / webkit", "environment", 0, "缺少旧版浏览器目录，请用 --engines-root 或 SNOW_TEST_ENGINES 指定"))
    return rows


def counted(report: Path) -> str:
    """What a pytest report says in one line: how many tests passed, and which ones did not."""
    if not report.is_file():
        return "没有写出测试结果，原因在日志末尾"
    passed, skipped, broken = 0, 0, []
    for case in ET.parse(report).getroot().iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            broken.append(f"{(case.get('classname') or '').split('.')[-1]}::{case.get('name')}")
        elif case.find("skipped") is not None:
            skipped += 1
        else:
            passed += 1
    return f"{passed} 项通过" + (f"，{skipped} 项跳过" if skipped else "") + (
        f"，{len(broken)} 项失败：" + "、".join(broken[:5]) + ("……" if len(broken) > 5 else "") if broken else "")


def run_check(name: str, args, output: Path, scratch: Path) -> list[tuple[str, str, float, str]]:
    """One check in this process: its name, result, seconds and what there is to say about it."""
    start, detail = time.monotonic(), ""
    try:
        if name == "browser":
            return browser_checks(args, output)
        if name == "postgres":
            binary = args.postgres_bin or (Path(p).parent if (p := shutil.which("pg_ctl")) else None)
            if binary is None:
                raise FileNotFoundError("PostgreSQL tools: provide --postgres-bin")
            with temporary_postgres(binary, args.postgres_port):
                code = run_suite(name, junit=output / (name + ".xml"), workers=args.workers)
            detail = counted(output / (name + ".xml"))
        elif name == "frontend":
            code = frontend_tests()
        elif name == "ios":
            code = ios_contracts()
        elif name == "frontend-build":
            code = frontend_build(scratch / "build", args.frontend_modules)
        elif name == "desktop-brand":
            code = desktop_smoke(args.electron)
        elif name == "desktop":
            code = desktop_tests(args.electron, scratch)
        elif name == "first-screen":
            code = command([sys.executable, "scripts/measure_first_screen.py"])
        else:
            if name == "data":
                os.environ["SNOW_141_LEGACY_APP"] = str(legacy_reader(scratch / "legacy"))
            code = run_suite(name, junit=output / (name + ".xml"), workers=args.workers)
            detail = counted(output / (name + ".xml"))
            if name == "contracts":
                code = command([sys.executable, "scripts/validate_shared_design.py"]) or code
        status = "passed" if code == 0 else "failed"
    except FileNotFoundError as error:
        detail, status = str(error), "environment"
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        detail, status = str(error), "failed"
    rows = [(name, status, round(time.monotonic() - start, 1), detail)]
    if name == "contracts":
        if not (os.getenv("SNOW_TEST_CADDY_BIN") or shutil.which("caddy")):
            rows.append(("caddy", "environment", 0, "缺少本机网关测试工具，请设置 SNOW_TEST_CADDY_BIN 或将 caddy 加入 PATH"))
        if not shutil.which("jq") and not (Path(tempfile.gettempdir()) / "jq-windows-amd64.exe").is_file():
            rows.append(("jq", "environment", 0, "缺少 jq，动态的过期探测检查没有运行"))
    return rows


def side_by_side(selected: list[str], args, base: str, output: Path) -> dict[str, list[tuple[str, str, float, str]]]:
    """Give every check its own process, log and report directory, as many at once as the lanes allow."""
    given = {"--postgres-bin": args.postgres_bin, "--frontend-modules": args.frontend_modules,
             "--electron": args.electron, "--engines-root": args.engines_root}
    options = [part for key, value in given.items() if value for part in (key, str(Path(value).resolve()))]
    waiting = sorted(selected, key=lambda name: (name == "browser", FIRST.index(name) if name in FIRST else len(FIRST)))
    running, results = {}, {}
    while waiting or running:
        for name in list(waiting):
            width = args.lanes if name == "browser" else min(args.lanes, WIDTH.get(name, 1))
            if sum(row[1] for row in running.values()) + width > args.lanes:
                continue
            waiting.remove(name)
            log = (output / (name + ".log")).open("w", encoding="utf8")
            running[name] = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--tier", args.tier, "--base", base, "--only", name,
                 "--output", str(output / name), "--workers", str(width), "--lanes", str(args.lanes),
                 "--postgres-port", str(args.postgres_port), *options],
                cwd=APP, stdout=log, stderr=subprocess.STDOUT), width, log
        time.sleep(.2)
        for name, (process, _, log) in list(running.items()):
            if process.poll() is None:
                continue
            log.close()
            del running[name]
            results[name] = read_rows(output / name / "junit.xml") or [(name, "failed", 0, "没有写出结果")]
            for title, status, seconds, detail in results[name]:
                print(f"  {title}: {status}, {seconds:.0f} s" + (f"  {detail}" if detail else "")
                      + (f"  {output / (name + '.log')}" if status == "failed" else ""), flush=True)
    return results


def read_rows(path: Path) -> list[tuple[str, str, float, str]]:
    if not path.is_file():
        return []
    rows = []
    for case in ET.parse(path).getroot().iter("testcase"):
        problem = next((tag for tag in ("failure", "skipped") if case.find(tag) is not None), None)
        note = case.find(problem).get("message", "") if problem else case.get("detail", "")
        rows.append((case.get("name"), {"failure": "failed", "skipped": "environment", None: "passed"}[problem],
                     float(case.get("time")), "" if note == "failed" else note))
    return rows


def write_report(rows: list[tuple[str, str, float, str]], output: Path, scoped: bool) -> int:
    root = ET.Element("testsuite", name="local-ci-recheck" if scoped else "local-ci")
    for name, status, seconds, detail in rows:
        case = ET.SubElement(root, "testcase", name=name, time=f"{seconds:.2f}")
        if status != "passed":
            ET.SubElement(case, "skipped" if status == "environment" else "failure", message=detail or status)
        elif detail:
            case.set("detail", detail)
    counts = {key: sum(row[1] == key for row in rows) for key in ("failed", "environment")}
    root.attrib.update(tests=str(len(rows)), failures=str(counts["failed"]), skipped=str(counts["environment"]))
    ET.ElementTree(root).write(output / "junit.xml", encoding="utf-8", xml_declaration=True)
    lines = ["# 本机定向补跑" if scoped else "# 本机合成检查", "", "| 项目 | 结果 | 秒 | 说明 |", "| --- | --- | ---: | --- |"]
    for name, status, seconds, detail in rows:
        lines.append(f"| {name} | {'跳过（环境）' if status == 'environment' else status} | {seconds} | {detail} |")
    lines += ["", "GitHub 托管的依赖安全审计、真实隔离 Squid、镜像、发布和部署健康任务需在 CI 验证。"]
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    return 1 if counts["failed"] else 2 if counts["environment"] else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    parser.add_argument("--tier", choices=("pr", "full"), required=True)
    parser.add_argument("--base", help="PR base (default: merge base of HEAD and origin/main, or HEAD)")
    parser.add_argument("--output", type=Path, help="new output directory; defaults to a temporary directory")
    parser.add_argument("--postgres-bin", type=Path, default=os.getenv("SNOW_TEST_POSTGRES_BIN"))
    parser.add_argument("--postgres-port", type=int, default=8878)
    parser.add_argument("--frontend-modules", type=Path, default=os.getenv("SNOW_TEST_FRONTEND_MODULES"))
    parser.add_argument("--electron", type=Path, default=os.getenv("SNOW_TEST_ELECTRON"))
    parser.add_argument("--engines-root", type=Path, default=os.getenv("SNOW_TEST_ENGINES"),
                        help="directory with the old browsers of the apps, see scripts/browser_lanes.py")
    parser.add_argument("--workers", type=int, default=2, help="pytest workers of a single check (--only)")
    parser.add_argument("--lanes", type=int, default=DEFAULT_LANES, help="how much may run at the same time")
    parser.add_argument("--freeze", action="store_true", help="check a copy of the present files, removed afterwards")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--only", nargs="+", help="recheck named checks from this tier; writes a separate scoped report")
    args = parser.parse_args()
    full = args.tier == "full"
    base = args.base
    if not base:
        result = subprocess.run(["git", "merge-base", "HEAD", "origin/main"], cwd=ROOT, text=True, capture_output=True)
        base = result.stdout.strip() if result.returncode == 0 else "HEAD"
    selected = suites_for(classify(working_files(base), force_full=full), full)
    if "portable" in selected:
        selected.append("ios")
    if "frontend" in selected:
        selected.append("frontend-build")
    if "desktop" in selected:
        selected.append("desktop-brand")
    if args.only:
        unknown = set(args.only) - set(selected)
        if unknown:
            parser.error("not selected by this tier: " + ", ".join(sorted(unknown)))
        selected = [name for name in selected if name in args.only]
    print("Selected:", ", ".join(selected) or "(docs only)", flush=True)
    if args.plan:
        return 0
    output = args.output.resolve() if args.output else Path(tempfile.mkdtemp(prefix="snow-ci-report-")) / "report"
    if args.freeze:
        # The copy knows the commits of this checkout, not its remote branches.
        return run_frozen("scripts/run_local_checks.py", output, "--base", base)
    output.mkdir(parents=True, exist_ok=False)
    print("Report:", output, flush=True)
    # Preserve Git policy and credential-helper isolation. The Windows pytest
    # hook restores empty overrides after an environment fixture ends.
    for key in ("PUBLIC_DATABASE_URL", "TEST_POSTGRES_URL", "SNOW_141_LEGACY_APP", "SNOW_SQUID_INTEGRATION"):
        os.environ.pop(key, None)
    os.environ.update(SNOW_LOCAL_CHECKS="1", PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring", PYTHONUTF8="1")
    with tempfile.TemporaryDirectory(prefix="snow-ci-fixtures-") as temp:
        scratch = Path(temp)
        if selected:
            check_fixtures(scratch)
        if len(selected) > 1:
            results = side_by_side(selected, args, base, output)
        else:
            results = {name: run_check(name, args, output, scratch) for name in selected}
    code = write_report([row for name in selected for row in results[name]], output, bool(args.only))
    print(output / "summary.md")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
