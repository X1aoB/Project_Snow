"""Offline 2.1.0 activation inventory. Never launch, authorize, connect or read service environments."""
from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path, PureWindowsPath

APP = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(APP))

from backend.snow_app.content_filter import load_filter, read_local_file  # noqa: E402
from ops.letter_worker import launch  # noqa: E402

FEATURES = ("world", "world_mail", "heim_auto", "heim_worker", "weather", "letters")
FLAGS = APP / "ops/candidate-flags/2.1.0.env"
DATA = APP / "config/public_knowledge/data_release.json"
DIRECT = "PUBLIC_WORLD_DIRECT_V1"
WORLD = {"PUBLIC_ACCOUNTS_V1", "PUBLIC_WORLD_CIRCLE_V1"}
PRIVATE = WORLD | {"PUBLIC_WORLD_REVIEW_V1"}
AUTO = {"PUBLIC_ACCOUNTS_V1", "PUBLIC_HEIM_CIRCLE_V1", "PUBLIC_HEIM_AUTO_V1"}
WORKER = AUTO | {"PUBLIC_HEIM_AUTO_WORKER_V1"}
LETTERS = {"PUBLIC_ACCOUNTS_V1", "PUBLIC_PROACTIVE_MESSAGES_ENABLED",
           "PUBLIC_SCENE_ACTIONS_V2", "PUBLIC_BACKGROUND_LETTERS_ENABLED"}
WEATHER = "PUBLIC_WEATHER_V1"
SWITCHES = PRIVATE | WORKER | LETTERS | {WEATHER, DIRECT}
DATABASE = {"PUBLIC_DATABASE_URL_FILE", "PUBLIC_DATABASE_PASSWORD_FILE"}
KEYS = {"PUBLIC_ACCOUNT_KEYS_FILE"}
GENERATION = KEYS | {"PUBLIC_ENABLED_PROVIDERS", "PUBLIC_STATE_HMAC_KEY_FILE"}
FILTER = "PUBLIC_WORLD_FILTER_PATH"
MAIL = {"PUBLIC_DATABASE_PASSWORD_FILE", "PUBLIC_FEEDBACK_SMTP_HOST", "PUBLIC_FEEDBACK_SMTP_USERNAME",
        "PUBLIC_FEEDBACK_SMTP_PASSWORD_FILE", "PUBLIC_FEEDBACK_EMAIL_FROM", "PUBLIC_FEEDBACK_EMAIL_TO"}
# Names only. No addresses, credentials, paths or provider identifiers in the inventory.
SERVICE_KEYS = {
    "api": GENERATION | DATABASE | {FILTER, "HTTPS_PROXY", "PUBLIC_CREDENTIAL_KEY_FILE"},
    "admin": PRIVATE | KEYS | {"PUBLIC_DATABASE_PASSWORD_FILE"},
    "mail": MAIL,
    "heim_worker": GENERATION | WORKER | DATABASE | {FILTER, WEATHER, "HTTPS_PROXY", "DATA_ROOT",
                                                     "APP_RUNTIME", "PUBLIC_DATA_VERSION"},
}
MANUAL = {
    "world": ["rights_rules_and_false_positives", "private_review_access_and_reauthentication",
              "moderator_grant_decision_and_appeal", "read_only_filter_mount_and_pin"],
    "world_mail": ["restricted_queue_role", "review_recipient_and_smtp_tls", "anonymous_outbox_delivery"],
    "heim_auto": ["heim_auto_v1_cost_consent", "line_model_session_and_limits", "receipts_and_revocation"],
    "heim_worker": ["matching_data_keys_providers_and_weather", "hosted_line_and_background_consent",
                    "heim_heartbeat_and_single_claim"],
    "weather": ["terms_attribution_and_usage_budget", "egress_and_city_opt_in", "cache_and_outage"],
    "letters": ["validate_isolated_profile", "matching_data_keys_and_hostable_providers",
                "separate_background_letter_consent", "letter_heartbeat_and_revocation", "apns_separate"],
}
DIRECT_CHECKS = [
    "direct_publish_and_versioned_rules", "single_owner_grant_and_step_up",
    "owner_cleanup_reports_and_appeals", "world_heim_isolation_and_retention",
]


