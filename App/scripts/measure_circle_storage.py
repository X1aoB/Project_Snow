"""Measure the real indexed, sealed circle tables on a disposable PostgreSQL cluster.

Run from App with python -B -m scripts.measure_circle_storage --postgres-bin <pgsql/bin>.
Only the supplied local test installation is used. No DB URL, accounts, model, mail
transport, runtime data directory, or externally supplied word list is consumed.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import tempfile
from collections import defaultdict
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from random import Random
from types import SimpleNamespace
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

APP = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(APP))
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    for name in list(os.environ):
        if name.startswith(("PG", "PUBLIC_", "TEST_POSTGRES", "DATABASE_URL")):
            os.environ.pop(name)

from backend.snow_app.accounts.keys import KeyRing  # noqa: E402
from backend.snow_app.accounts.store import DAY_MS, AccountStore  # noqa: E402
from backend.snow_app.heim_circle import (  # noqa: E402
    auto_grants,
    auto_queue,
    plan,
    receipts,
    sealing,
)
from backend.snow_app.heim_circle import contracts as heim  # noqa: E402
from backend.snow_app.heim_circle.retention import purge as expire_heim  # noqa: E402
from backend.snow_app.heim_circle.store import Feed, fingerprint  # noqa: E402
from backend.snow_app.world_circle import contracts as world  # noqa: E402
from backend.snow_app.world_circle import moderation, rules  # noqa: E402
from backend.snow_app.world_circle.admin import review  # noqa: E402
from backend.snow_app.world_circle.mailer import WorldMailer  # noqa: E402
from backend.snow_app.world_circle.retention import purge as expire_world  # noqa: E402
from backend.snow_app.world_circle.store import Square, transact  # noqa: E402

PORT = 55389
USER = "snow_group_test"
START = datetime(2026, 1, 1, tzinfo=UTC)
REVISION = "20261230_0030"
ACTORS = tuple(f"{i:012x}" for i in range(1, 23))
LINE = SimpleNamespace(provider="synthetic", model="synthetic-chat-v1")
COST = {**receipts.cost(LINE, {"input_tokens": 1500, "output_tokens": 60, "total_tokens": 1560}, 1),
        "automatic": True}
COUNTS = ("rows", "row_bytes", "table_bytes", "index_bytes", "total_bytes")
ASSUMPTIONS = {
    "month_days": 30, "duration_days": 90,
    "heim": {"auto_posts_daily": 6, "own_calls_daily": 16, "actor_days": 7, "player_days": 30,
             "reader": {"player_posts": 0, "player_comments": 0, "favorites": 0},
             "weekly": {"player_posts_week": 1, "player_comments_daily": 1, "favorites_week": 1},
             "active": {"player_posts_daily": 1, "player_comments_daily": 4, "favorites_daily": 1},
             "saved": {"player_posts": 0, "player_comments": 0, "favorites_daily": 6},
             "chars": {"auto_post": 60, "auto_comment": 30, "player_post": 100, "player_comment": 40},
             "likes": {"auto_post_mean": 5.5, "player_post": 6, "per_comment": 1},
             "pending_snapshot": {"posts": 6, "likes": 6, "comments": 2, "active_extra_reply": 1},
             "receipt_tokens": {"input": 1500, "output": 60}},
    "world": {"retention_days": 30, "posts": 4, "comments": 20, "likes": 40, "reports": 0.25,
              "decisions": 0.25, "penalties": 0.125, "appeals": 0.0625,
              "chars": {"title": 20, "post": 240, "comment": 80, "report": 100,
                        "decision": 60, "appeal": 120}},
}


def prose(size):
    return ("合成材料，今天一起讨论游戏中的任务和小道具。" * size)[:size]


def _check_isolated(directory, tools, identity):
    """Require both the launcher ownership receipt and the connected server's data path."""
    directory = directory.resolve()
    data = directory / "cluster"
    marker = json.loads((directory / "cluster-owner.json").read_text(encoding="utf-8"))
    expected = {"app": str(APP.resolve()), "data": str(data), "port": PORT,
                "tool_root": str(tools.resolve()), "host": "127.0.0.1"}
    if (marker != expected or data.resolve() != data or directory.parent != (APP / "runtime").resolve()
            or not directory.name.startswith("circle-storage-") or Path(identity[0]).resolve() != data
            or tuple(identity[1:]) != ("127.0.0.1", PORT, USER, "postgres", "off")):
        raise RuntimeError("refusing a non-temporary database")


