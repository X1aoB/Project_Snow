"""Run CI's synthetic suites locally without installing tools or contacting services.

Example: python scripts/run_local_checks.py --tier full --postgres-bin <pgsql/bin>
Run in an isolated checkout. Outputs a JUnit index, per-suite JUnit and a short report.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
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

from ci_suites import APP, run_suite
from classify_changes import classify, changed_files, suites_for
from prepare_ci_runtime import prepare

ROOT = APP.parent
LEGACY = "625df63f40d3622864f43323cd0fa9e6f72aff9a"


def working_files(base: str) -> list[str]:
    committed = changed_files(base, "HEAD", ROOT)
    current = subprocess.check_output(["git", "diff", "--name-only", "--no-renames", "-z", "HEAD"], cwd=ROOT)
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
        subprocess.run([*helper, "start", *options], check=True)
        os.environ.update(TEST_POSTGRES_URL=f"postgresql+psycopg://snow_group_test@127.0.0.1:{port}/postgres",
                          TEST_OLD_APP_REF="502ec99412bef843c37e4b31a53df8fa9faeb33c",
                          TEST_PREVIOUS_APP_REF="b6f2e4088590eede60085cbed43258a4233d3ae2")
        try:
            yield
        finally:
            subprocess.run([*helper, "stop", *options], check=True)
            os.environ.pop("TEST_POSTGRES_URL", None)


def legacy_reader(directory: Path) -> Path:
    archive = subprocess.check_output(["git", "archive", LEGACY, "App/backend"], cwd=ROOT)
    directory.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        source.extractall(directory, filter="data")
    return directory / "App"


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


def desktop_archive(electron: Path | None, directory: Path) -> int:
    client = APP / "client"
    modules = client / "node_modules"
    if not modules.is_dir() and electron:
        # Use the installed npm tree associated with the explicitly selected Electron binary.
        modules = electron.resolve().parents[2]
    if not (modules / "app-builder-lib").is_dir():
        raise FileNotFoundError("desktop archive: provide an Electron installation with the locked builder dependencies")
    fixture = directory / "desktop-archive"
    shutil.copytree(client, fixture, ignore=shutil.ignore_patterns("node_modules", "dist"))
    source = modules.parent
    for relative in ("package-lock.json", "tools/node-gyp-tar/index.cjs", "tools/node-gyp-tar/package.json"):
        if (source / relative).read_text(encoding="utf8") != (fixture / relative).read_text(encoding="utf8"):
            raise ValueError(f"cached desktop dependency input differs: {relative}")
    env = {**os.environ, "NODE_PATH": str(modules.resolve())}
    return subprocess.run(["node", "--test", "test/desktop-archive.test.cjs"], cwd=fixture, env=env).returncode


def desktop_smoke(electron: Path | None) -> int:
    client = APP / "client"
    binary = electron or client / "node_modules/electron/dist" / ("electron.exe" if os.name == "nt" else "electron")
    if not binary.is_file():
        raise FileNotFoundError("desktop brand smoke: provide --electron pointing to the pinned binary")
    expected = json.loads((client / "package.json").read_text(encoding="utf8"))["devDependencies"]["electron"]
    if (binary.parent / "version").read_text(encoding="utf8").strip() != expected:
        raise ValueError("Electron binary version does not match client/package.json")
    return command([str(binary.resolve()), "brand-smoke.js"], client)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tier", choices=("pr", "full"), required=True)
    parser.add_argument("--base", help="PR base (default: merge base of HEAD and origin/main, or HEAD)")
    parser.add_argument("--output", type=Path, help="new output directory; defaults to a temporary directory")
    parser.add_argument("--postgres-bin", type=Path, default=os.getenv("SNOW_TEST_POSTGRES_BIN"))
    parser.add_argument("--postgres-port", type=int, default=8878)
    parser.add_argument("--frontend-modules", type=Path, default=os.getenv("SNOW_TEST_FRONTEND_MODULES"))
    parser.add_argument("--electron", type=Path, default=os.getenv("SNOW_TEST_ELECTRON"))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--only", nargs="+", help="recheck named checks from this tier; writes a separate scoped report")
    args = parser.parse_args()
    full = args.tier == "full"
    base = args.base
    if not base:
        result = subprocess.run(["git", "merge-base", "HEAD", "origin/main"], cwd=ROOT, text=True, capture_output=True)
        base = result.stdout.strip() if result.returncode == 0 else "HEAD"
    selected = suites_for(classify(working_files(base), force_full=full), full)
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
    output = args.output.resolve() if args.output else Path(tempfile.mkdtemp(prefix="snow-ci-report-"))
    if args.output:
        output.mkdir(parents=True, exist_ok=False)
    print("Report:", output, flush=True)
    # Preserve Git policy and credential-helper isolation. The Windows pytest
    # hook restores empty overrides after an environment fixture ends.
    for key in ("PUBLIC_DATABASE_URL", "TEST_POSTGRES_URL", "SNOW_141_LEGACY_APP", "SNOW_SQUID_INTEGRATION"):
        os.environ.pop(key, None)
    os.environ.update(SNOW_LOCAL_CHECKS="1", PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring", PYTHONUTF8="1")
    rows = []
    root = ET.Element("testsuite", name="local-ci-recheck" if args.only else "local-ci")
    with tempfile.TemporaryDirectory(prefix="snow-ci-fixtures-") as temp:
        scratch = Path(temp)
        if selected:
            check_fixtures(scratch)
        for name in selected:
            start = time.monotonic()
            detail = ""
            try:
                if name == "postgres":
                    binary = args.postgres_bin or (Path(p).parent if (p := shutil.which("pg_ctl")) else None)
                    if binary is None:
                        raise FileNotFoundError("PostgreSQL tools: provide --postgres-bin")
                    with temporary_postgres(binary, args.postgres_port):
                        code = run_suite(name, junit=output / (name + ".xml"), workers=args.workers)
                elif name == "frontend":
                    node = shutil.which("node")
                    if not node:
                        raise FileNotFoundError("node")
                    code = command([node, "--test", *(str(p) for p in sorted((APP / "tests").glob("*.test.mjs")))])
                    source = APP / "public_frontend_src"
                    code = command([node, "--test", *(str(p) for p in sorted((source / "tests").glob("*.test.mjs")))], source) or code
                elif name == "frontend-build":
                    code = frontend_build(scratch / "build", args.frontend_modules)
                elif name == "desktop-brand":
                    code = desktop_smoke(args.electron)
                elif name == "desktop":
                    code = desktop_archive(args.electron, scratch)
                elif name == "first-screen":
                    code = command([sys.executable, "scripts/measure_first_screen.py"])
                else:
                    if name == "data":
                        os.environ["SNOW_141_LEGACY_APP"] = str(legacy_reader(scratch / "legacy"))
                    code = run_suite(name, junit=output / (name + ".xml"), workers=args.workers, include_nightly=full)
                    if name == "contracts":
                        code = command([sys.executable, "scripts/validate_shared_design.py"]) or code
                status = "passed" if code == 0 else "failed"
            except FileNotFoundError as error:
                detail, status = str(error), "environment"
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                detail, status = str(error), "failed"
            elapsed = time.monotonic() - start
            case = ET.SubElement(root, "testcase", name=name, time=f"{elapsed:.2f}")
            if status != "passed":
                ET.SubElement(case, "skipped" if status == "environment" else "failure", message=detail or status)
            rows.append((name, status, round(elapsed, 1), detail))
    if "contracts" in selected and not shutil.which("jq") and not (Path(tempfile.gettempdir()) / "jq-windows-amd64.exe").is_file():
        rows.append(("jq dynamic stale-probe", "environment", 0, "跳过（环境）: jq unavailable"))
        ET.SubElement(ET.SubElement(root, "testcase", name="jq"), "skipped", message="jq unavailable")
    counts = {key: sum(row[1] == key for row in rows) for key in ("failed", "environment")}
    root.attrib.update(tests=str(len(rows)), failures=str(counts["failed"]), skipped=str(counts["environment"]))
    ET.ElementTree(root).write(output / "junit.xml", encoding="utf-8", xml_declaration=True)
    lines = ["# 本机定向补跑" if args.only else "# 本机合成检查", "", "| 项目 | 结果 | 秒 | 说明 |", "| --- | --- | ---: | --- |"]
    for name, status, seconds, detail in rows:
        lines.append(f"| {name} | {'跳过（环境）' if status == 'environment' else status} | {seconds} | {detail} |")
    lines += ["", "GitHub 托管的依赖安全审计、真实隔离 Squid、镜像、发布和部署健康任务需在 CI 验证。"]
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    print(output / "summary.md")
    return 1 if counts["failed"] else 2 if counts["environment"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
