"""Run the standalone candidate in an explicit environment, without inheriting application secrets."""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit

APP = Path(__file__).resolve().parents[2]
EXAMPLE = Path(__file__).with_name("candidate.toml")
MODULE = "backend.snow_app.accounts.letter_worker"
WINDOWS = os.name == "nt"
SYSTEM = ("PATH", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "TMPDIR", "LANG", "LC_ALL", "TZ")


def absolute(path):
    if not (PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute()):
        raise ValueError
    return path


def environment(config, *, inherit_system=True):
    """Only parse configuration here. Offline validation never opens a secret or connects to the database."""
    database, apple = config["database"], config["apns"]
    if type(config["enabled"]) is not bool or type(apple["enabled"]) is not bool:
        raise ValueError
    if set(config) != {"enabled", "providers", "data_version", "data_root", "state_key_id", "state_hmac_key_file",
                       "account_keys_file", "https_proxy", "database", "apns"}:
        raise ValueError
    if (set(database) != {"host", "port", "name", "password_file"}
            or set(apple) != {"enabled", "team_id", "key_id", "topic", "private_key_file"}):
        raise ValueError
    providers = config["providers"]
    if (not isinstance(providers, list) or (config["enabled"] and not providers)
            or any(not re.fullmatch("[a-z0-9_]{1,24}", p) or p == "codex_subscription" for p in providers)):
        raise ValueError
    if (type(database["port"]) is not int or not 1 <= database["port"] <= 65535
            or not re.fullmatch("[A-Za-z0-9.-]+", database["host"])
            or not re.fullmatch("[A-Za-z0-9_-]+", database["name"])):
        raise ValueError
    proxy = urlsplit(config["https_proxy"])
    if (proxy.scheme not in ("http", "https") or not proxy.hostname or proxy.username is not None
            or proxy.password is not None or proxy.query or proxy.fragment or proxy.path not in ("", "/")):
        raise ValueError
    if not all(re.fullmatch("[A-Za-z0-9._-]+", config[k]) for k in ("state_key_id", "data_version")):
        raise ValueError
    data = absolute(config["data_root"])
    env = {name: os.environ[name] for name in SYSTEM if name in os.environ} if inherit_system else {}
    env.update(PYTHON_DOTENV_DISABLED="1", PUBLIC_APP_VERSION="2.1.0", PUBLIC_DATABASE_USER="project_snow_api",
               PUBLIC_DATABASE_HOST=database["host"], PUBLIC_DATABASE_PORT=str(database["port"]),
               PUBLIC_DATABASE_NAME=database["name"], PUBLIC_DATABASE_PASSWORD_FILE=absolute(database["password_file"]),
               PUBLIC_DATA_ROOT=data, DATA_ROOT=data, APP_RUNTIME=data, PUBLIC_DATA_VERSION=config["data_version"],
               PUBLIC_ACCOUNTS_V1="true", PUBLIC_SCENE_ACTIONS_V2="true", PUBLIC_PROACTIVE_MESSAGES_ENABLED="true",
               PUBLIC_BACKGROUND_LETTERS_ENABLED="true" if config["enabled"] else "false",
               PUBLIC_ENABLED_PROVIDERS=",".join(providers), HTTPS_PROXY=config["https_proxy"],
               PUBLIC_ACCOUNT_KEYS_FILE=absolute(config["account_keys_file"]),
               PUBLIC_STATE_KEY_ID=config["state_key_id"], PUBLIC_STATE_HMAC_KEY_FILE=absolute(config["state_hmac_key_file"]))
    if apple["enabled"]:
        if (not re.fullmatch("[A-Z0-9]{10}", apple["team_id"]) or not re.fullmatch("[A-Z0-9]{10}", apple["key_id"])
                or not re.fullmatch("[A-Za-z0-9.-]{1,255}", apple["topic"])):
            raise ValueError
        env.update(PUBLIC_APNS_TEAM_ID=apple["team_id"], PUBLIC_APNS_KEY_ID=apple["key_id"],
                   PUBLIC_APNS_TOPIC=apple["topic"], PUBLIC_APNS_PRIVATE_KEY_FILE=absolute(apple["private_key_file"]))
    return env


def main(argv=None):
    parser = argparse.ArgumentParser(description="Launch the optional candidate-only background letter process")
    parser.add_argument("--config", type=Path, default=EXAMPLE)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--validate", action="store_true", help="offline syntax and isolation check")
    mode.add_argument("--check", action="store_true", help="check the enabled candidate schema, no dispatch")
    mode.add_argument("--once", action="store_true", help="run at most one due grant in an enabled candidate")
    args = parser.parse_args(argv)
    try:
        config = tomllib.loads(args.config.read_text(encoding="utf-8"))
        env = environment(config)
    except (OSError, KeyError, TypeError, ValueError):
        print("Invalid candidate configuration", file=sys.stderr)
        return 2
    if args.validate or not config["enabled"]:
        print("Candidate configuration valid. Worker " + ("enabled." if config["enabled"] else "disabled."))
        return 0
    flags = ["--check"] if args.check else ["--once"] if args.once else []
    command = [sys.executable, "-B", "-s", "-m", MODULE, *flags]
    # Windows execve detaches and exits 0 even when the child fails its schema check.
    if WINDOWS:
        return subprocess.run(command, cwd=APP, env=env, check=False).returncode
    os.chdir(APP)
    os.execve(sys.executable, command, env)


if __name__ == "__main__":
    raise SystemExit(main())