@contextmanager
def local_cluster(bin_path):
    """Same guarded launcher as run_local_checks. Capture helper output to keep stdout valid JSON."""
    tools = bin_path.resolve(strict=True).parent
    if bin_path.name != "bin" or not (bin_path / "pg_ctl.exe").is_file():
        raise ValueError("expected the local PostgreSQL test bin directory")
    (APP / "runtime").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="circle-storage-", dir=APP / "runtime") as tmp:
        directory = Path(tmp).resolve()
        helper = [sys.executable, "-B", str(APP / "scripts/group_local_postgres.py")]
        args = ["--tool-root", str(tools), "--data-root", str(directory), "--port", str(PORT)]
        subprocess.run([*helper, "start", *args], stdout=subprocess.DEVNULL, check=True)
        try:
            yield directory, tools
        finally:
            subprocess.run([*helper, "stop", *args], stdout=subprocess.DEVNULL, check=True)


@contextmanager
def database(cluster, profile):
    if profile not in ("reader", "weekly", "active", "saved", "world"):
        raise ValueError("unknown workload")
    schema = "measure_" + profile
    engine = create_engine(f"postgresql+psycopg://{USER}@127.0.0.1:{PORT}/postgres",
                           connect_args={"options": f"-c search_path={schema},public", "connect_timeout": 3},
                           pool_size=1, max_overflow=0)
    try:
        with engine.begin() as db:
            identity = db.execute(text("""SELECT current_setting('data_directory'),host(inet_server_addr()),
                inet_server_port(),current_user,current_database(),current_setting('fsync')""")).one()
            _check_isolated(*cluster, identity)
            db.exec_driver_sql(f"CREATE SCHEMA {schema}")
            if db.exec_driver_sql("SELECT current_schema()").scalar_one() != schema:
                raise RuntimeError("missing test schema")
            config = Config()
            config.set_main_option("script_location", str(APP / "migrations"))
            config.attributes["connection"] = db
            command.upgrade(config, REVISION)
        yield engine
    finally:
        engine.dispose()


def tables(db, family):
    names = db.execute(text("""SELECT tablename FROM pg_tables WHERE schemaname=current_schema()
        AND starts_with(tablename,:prefix) ORDER BY tablename"""), {"prefix": "acct_" + family + "_"})
    return list(names.scalars())


def snapshot(engine, family):
    """Table includes toast, FSM and visibility map. Counters are not added to disk sizes."""
    result = {}
    with engine.begin() as db:
        for table in tables(db, family):
            total = db.execute(text("""SELECT pg_table_size(CAST(:name AS regclass)),
                pg_indexes_size(CAST(:name AS regclass)),
                pg_total_relation_size(CAST(:name AS regclass))"""), {"name": table}).one()
            rows, logical = db.exec_driver_sql(
                f"SELECT count(*),coalesce(sum(pg_column_size(t)),0) FROM {table} t").one()
            result[table] = dict(zip(COUNTS, (rows, int(logical), *total), strict=True))
    return result


def compact(engine, family):
    # This connection belongs to the verified, disposable cluster only. This isolates
    # the retained rows' size from reusable holes in old pages after cascading deletes.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        for table in tables(db, family):
            db.exec_driver_sql(f"VACUUM (FULL, ANALYZE) {table}")


def delta(before, after, accounts, days):
    diff = {table: {key: after[table][key] - before[table][key] for key in COUNTS} for table in after}
    total = {key: sum(row[key] for row in diff.values()) for key in COUNTS}
    return {"tables": diff, "total": total,
            "bytes_per_account": total["total_bytes"] / accounts,
            "bytes_per_account_month": total["total_bytes"] * 30 / (accounts * days)}


def player_sessions(accounts, count):
    with accounts.engine.begin() as db:
        now = accounts.now_ms()
        subjects = [accounts._create(db, now, None) for _ in range(count)]
        logins = [accounts._session(db, uid, "web", "synthetic", now) for uid in subjects]
    return [accounts.resolve(login.token) for login in logins]


