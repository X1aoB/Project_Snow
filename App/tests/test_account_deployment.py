"""Staging stops until the account keys and the cloud-record folder are in place and private.

Runs the two checks from ops/deploy.sh in a POSIX shell with synthetic files. File ownership is faked through
``stat``, exactly as the other deployment contract tests do; the real host checks it with the same commands.
"""
from __future__ import annotations

import base64
from pathlib import Path
import shlex
import subprocess

import pytest

APP = Path(__file__).resolve().parents[1]
KEY = "2026-12:" + base64.urlsafe_b64encode(bytes(range(32))).decode()  # synthetic, not a real key
OLD = "2026-11:" + base64.urlsafe_b64encode(bytes(range(32, 64))).decode()
PASSWORD = "synthetic-api-role-password-" + "x" * 16


@pytest.fixture(scope="module")
def checks():
    # Imported here, so that pytest does not collect that test class a second time in this module.
    from tests.test_subscription_deployment import SubscriptionDeploymentTests
    SubscriptionDeploymentTests.setUpClass()
    deploy = (APP / "ops/deploy.sh").read_text(encoding="utf-8")
    start = deploy.index("verify_account_keys() {")
    end = deploy.index('\n}\n\nif [ -n "$candidate_media_root" ]', start) + 2
    return SubscriptionDeploymentTests.shell, deploy[start:end]


def run(checks, tmp_path, call, *, keys=KEY + "\n", folder="0:0:700", file="0:0:400:1", records="10001:10001:700",
        make_folder=True, make_records=True, password=PASSWORD, password_file="0:0:600:1"):
    shell, functions = checks
    tmp_path.mkdir(parents=True, exist_ok=True)
    accounts, cloud = tmp_path / "accounts", tmp_path / "cloud-records"
    if make_folder:
        accounts.mkdir()
        if keys is not None:
            (accounts / "public_account_keys").write_text(keys, encoding="utf-8", newline="\n")
    if make_records:
        cloud.mkdir()
    api_password = tmp_path / "api_database_password"
    if password is not None:
        api_password.write_text(password, encoding="utf-8", newline="\n")
    body = (functions.replace("account_folder=/etc/project-snow/secrets/accounts", "account_folder=" + shlex.quote(accounts.as_posix()))
            .replace("records=/srv/project-snow/cloud-records", "records=" + shlex.quote(cloud.as_posix()))
            .replace("api_password=/etc/project-snow/secrets/api_database_password", "api_password=" + shlex.quote(api_password.as_posix())))
    script = tmp_path / "check.sh"
    script.write_text(f"""set -u
stat() {{
  case "$3" in
    */public_account_keys) printf '%s\\n' {shlex.quote(file)} ;;
    */api_database_password) printf '%s\\n' {shlex.quote(password_file)} ;;
    */accounts) printf '%s\\n' {shlex.quote(folder)} ;;
    */cloud-records) printf '%s\\n' {shlex.quote(records)} ;;
  esac
}}
{body}
{call}
""", encoding="utf-8", newline="\n")
    return subprocess.run([shell, str(script)], capture_output=True, text=True, timeout=30, check=False)


def test_account_keys_pass_only_when_private_and_well_formed(checks, tmp_path):
    assert run(checks, tmp_path / "one", "verify_account_keys").returncode == 0
    assert run(checks, tmp_path / "two", "verify_account_keys", keys=f"{KEY},{OLD}\n").returncode == 0  # newest first
    refused = {
        "no folder": dict(make_folder=False),
        "open folder": dict(folder="0:0:755"),
        "no file": dict(keys=None),
        "empty file": dict(keys=""),
        "readable by others": dict(file="0:0:644:1"),
        "another link": dict(file="0:0:400:2"),
        "not root's": dict(file="10001:10001:400:1"),
        "short key": dict(keys="2026-12:abc\n"),
        "two lines": dict(keys=f"{KEY}\n{OLD}\n"),
        "no id": dict(keys=":" + KEY.split(":", 1)[1] + "\n"),
    }
    for number, (case, options) in enumerate(refused.items()):
        result = run(checks, tmp_path / f"refused{number}", "verify_account_keys", **options)
        assert result.returncode != 0, case
        assert KEY.split(":", 1)[1] not in result.stderr + result.stdout  # the value never reaches a log