def _external(path: Path) -> Path:
    # Reject network paths before any filesystem lookup. Supplied inputs are local, outside Git.
    if PureWindowsPath(path).drive.startswith("\\\\") or ".." in path.parts:
        raise ValueError
    path = path.absolute()
    if path.is_relative_to(APP.parent):
        raise ValueError
    for part in reversed(path.parents):
        if (part.is_symlink() or getattr(part, "is_junction", lambda: False)()
                or (part / ".git").exists()):
            raise ValueError
    return path


def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError
    return dict(pairs)


def _inventory(path):
    plan = (json.loads(read_local_file(_external(path), 65536).decode("utf-8"), object_pairs_hook=_unique)
            if path else {})
    extras = {"switches", "filter_sha256", "heim_filter_sha256", "weather_processes", "smtp_port"}
    if not isinstance(plan, dict) or plan.keys() - SERVICE_KEYS.keys() - extras:
        raise ValueError
    for service, keys in SERVICE_KEYS.items():
        names = plan.get(service, [])
        if not isinstance(names, list) or len(names) != len(set(names)) or set(names) - keys:
            raise ValueError
        plan[service] = set(names)
    flags = plan.get("switches", {})
    if (not isinstance(flags, dict) or flags.keys() - SWITCHES
            or any(type(v) is not bool for v in flags.values())):
        raise ValueError
    for key in ("filter_sha256", "heim_filter_sha256"):
        if key in plan and not re.fullmatch("[a-fA-F0-9]{64}", plan[key]):
            raise ValueError
    for key in ("weather_processes", "smtp_port"):
        if key in plan and type(plan[key]) is not int:
            raise ValueError
    return plan


def _candidate():
    flags = {}
    seen = set()
    for line in read_local_file(FLAGS, 65536).decode("ascii").splitlines():
        if not re.fullmatch(r"(PUBLIC|PROJECT_SNOW_STYLE)_[A-Z0-9_]+=[a-z0-9_.]+", line):
            raise ValueError
        name, value = line.split("=", 1)
        if name in seen or name in {FILTER, "PUBLIC_WORLD_FILTER_SHA256", "PUBLIC_ALLOW_INSECURE_DEV"}:
            raise ValueError
        seen.add(name)
        if name in SWITCHES:
            if value not in ("true", "false"):
                raise ValueError
            flags[name] = value == "true"
    return flags


def _letters(path):
    # Reuse the launcher validator only. Never call its entry point or follow any file reference.
    source = _external(path) if path else launch.EXAMPLE
    profile = tomllib.loads(read_local_file(source, 65536).decode("utf-8"))
    env = launch.environment(profile, inherit_system=False)
    missing = set()
    if not profile["enabled"]:
        missing.add("letter_worker.enabled")
    if not profile["providers"]:
        missing.add("letter_worker.providers")
    if env["PUBLIC_DATA_VERSION"] != json.loads(read_local_file(DATA, 65536))["data_version"]:
        missing.add("letter_worker.data_version_mismatch")
    return missing, profile["apns"]["enabled"]


def _filter(path, pin):
    if not path:
        return {"filter.file_missing"}
    source = _external(path)
    words = load_filter(source)
    if words is None:
        return {"filter.invalid_or_unreadable"}
    if words.sample:
        return {"filter.sample_forbidden"}
    if pin and load_filter(source, expected_sha256=pin) is None:
        return {"filter.pin_mismatch_or_changed"}
    return set()


