"""Check an *already extracted*, trusted recovery snapshot in a new local PostgreSQL cluster.

Run from App with python -m ops.cloud_restore_drill SNAPSHOT --pg-bin PATH.
The snapshot is read-only input. This program does not contact Restic, Docker, the live application
or a caller-supplied database. It never calls after_restore(), which can discard missing blocks.
Only aggregate counts or a fixed failure code may leave this process.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import socket
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import URL, create_engine, text

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.chat_sync.records import MAX_BLOCK_BYTES, SpaceKey, check_stream, encode_records
from backend.snow_app.config import _account_keys
from backend.snow_app.public_security import subject_hash

SCHEMA = "project-snow-cloud-drill-1"
TABLES = ("acct_account", "sync_space", "sync_stream", "sync_object", "sync_block")


class DrillError(Exception):
    """Only fixed, non-identifying error codes."""


def require(ok, code):
    if not ok:
        raise DrillError(code)


def checked(path: Path, *, directory=False, maximum=None) -> Path:
    """Reject symlinks, junctions, hard-linked files, special files and path escapes."""
    path = path.absolute()
    try:
        info = path.lstat()
        require(path.resolve(strict=True) == path, "linked_input")
        if directory:
            require(stat.S_ISDIR(info.st_mode), "missing_directory")
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "invalid_file")
            require(0 < info.st_size and (maximum is None or info.st_size <= maximum), "invalid_size")
    except OSError:
        raise DrillError("missing_input") from None
    return path


def inspect_snapshot(root: Path):
    root = checked(root, directory=True)
    require(root.parent != root, "live_root_refused")
    service = root / "srv/project-snow"
    staging = checked(service / "backups/staging", directory=True)
    candidates = list(staging.glob("recovery-*"))
    require(len(candidates) == 1, "ambiguous_snapshot")
    stage = checked(candidates[0], directory=True)
    dump = checked(stage / "postgres.dump")
    info = json.loads(checked(stage / "recovery.json", maximum=4_194_304).read_bytes())
    checksum = checked(stage / "postgres.dump.sha256", maximum=128).read_text(encoding="ascii").strip()
    require(info.get("schema_version") == "project-snow-recovery-1", "invalid_metadata")
    with dump.open("rb") as source:
        require(source.read(5) == b"PGDMP", "invalid_dump")
        source.seek(0)
        require(hashlib.file_digest(source, "sha256").hexdigest() == checksum == info.get("postgres_dump_sha256"),
                "dump_digest")
    key_file = checked(root / "etc/project-snow/secrets/accounts/public_account_keys", maximum=4096)
    keys = _account_keys(key_file.read_text(encoding="ascii"))
    require(keys, "account_keys")
    return dump, checked(service / "cloud-records", directory=True), KeyRing(keys)


def verify_records(db, objects: Path, keys: KeyRing) -> dict:
    """Read every live block, including those that later blocks supersede. Never repair the copy."""
    objects = checked(objects, directory=True)
    totals = dict(accounts=0, spaces=0, blocks=0, records=0, sealed_bytes=0)
    for row in db.execute(text("SELECT account_id,subject_hash,key_id,subject_cipher FROM acct_account")).mappings():
        subject = keys.open("subject", row["account_id"], row["key_id"], row["subject_cipher"])
        require(subject_hash(subject.decode()) == row["subject_hash"], "account_subject")
        totals["accounts"] += 1
    spaces = {}
    for row in db.execute(text("SELECT s.*, a.account_id AS owner FROM sync_space s "
                               "LEFT JOIN acct_account a ON s.account_id=a.account_id")).mappings():
        owner = row["account_id"]
        require(row["owner"] and row["mode"] == "server" and owner not in spaces, "space_index")
        raw = keys.open("sync-key", owner, row["key_id"], row["key_cipher"])
        require(len(raw) == 32, "space_key")
        spaces[owner] = (SpaceKey(raw), row["head_seq"], row["used_bytes"])
        totals["spaces"] += 1
    require(not db.execute(text(
        "SELECT 1 FROM sync_stream s LEFT JOIN sync_space p ON s.account_id=p.account_id "
        "WHERE p.account_id IS NULL OR s.cleared_seq>p.head_seq LIMIT 1"
    )).first(), "stream_index")
    query = text(
        "SELECT b.*,o.state,o.byte_size AS object_bytes,s.cleared_seq FROM sync_block b "
        "LEFT JOIN sync_object o ON b.object_key=o.object_key "
        "LEFT JOIN sync_stream s ON b.account_id=s.account_id AND b.stream_id=s.stream_id "
        "ORDER BY b.account_id,b.seq"
    )
    seen, usage = set(), {}
    previous = {}
    for row in db.execution_options(stream_results=True).execute(query).mappings():
        owner, name = row["account_id"], row["object_key"]
        require(owner in spaces and row["cleared_seq"] is not None, "block_index")
        key, head, _ = spaces[owner]
        require(max(previous.get(owner, 0), row["cleared_seq"]) < row["seq"] <= head, "block_order")
        previous[owner] = row["seq"]
        require(row["state"] == "live" and row["object_bytes"] == row["byte_size"], "object_index")
        require(re.fullmatch(r"[0-9a-f]{40}", name) and name not in seen, "object_name")
        seen.add(name)
        sealed = checked(objects / name[:2] / name, maximum=MAX_BLOCK_BYTES + 4096).read_bytes()
        require(len(sealed) == row["byte_size"] and hashlib.sha256(sealed).hexdigest() == row["content_sha256"],
                "object_digest")
        stream = check_stream(row["stream_id"])
        records = key.open(owner, stream, name, sealed)
        require(isinstance(records, list) and len(records) == row["record_count"] > 0, "record_count")
        # Compaction can combine more than the upload limit of 500 records in a single block.
        raw = encode_records(records)
        require(len(raw) <= MAX_BLOCK_BYTES and key.fingerprint(stream, raw) == row["fingerprint"], "fingerprint")
        usage[owner] = usage.get(owner, 0) + len(sealed)
        totals["blocks"] += 1
        totals["sealed_bytes"] += len(sealed)
        totals["records"] += len(records)
    require(all(usage.get(owner, 0) == value[2] for owner, value in spaces.items()), "space_usage")
    live = db.execute(text("SELECT count(*) FROM sync_object WHERE state='live'")).scalar_one()
    require(live == len(seen), "unreferenced_live_object")
    return totals


def run_pg(binaries: Path, name: str, *args, env: dict) -> None:
    exe = binaries / (name + (".exe" if os.name == "nt" else ""))
    result = subprocess.run([str(exe), *map(str, args)], env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300, check=False)
    require(result.returncode == 0, "postgres_" + name)


@contextmanager
def scratch_database(binaries: Path):
    """The generated password is unique even if a port is reused. Never accept a DSN."""
    with tempfile.TemporaryDirectory(prefix="snow-drill-") as temp:
        work = Path(temp)
        data, password = work / "pg", secrets.token_urlsafe(36)
        secret = work / "password"
        secret.write_text(password + "\n", encoding="ascii")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PG")}
        env.update(PGUSER="drill", PGDATABASE="postgres", PGHOST="127.0.0.1", PGPORT=str(port),
                   PGPASSWORD=password, PGCONNECT_TIMEOUT="5", PGSSLMODE="disable")
        run_pg(binaries, "initdb", "-D", data, "-U", "drill", "-A", "scram-sha-256", "--pwfile", secret,
               "--no-locale", "-E", "UTF8", env=env)
        secret.unlink()
        # Quoted empty values in pg_ctl -o are passed literally by the Windows shell.
        (data / "postgresql.auto.conf").write_text("unix_socket_directories = ''\n", encoding="ascii")
        options = (f"-p {port} -c listen_addresses=127.0.0.1 "
                   "-c log_statement=none -c log_min_error_statement=panic -c log_min_messages=panic")
        try:
            run_pg(binaries, "pg_ctl", "-D", data, "-l", work / "pg.log", "-o", options, "-w", "start", env=env)
            engine = create_engine(URL.create("postgresql+psycopg", username="drill", password=password,
                                               host="127.0.0.1", port=port, database="postgres"),
                                   hide_parameters=True, connect_args={"sslmode": "disable", "connect_timeout": 5,
                                                                        "hostaddr": "127.0.0.1"})
            try:
                with engine.connect() as db:
                    actual = Path(db.execute(text("SHOW data_directory")).scalar_one())
                    require(actual.resolve() == data.resolve(), "wrong_cluster")
                yield engine, env
            finally:
                engine.dispose()
        finally:
            if (data / "postmaster.pid").is_file():
                run_pg(binaries, "pg_ctl", "-D", data, "-m", "fast", "-w", "stop", env=env)


def drill(snapshot: Path, binaries: Path) -> dict:
    dump, objects, keys = inspect_snapshot(snapshot)
    with scratch_database(binaries) as (engine, env):
        tables = [f"--table={name}" for name in TABLES]
        run_pg(binaries, "pg_restore", "--no-owner", "--no-privileges", "--exit-on-error", "--single-transaction",
               "--schema=public", *tables, "--dbname=postgres", dump, env=env)
        with engine.connect() as db:
            db.execute(text("SET TRANSACTION READ ONLY"))
            totals = verify_records(db, objects, keys)
    return {"schema": SCHEMA, "ok": True, **totals, "decryption_exercised": totals["blocks"] > 0}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--pg-bin", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = drill(args.snapshot, args.pg_bin.resolve(strict=True))
    except Exception as exc:
        # Exceptions (including SQL diagnostics and filenames) can contain private material.
        code = str(exc) if isinstance(exc, DrillError) else "verification_failed"
        report = {"schema": SCHEMA, "ok": False, "error": code}
    print(json.dumps(report, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
