"""Build and exercise the isolated 2.1.0 preview from HEAD. Never create a release manifest."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

APP = Path(__file__).resolve().parents[1]
VERSION = "2.1.0"
HEAD = "20261230_0030"
SWITCHES = {
    "PUBLIC_BACKGROUND_LETTERS_ENABLED": "true",
    "PUBLIC_HEIM_CIRCLE_V1": "true",
    "PUBLIC_HEIM_AUTO_V1": "true",
    "PUBLIC_HEIM_AUTO_WORKER_V1": "true",
    "PUBLIC_WEATHER_V1": "true",
    "PUBLIC_WORLD_CIRCLE_V1": "true",
    "PUBLIC_WORLD_DIRECT_V1": "true",
    "PUBLIC_WORLD_REVIEW_V1": "false",
    "PUBLIC_IMAGE_INPUT_V1": "true",
    "PUBLIC_IMAGE_CHECK_V1": "true",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inventory(root):
    paths = set()
    for path in root.rglob("*"):
        require(not path.is_symlink() and not path.is_junction(), "link in candidate output")
        if not path.is_dir():
            require(path.is_file(), "unexpected file type in candidate output")
            paths.add(path.relative_to(root))
    return paths


def probe():
    """Run in a separate, sanitized interpreter over the exported application, never the checkout."""
    def reject_external(event, args):
        # asyncio implements socketpair with an ephemeral loopback pair on Windows.
        if event == "socket.connect" and os.name == "nt" and args[1][0] in ("127.0.0.1", "::1"):
            return
        if event in {"socket.connect", "socket.getaddrinfo"}:
            raise RuntimeError("network disabled in candidate probe")

    sys.addaudithook(reject_external)
    root = Path.cwd()
    sys.path.insert(0, str(root))
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from fastapi.testclient import TestClient
    from PIL import __version__ as pillow, features
    from backend.snow_app.public_main import app
    from ops.letter_worker import launch
    import tomllib

    lock = (root / "requirements-public.txt").read_text("utf-8")
    require(f"pillow=={pillow} " in lock and all(features.check(codec) for codec in ("jpg", "zlib", "webp")),
            "Pillow version or decoder mismatch")
    require(ScriptDirectory.from_config(Config("alembic.ini")).get_heads() == [HEAD], "unexpected migration head")
    worker = tomllib.loads(launch.EXAMPLE.read_text("utf-8"))
    env = launch.environment(worker)
    require(not worker["enabled"] and not worker["apns"]["enabled"] and env["PUBLIC_APP_VERSION"] == VERSION
            and env["PUBLIC_DATA_VERSION"] == app.state.public_settings.data_version, "worker profile mismatch")
    with TestClient(app) as client:
        build = client.get("/public/v1/build-info").json()
        config = client.get("/public/v1/config").json()
        require(client.get("/").content == (root / "public_frontend/index.html").read_bytes(), "wrong index")
        require(build["revision"] == os.environ["APP_REVISION"] and build["api_schema"] == "public-v1"
                and build["frontend"]["track"] == "current" and build["frontend"]["version"] == VERSION
                and build["app_version"] == config["app_version"] == VERSION, "candidate version mismatch")
        require(config["state_schema"] == "public-state-2" and config["history_schema"] == "indexeddb-v4"
                and config["privacy_policy"]["version"] == VERSION
                and config["privacy_policy"]["effective_at"] == "2026-12-30", "contract drift")
        require(config["accounts"]["enabled"] and config["heim_circle"]["enabled"]
                and config["heim_circle"]["auto_enabled"] is True
                and config["heim_circle"]["auto_notice_version"] == "heim-auto-v1"
                and config["heim_circle"]["weather_enabled"] is True and config["heim_circle"]["cities"]
                and config["heim_circle"]["worker_enabled"] is True
                and config["world_circle"] == {"enabled": True, "direct_publish": True}
                and config["proactive_messages"]["letters"]["background"] == {
                    "enabled": True, "notice_version": "background-letter-cost-1", "inbox": True,
                }
                and config["image_input"] == {"enabled": True, "check": True, "version": 1}, "feature drift")
        print(json.dumps({"frontend": build["frontend"], "pillow": pillow, "migration_head": HEAD,
                          "privacy_policy": config["privacy_policy"]}))


def check_runtime(ui, repo, revision, work, output, env):
    # Match the API Dockerfile's application files. The separate worker launcher is a read-only adjunct.
    paths = ui._git(repo, "ls-tree", "--name-only", revision, "--", "App/backend/snow_app/").decode().splitlines()
    backend = [p for p in paths if p not in {"App/backend/snow_app/voice_v1", "App/backend/snow_app/voice_pay"}]
    ui._export(repo, revision, work, ("App/backend/__init__.py", *backend, "App/config/public_knowledge",
                                      "App/migrations", "App/alembic.ini", "App/requirements-public.txt",
                                      "App/ops/letter_worker"))
    root = work / "App"
    shutil.copytree(output / "public-ui", root, dirs_exist_ok=True)
    runtime = root / "runtime"
    runtime.mkdir()
    system = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG") if k in os.environ}
    child_env = dict(system, **env, PYTHON_DOTENV_DISABLED="1", APP_REVISION=revision,
                     PUBLIC_ORIGIN="http://testserver", PUBLIC_ALLOW_INSECURE_DEV="true",
                     PUBLIC_DATABASE_URL="sqlite+pysqlite:///:memory:", PUBLIC_AUTO_CREATE_SCHEMA="true",
                     PUBLIC_ACCOUNT_KEYS="test:" + secrets.token_urlsafe(32), PUBLIC_ENABLED_PROVIDERS="",
                     PUBLIC_CLOUD_OBJECT_ROOT=str(runtime / "records"), PUBLIC_MEDIA_ROOT=str(runtime / "media"),
                     PUBLIC_STICKER_ROOT=str(runtime / "stickers"), APP_RUNTIME=str(runtime), DATA_ROOT=str(runtime))
    result = subprocess.run([sys.executable, "-I", "-B", "-c",
                             "import runpy,sys; runpy.run_path(sys.argv[1])['probe']()", str(Path(__file__).resolve())],
                            cwd=root, env=child_env, capture_output=True, timeout=90)
    require(result.returncode == 0, "offline API probe failed; check locked requirements, migrations and flags")
    return ui._json(result.stdout)


def environment(ui, repo, revision):
    def flags(version):
        lines = ui._blob(repo, revision, f"App/ops/candidate-flags/{version}.env").decode("ascii").splitlines()
        require(all(re.fullmatch(r"(PUBLIC|PROJECT_SNOW_STYLE)_[A-Z0-9_]+=[a-z0-9_.]+", s) for s in lines),
                "invalid flag template")
        values = dict(s.split("=", 1) for s in lines)
        require(len(lines) == len(values), "duplicate candidate flag")
        return values

    candidate = flags(VERSION)
    require(candidate == flags("2.0.0") | SWITCHES, "unreviewed change to candidate switches")
    data = ui._json(ui._blob(repo, revision, "App/config/public_knowledge/data_release.json"))["data_version"]
    require(re.fullmatch(r"[0-9.]+", data), "invalid data version")
    return dict(candidate, PUBLIC_APP_VERSION=VERSION, PUBLIC_DATA_VERSION=data)


def build(output: Path, *, verify=False):
    if not __package__:
        sys.path.insert(0, str(APP))
    from scripts import prepare_public_frontend as ui
    from scripts.build_output import finish_directory
    from mobile.personal.pack import ENTRY, ui_files

    output = output.absolute()
    require(not output.is_symlink() and not output.is_junction() and (output.is_dir() if verify else not output.exists()),
            "choose an existing candidate to verify or an unused output path to build")
    repo = APP.parent
    revision = ui._git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    env = environment(ui, repo, revision)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".candidate-210-", dir=output.parent) as tmp:
        work = Path(tmp)
        stage = work / "candidate"
        web = stage / "public-ui"
        identity, fingerprints = ui.prepare_candidate_210(APP, web)
        require(ui.verify_bundle(web, expected_source_commit=revision) == identity, "frontend source drift")
        assets = ui._json(fingerprints)
        urls = [url for _, url, _ in ui_files(web, assets)]
        entries = [url for url in urls if ENTRY.fullmatch(url)]
        require(len(entries) == 1 and len(set(urls)) == len(urls)
                and f'src="{entries[0]}"' in (web / "public_frontend/index.html").read_text("utf-8"),
                "ambiguous desktop/mobile entry")
        (stage / "ui-assets.json").write_bytes(ui._canonical(assets) + b"\n")
        (stage / "api.env").write_bytes("".join(f"{k}={v}\n" for k, v in sorted(env.items())).encode("ascii"))
        checks = check_runtime(ui, repo, revision, work, stage, env)
        require(checks["frontend"] == {k: identity[k] for k in ("track", "version", "bundle_sha256")},
                "API and bundled frontend do not match")
        summary = dict(schema_version="project-snow-isolated-preview-1", source_commit=revision, app_version=VERSION,
                       data_version=env["PUBLIC_DATA_VERSION"], entry=entries[0], asset_count=len(urls), **checks)
        summary["sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (
            stage / "api.env", stage / "ui-assets.json", work / "App/requirements-public.txt")}
        (stage / "candidate.json").write_bytes(ui._canonical(summary) + b"\n")
        if verify:
            require(inventory(stage) == inventory(output), "unexpected candidate files")
            require(ui.verify_bundle(output / "public-ui", expected_source_commit=revision) == identity,
                    "candidate frontend differs from HEAD")
            for relative in ("api.env", "ui-assets.json", "candidate.json",
                             "public-ui/" + ui.MANIFEST_FILE, "public-ui/" + ui.IDENTITY_FILE):
                path = output / relative
                require(not path.is_symlink() and path.is_file() and path.read_bytes() == (stage / relative).read_bytes(),
                        "candidate metadata differs from HEAD")
        else:
            finish_directory(stage, output)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify", action="store_true", help="rebuild from HEAD and compare to existing output")
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.output, verify=args.verify), sort_keys=True))
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"candidate build failed: {error}\n")