class Timeline:
    """Batched final row images, with the same serializers and link layout as Feed and Queue."""

    def __init__(self, keys, session, profile):
        self.keys, self.session, self.profile = keys, session, profile
        self.seq = self.likes = self.like_bytes = 0
        self.grant_id = str(uuid4())
        self.rng = Random(21)
        self.pages = []
        self.latest = []
        self.last_player = None

    def _seq(self):
        self.seq += 1
        return self.seq

    def _insert(self, kind, value=None, **fields):
        row = {"account_id": self.session.account_id, **fields}
        if value is not None:
            row["key_id"] = self.keys.current
            row["payload_cipher"] = sealing.seal(self.keys, kind, row, value)
        self.rows[kind].append(row)
        return row

    def _notice(self, item, actor, kind, **extra):
        uid = str(uuid4())
        body = {"character_id": actor, "kind": kind, **extra}
        self._insert("notice", body, notification_id=uid, entry_id=item, seq=self._seq(),
                     created_ms=self.ms, read_ms=self.ms + 60_000)
        return uid

    def _entry(self, actor, post=None, reply=None, *, likes=1, to_player=False, touched=False):
        uid = str(uuid4())
        root = post or uid
        sizes = ASSUMPTIONS["heim"]["chars"]
        size = sizes[("auto_" if actor else "player_") + ("comment" if post else "post")]
        body = {"text": prose(size), "character_id": actor, "likes": {}}
        seq = self._seq()
        if to_player:
            self._notice(uid, actor, "reply" if reply else "comment")
        names = self.rng.sample([name for name in ACTORS if name != actor], likes)
        merged = self._notice(uid, names[-1], "like", liked_by=names) if not actor else None
        body["likes"] = dict.fromkeys(names, merged)
        entry = self._insert("entry", body, entry_id=uid, post_id=root, reply_to=reply,
                             seq=seq, created_ms=self.ms)
        # Likes sit in the entry ciphertext. Give their inline increment without double-counting it.
        plain = sealing.seal(self.keys, "entry", entry, {**body, "likes": {}})
        self.like_bytes += len(entry["payload_cipher"]) - len(plain)
        self.likes += likes
        request = str(uuid4())
        if actor:
            if not post:
                self._insert("auto_post", post_id=root, touched=int(touched))
                self.pages.append((seq, self.ms))
            receipt = dict(fingerprint="auto:" + request, automatic=True, character_id=actor,
                           terminal_error="", usage=COST, post_id=root)
            operation = "generate"
            self._insert("auto_call", request_id=request, seq=self._seq(), player=int(to_player))
        else:
            if not post:
                self._insert("player_post", post_id=uid, player=1)
            params = {"request_id": request, "text": body["text"]}
            payload = heim.Comment(post_id=post, reply_to=reply, **params) if post else heim.Post(**params)
            receipt = dict(fingerprint=fingerprint(payload), entry_id=uid)
            operation = "comment" if post else "post"
        self._insert("request", receipt, request_id=request, status="completed",
                     operation=operation, started_ms=self.ms)
        self.ms += 300_000
        return uid

    def day(self, index, rows):
        self.rows = rows
        start = int(START.timestamp() * 1000) + index * DAY_MS
        self.latest = []
        active, weekly = self.profile == "active", self.profile == "weekly"
        saved = 6 if self.profile == "saved" else int(active or weekly and index % 7 == 0)
        # Use six distinct actors and 10 comments. The normal-day own budget is fully used.
        for pos, count in enumerate((2, 2, 1, 2, 1, 2)):
            self.ms = start + (1 + pos * 4) * 3_600_000 + 900_000
            n = index * 6 + pos
            root = self._entry(ACTORS[n % 22], likes=5 + n % 2, touched=(active or weekly) and not pos)
            self.latest.append(root)
            if pos < saved:
                self._insert("favorite", post_id=root, created_ms=self.ms)
            previous = None
            for j in range(count):
                previous = self._entry(ACTORS[(n + j + 1) % 22], root, previous if j == 1 else None)
        if not active and not weekly:
            return
        self.ms = start + 22 * 3_600_000
        if active or index % 7 == 0:
            self.last_player = self._entry("", likes=6)
            for j in range(2 + int(index % 10 < 3)):
                self._entry(ACTORS[j], self.last_player, to_player=True)
        for j in range(4 if active else 1):
            post = self.latest[0] if j == 0 else self.last_player
            comment = self._entry("", post)
            self._entry(ACTORS[j + 4], post, comment, to_player=True)
            if j == 0 and (active or index % 10 < 3):
                self._entry(ACTORS[9], post, comment, to_player=True)

    def live(self, db, accounts):
        """Only unclaimed tasks remain. A completed call has its own enduring receipt."""
        feed = Feed(db, accounts, self.session)
        feed.query("""INSERT INTO acct_heim_cursor (account_id,seq) VALUES (:a,:seq)
            ON CONFLICT (account_id) DO UPDATE SET seq=excluded.seq""", seq=self.seq)
        grant = auto_grants.default()
        grant.update(enabled=True, grant_id=self.grant_id, session_id=self.session.session_id,
                     notice_version=auto_grants.NOTICE, provider=LINE.provider, model=LINE.model,
                     binding="a" * 64, expires_ms=feed.now + DAY_MS, issued_ms=feed.now - 29 * DAY_MS,
                     failures=0, last_open_ms=feed.now, last_tick=feed.now, cutoff=feed.now, left=8,
                     day=accounts.now().date().isoformat(),
                     last_posts={cid: (accounts.now().date() - timedelta(days=i // 6)).isoformat()
                                 for i, cid in enumerate(ACTORS)})
        auto_grants.save(feed, grant)
        for family in ("page", "schedule"):
            feed.query(f"DELETE FROM acct_heim_{family} WHERE account_id=:a")
        # One recent feed pagination boundary per day, on a seven-day TTL.
        for seq, stamp in self.pages[-42::6]:
            feed.query("""INSERT INTO acct_heim_page (account_id,seq,created_ms,expires_ms)
                VALUES (:a,:s,:stamp,:expires)""", s=seq, stamp=stamp, expires=stamp + 7 * DAY_MS)
        for i in range(6):
            stamp = feed.now + (1 + i * 4) * 3_600_000
            auto_queue._queue(feed, plan._task(self.rng, "post", ACTORS[i], stamp, topic="schedule"))
        for i in range(8):
            task = plan._task(self.rng, "like" if i < 6 else "comment", ACTORS[i + 3],
                              feed.now + (i + 1) * 300_000, post_id=self.latest[i % 3])
            auto_queue._queue(feed, task)
        if self.last_player:
            auto_queue._queue(feed, plan._task(self.rng, "comment", ACTORS[-1], feed.now + 600_000,
                                               post_id=self.last_player, player=True))


def _copy(db, rows):
    with db.connection.driver_connection.cursor() as cursor:
        for kind in ("entry", "notice", "request", "auto_call", "auto_post", "player_post", "favorite"):
            if not rows[kind]:
                continue
            columns = tuple(rows[kind][0])
            with cursor.copy(f"COPY acct_heim_{kind} ({','.join(columns)}) FROM STDIN") as stream:
                for row in rows[kind]:
                    stream.write_row([row[key] for key in columns])


def dump_bytes(cluster, profile, family, engine):
    """Measure a custom archive of these tables. No archive is kept."""
    directory, tools = cluster
    with engine.begin() as db:
        identity = db.execute(text("""SELECT current_setting('data_directory'),host(inet_server_addr()),
            inet_server_port(),current_user,current_database(),current_setting('fsync')""")).one()
        _check_isolated(directory, tools, identity)
        schema = db.exec_driver_sql("SELECT current_schema()").scalar_one()
        if schema != "measure_" + profile or not tables(db, family):
            raise RuntimeError("invalid sizing schema")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}
    dest = directory / f"{profile}.dump"
    try:
        subprocess.run([str(tools / "bin/pg_dump.exe"), "-w", "-h", "127.0.0.1", "-p", str(PORT),
                        "-U", USER, "-d", "postgres", "--format=custom",
                        "--strict-names", "-t", f"{schema}.acct_{family}_*", "-f", str(dest)],
                       check=True, env=env, timeout=120)
        return dest.stat().st_size
    finally:
        dest.unlink(missing_ok=True)


def expire(engine, accounts, mode):
    purge, options = (expire_world, {}) if mode == "world" else (expire_heim, {"keys": accounts.keys})
    total = 0
    while True:
        with engine.begin() as db:
            deleted = purge(db, accounts.now_ms(), 100, **options)
        total += deleted
        if deleted < 100:
            return total


def heim_data(engine, accounts, sessions, profile, advance, measure):
    timelines = [Timeline(accounts.keys, session, profile) for session in sessions]
    empty = snapshot(engine, "heim")
    result = {"before": empty}
    baseline, removed = measure(), 0
    for day in range(90):
        advance(day + 1)
        with engine.begin() as db:
            rows = defaultdict(list)
            for timeline in timelines:
                timeline.day(day, rows)
            _copy(db, rows)
            if (day + 1) % 30 == 0:
                for timeline in timelines:
                    timeline.live(db, accounts)
        if day == 89:
            result["day90_before_pruning"] = delta(empty, snapshot(engine, "heim"), len(sessions), 90)
        removed += expire(engine, accounts, "heim")
        if (day + 1) % 30:
            continue
        name = f"day{day + 1}"
        result[name] = delta(empty, snapshot(engine, "heim"), len(sessions), day+1)
        result[name]["dump_bytes_per_account"] = (measure() - baseline) / len(sessions)
        result[name].update(likes=sum(item.likes for item in timelines),
                            inline_like_cipher_bytes=sum(item.like_bytes for item in timelines),
                            expired_roots_per_account=removed / len(sessions))
    compact(engine, "heim")
    result["day90_compact"] = delta(empty, snapshot(engine, "heim"), len(sessions), 90)
    with engine.begin() as db:
        result["day90_compact"]["receipts"] = dict(db.execute(text(
            "SELECT operation,count(*) FROM acct_heim_request GROUP BY operation")).all())
    advance(121)
    expire(engine, accounts, "heim")
    result["day121_idle"] = delta(empty, snapshot(engine, "heim"), len(sessions), 121)
    return result


def world_month(engine, accounts, sessions, path, advance, begin):
    """Use the real public transaction path, moderation transitions and a no-op sender."""
    count = len(sessions)
    lengths = ASSUMPTIONS["world"]["chars"]

    def act(i, operation, payload):
        return transact(accounts, sessions[i % count], operation, payload, path)

    if not begin:
        for i in range(count):
            act(i, Square.accept, world.Accept(version=rules.VERSION, accepted=True))
            act(i, Square.profile, world.Profile(nickname=f"合成玩家{i:04d}"))
    posts = {}
    for day in range(4):
        advance(begin + day + 1)
        expire(engine, accounts, "world")
        for i in range(count):
            payload = world.Post(request_id=str(uuid4()), title=prose(lengths["title"]),
                                 text=prose(lengths["post"]))
            posts[i, day] = act(i, Square.publish, payload)["post"]["post_id"]

    previous = {}
    for day in range(20):
        advance(begin + 7 + day)
        batch = []
        for i in range(count):
            post = posts[(i + day % 5 + 1) % count, day // 5]
            parent = previous[post] if day % 5 in (2, 4) else None
            body = world.Comment(request_id=str(uuid4()), post_id=post,
                                 text=prose(lengths["comment"]), reply_to=parent)
            comment = act(i, Square.publish, body)["post"]["comments"][-1]["comment_id"]
            previous[post] = comment
            batch.append((post, comment))
            act(i, Square.like, world.Like(post_id=post, liked=True))
        for i, (post, comment) in enumerate(batch):
            act(i + 1, Square.like, world.Like(post_id=post, comment_id=comment, liked=True))

    advance(begin + 28)
    for i in range(0, count, 4):
        group = (i // 4) % 4
        reason = ("politics", "illegal", "spam", "sexual")[group]
        report = world.Report(post_id=posts[i, 0], reason=reason, text=prose(lengths["report"]))
        case = act(i + 1, moderation.report, report)["case_id"]
        action = ("dismiss", "dismiss", "warn", "mute_7d")[group]
        review(accounts, moderation.decide, world.Decision(case_id=case, action=action,
               text=prose(lengths["decision"])))
        if group == 3:
            act(i, moderation.appeal, world.Appeal(case_id=case, text=prose(lengths["appeal"])))
            review(accounts, moderation.decide, world.Decision(case_id=case, action="restore",
                   text=prose(lengths["decision"])))
    queued = snapshot(engine, "world")
    mail = WorldMailer(engine, "synthetic@example.test", "owner@example.test", lambda _: None)
    while mail.run_once(now_ms=accounts.now_ms()):
        pass
    advance(begin + 30)
    return queued


def world_data(engine, accounts, sessions, path, advance, measure):
    empty = snapshot(engine, "world")
    result = {"before": empty}
    baseline = measure()
    for begin in range(0, 90, 30):
        # Keep the same synthetic players. New months need fresh valid sessions,
        # just as when a returning player signs in again after expiry.
        if begin:
            with engine.begin() as db:
                fresh = [accounts._session(db, s.account_id, "web", "synthetic", accounts.now_ms())
                         for s in sessions]
            sessions = [accounts.resolve(login.token) for login in fresh]
        queued = world_month(engine, accounts, sessions, path, advance, begin)
        if not begin:
            result["day30_queued"] = delta(empty, queued, len(sessions), 30)
        day = delta(empty, snapshot(engine, "world"), len(sessions), begin+30)
        day["dump_bytes_per_account"] = (measure() - baseline) / len(sessions)
        result[f"day{begin+30}"] = day
    compact(engine, "world")
    result["day90_compact"] = delta(empty, snapshot(engine, "world"), len(sessions), 90)
    advance(121)
    expire(engine, accounts, "world")
    result["day121_idle"] = delta(empty, snapshot(engine, "world"), len(sessions), 121)
    return result


def run(bin_path, count):
    if not (16 <= count <= 128 and count % 16 == 0):
        raise ValueError("use a multiple of 16 between 16 and 128")
    result = {"revision": REVISION, "accounts_per_profile": count, "assumptions": ASSUMPTIONS,
              "measurement": "all day values are deltas from empty tables, including indexes",
              "method": "Heim synthetic final encrypted rows and real prune; world real service methods",
              "dump": "increment from empty pg_dump -Fc for each profile before restic",
              "excludes": ["WAL", "account and login tables", "backups", "non-circle data",
                           "vacuum workspace"]}
    with local_cluster(bin_path) as cluster:
        terms = cluster[0] / "synthetic-terms.json"
        terms.write_text(json.dumps({"version": 1, "terms": {
            "politics": ["样本甲"], "sexual": ["样本乙"], "illegal": ["样本丙"], "self_harm": ["样本丁"]}}),
            encoding="utf-8")
        for profile in ("reader", "weekly", "active", "saved", "world"):
            print("Measuring " + profile, file=sys.stderr, flush=True)
            with database(cluster, profile) as engine:
                with engine.connect() as db:
                    result["server"] = db.exec_driver_sql("SHOW server_version").scalar_one()
                    result["block_size"] = int(db.exec_driver_sql("SHOW block_size").scalar_one())
                now = START

                def advance(day):
                    nonlocal now
                    now = START + timedelta(days=day)

                keys = KeyRing({"synthetic": secrets.token_bytes(32)})
                accounts = AccountStore(engine, keys, clock=lambda: now)
                sessions = player_sessions(accounts, count)
                def measure():
                    return dump_bytes(cluster, profile, "world" if profile == "world" else "heim", engine)

                if profile == "world":
                    result[profile] = world_data(engine, accounts, sessions, terms, advance, measure)
                else:
                    result[profile] = heim_data(engine, accounts, sessions, profile, advance, measure)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", required=True, type=Path)
    parser.add_argument("--accounts", type=int, default=16)
    parser.add_argument("--output", type=Path, help="New JSON file, otherwise stdout")
    args = parser.parse_args()
    report = json.dumps(run(args.postgres_bin, args.accounts), ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as target:
            target.write(report)
    else:
        sys.stdout.write(report)


if __name__ == "__main__":
    main()