def test_cloud_records_need_a_folder_only_the_api_user_reads(checks, tmp_path):
    assert run(checks, tmp_path / "ok", "verify_cloud_record_root").returncode == 0
    for number, options in enumerate((dict(make_records=False), dict(records="0:0:700"), dict(records="10001:10001:755"))):
        assert run(checks, tmp_path / f"refused{number}", "verify_cloud_record_root", **options).returncode != 0


def test_both_folders_are_mounted_only_where_they_are_used():
    compose = (APP / "compose.prod.yml").read_text(encoding="utf-8")
    api = compose[compose.index("x-api: &api"):compose.index("\nservices:")]
    admin = compose[compose.index("  admin:\n"):compose.index("\n  feedback-mailer:")]
    mailer = compose[compose.index("  feedback-mailer:\n"):compose.index("\n  caddy:")]
    keys = "/etc/project-snow/secrets/accounts:/run/host-secrets/accounts:ro"
    assert keys in api and keys in mailer and keys not in admin
    assert "/srv/project-snow/cloud-records:/srv/project-snow/cloud-records" in api
    assert "cloud-records" not in mailer and "cloud-records" not in admin
    entrypoint = (APP / "infra/public-entrypoint.sh").read_text(encoding="utf-8")
    assert '"$source_dir/accounts/public_account_keys"' in entrypoint


def test_the_api_database_password_must_be_one_private_token(checks, tmp_path):
    assert run(checks, tmp_path / "ok", "verify_api_database_password").returncode == 0
    assert run(checks, tmp_path / "read-only", "verify_api_database_password", password_file="0:0:400:1").returncode == 0
    refused = {"missing": dict(password=None), "short": dict(password="x" * 31), "spaced": dict(password="a" * 20 + " " + "b" * 20),
               "readable by others": dict(password_file="0:0:644:1"), "another link": dict(password_file="0:0:600:2"),
               "not root's": dict(password_file="10001:10001:600:1")}
    for number, (case, options) in enumerate(refused.items()):
        result = run(checks, tmp_path / f"refused{number}", "verify_api_database_password", **options)
        assert result.returncode != 0, case
        assert PASSWORD not in result.stderr + result.stdout


def test_the_api_signs_in_as_its_own_role_and_only_one_off_runs_see_the_owner():
    compose = (APP / "compose.prod.yml").read_text(encoding="utf-8")
    api = compose[compose.index("x-api: &api"):compose.index("\nservices:")]
    admin = compose[compose.index("  admin:\n"):compose.index("\n  feedback-mailer:")]
    assert "PUBLIC_DATABASE_USER: project_snow_api" in api and 'PUBLIC_DATABASE_URL_FILE: ""' in api
    assert "/etc/project-snow/secrets/api_database_password:/run/host-secrets/api_database_password:ro" in api
    assert "public_database_url" not in api  # the owner's DSN is not in the long-running API
    assert "public_database_url" in admin and "api_database_password" not in admin
    deploy = (APP / "ops/deploy.sh").read_text(encoding="utf-8")
    owner = ("-v /etc/project-snow/secrets/public_database_url:/run/host-secrets/public_database_url:ro \\\n"
             "  -e PUBLIC_DATABASE_URL_FILE=/run/project-snow-secrets/public_database_url \\\n")
    assert deploy.count(owner) == 2
    assert owner + '  "$service" alembic upgrade head' in deploy
    assert owner + '  "$service" python -m backend.snow_app.api_role; then' in deploy
    # The role gets its password only after the logging policy check, and before the API starts.
    order = [deploy.index(text) for text in ("current_setting('log_statement')", "backend.snow_app.api_role",
                                             'compose up -d --no-deps "$service"')]
    assert order == sorted(order)
    assert deploy.index("verify_api_database_password || exit 72") < deploy.index("alembic upgrade head")
    entrypoint = (APP / "infra/public-entrypoint.sh").read_text(encoding="utf-8")
    assert "  api_database_password \\\n" in entrypoint
    prepare = (APP / "ops/prepare_debian.sh").read_text(encoding="utf-8")
    for line in ("chmod 0600 /etc/project-snow/secrets/api_database_password",
                 "install -o root -g root -m 0700 -d /etc/project-snow/secrets/accounts",
                 "chmod 0400 /etc/project-snow/secrets/accounts/public_account_keys",
                 "install -o 10001 -g 10001 -m 0700 -d /srv/project-snow/cloud-records"):
        assert line in prepare
    # An existing key file is never replaced: without its keys nothing sealed opens again.
    assert "if [ ! -e /etc/project-snow/secrets/accounts/public_account_keys ]; then" in prepare