def report(*, inventory=None, world_filter=None, letter_config=None, only=()):
    plan = _inventory(inventory)
    current = _candidate()
    proposed = current | plan.get("switches", {})
    enabled = {name for name, value in proposed.items() if value}

    def settings(service, required):
        missing = {f"{service}.{name}" for name in required - plan[service]}
        if service != "mail" and not DATABASE.intersection(plan[service]):
            missing.add(service + ".database_secret_file")
        return missing

    def api(switches, required):
        return settings("api", required) | {"api." + name for name in switches - enabled}

    mail = settings("mail", MAIL)
    if not 1 <= plan.get("smtp_port", 465) <= 65535:
        mail.add("mail.PUBLIC_FEEDBACK_SMTP_PORT")
    pin = plan.get("filter_sha256")
    direct = DIRECT in enabled and "PUBLIC_WORLD_CIRCLE_V1" in enabled
    checks = MANUAL.copy()
    if direct:
        # No private dictionary, separate review process or mail delivery is
        # needed by the site owner's in-app workflow. Never open a stale file.
        world = api(WORLD, KEYS)
        checks["world"] = DIRECT_CHECKS
        if world_filter or pin or FILTER in plan["api"]:
            world.add("world.unexpected_filter_configuration")
        if "PUBLIC_WORLD_REVIEW_V1" in enabled:
            world.add("world.conflicting_private_review")
    else:
        filters = _filter(world_filter, pin)
        if not pin:
            filters.add("api.PUBLIC_WORLD_FILTER_SHA256")
        if FILTER not in plan["api"]:
            filters.add("api." + FILTER)
        world = api(PRIVATE, KEYS) | settings("admin", PRIVATE | KEYS) | filters | mail
    auto = api(AUTO, GENERATION | {"PUBLIC_CREDENTIAL_KEY_FILE"})
    use_filter = not direct and bool(pin or FILTER in plan["api"] or "PUBLIC_WORLD_CIRCLE_V1" in enabled)
    if use_filter:
        auto |= filters
    worker_keys = GENERATION | WORKER | {"DATA_ROOT", "APP_RUNTIME", "PUBLIC_DATA_VERSION", "HTTPS_PROXY"}
    worker = auto | api(WORKER, GENERATION) | settings("heim_worker", worker_keys)
    if use_filter or FILTER in plan["heim_worker"] or "heim_filter_sha256" in plan:
        if (FILTER not in plan["heim_worker"] or not pin
                or plan.get("heim_filter_sha256", "").lower() != pin.lower()):
            worker.add("heim_worker.filter_mismatch")
    if (WEATHER in enabled) != (WEATHER in plan["heim_worker"]):
        worker.add("heim_worker.weather_mismatch")

    weather = auto | api({WEATHER}, {"HTTPS_PROXY"})
    processes = plan.get("weather_processes", 0)
    hosted = "PUBLIC_HEIM_AUTO_WORKER_V1" in enabled
    if hosted:
        weather |= worker
    if processes < 1 + int(hosted):
        weather.add("weather.process_count_missing_or_low")
    # 2.1.0 planning assumptions from heim-content.md. Excludes restarts and shared-egress traffic.
    failed_calls_per_day = processes * 48 * (24 * 2)
    if failed_calls_per_day >= 10000 or failed_calls_per_day * 31 >= 300000:
        weather.add("weather.failure_budget_risk")
    profile, apns = _letters(letter_config)
    letters = api(LETTERS, GENERATION) | profile
    missing = dict(world=world, world_mail=mail, heim_auto=auto, heim_worker=worker,
                   weather=weather, letters=letters)
    return {
        "scope": "offline_inventory_only",
        "candidate_switches": current,
        "proposed_changes": plan.get("switches", {}),
        "letter_apns_configured": apns,
        "manual_review_required": [
            "candidate_acceptance", "schema_and_privileges", "capacity_backup_rollback",
            "runtime_secrets_and_processes", "owner_activation_decision",
        ],
        "features": {key: {"missing": sorted(missing[key]), "manual_checks": checks[key]}
                     for key in FEATURES if not only or key in only},
    }


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes unknown options, values and private paths.
        self.exit(2, "invalid readiness arguments\n")


def main(argv=None):
    parser = Parser(prog="check_210_readiness.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("--inventory", type=Path, help="external JSON: service setting names, no credentials")
    parser.add_argument("--world-filter", type=Path, help="explicit local private v1 file outside Git")
    parser.add_argument("--letter-config", type=Path, help="external TOML, referenced files are never read")
    parser.add_argument("--only", action="append", choices=FEATURES, help="limit report, repeatable")
    args = parser.parse_args(argv)
    try:
        result = report(**vars(args))
    except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError, AttributeError):
        print('{"error":"invalid_or_unreadable_offline_input"}')
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return int(any(item["missing"] for item in result["features"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
