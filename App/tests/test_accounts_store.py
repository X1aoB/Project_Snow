"""Account rows on SQLite. ``test_accounts_sync_postgres.py`` runs the same cases on real PostgreSQL."""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.pool import StaticPool

from backend.snow_app.accounts import keys
from backend.snow_app.accounts.keys import KeyRing, KeyRingError, hash_password, verify_password
from backend.snow_app.accounts.runtime import create_local_schema
from backend.snow_app.accounts.store import AccountError, AccountStore, normalize_email
from backend.snow_app.public_security import is_valid_anonymous_id, new_anonymous_id, subject_hash

OLD_KEY, NEW_KEY = {"synthetic-1": b"1" * 32}, {"synthetic-2": b"2" * 32}


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 7, 12, tzinfo=UTC)

    def __call__(self):
        return self.now

    def pass_time(self, **delta):
        self.now += timedelta(**delta)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    create_local_schema(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def accounts(engine, clock):
    return AccountStore(engine, KeyRing(OLD_KEY), clock=clock)


def sign_up(accounts, email="someone@example.test", name="合成名字", **extra):
    """Open the account for this address with a code, or sign in with the same code when it already has one."""
    accounts._clock.pass_time(minutes=1)  # codes for one address are at least a minute apart
    code = accounts.start_code(email)
    try:
        return accounts.register(email, name, "synthetic password 1", challenge_id=code.challenge_id, code=code.code,
                                 platform="web", label="合成浏览器", **extra)
    except AccountError as error:
        if error.code != "email_taken":
            raise
    extra.pop("adopt_subject", None)
    return accounts.sign_in_with_code(code.challenge_id, code.code, platform="web", label="合成浏览器", **extra)


def refused(code, call, *args, **kwargs):
    with pytest.raises(AccountError) as caught:
        call(*args, **kwargs)
    assert caught.value.code == code


def stored_text(engine, prefix="acct_"):
    """Everything in the account tables, as one string to search for values that must not be there."""
    with engine.connect() as db:
        return "\n".join(str(tuple(row)) for table in inspect(db).get_table_names() if table.startswith(prefix)
                         for row in db.execute(text(f"SELECT * FROM {table}")))


def test_room_schedule_is_private_and_stale_devices_cannot_turn_it_back_on(accounts):
    from uuid import uuid4

    user, other = sign_up(accounts).account_id, sign_up(accounts, "second@example.test").account_id
    room = str(uuid4())
    choose = accounts.set_group_speech
    choose(user, "all", True, False, 0, 0)
    choose(user, room, True, False, 120, 0)
    choice = choose(user, room, False, True, 120, 1)
    refused("group_speech_conflict", choose, user, room, True, False, 120, 1)
    assert accounts.group_speech(user, room)[room] == choice
    assert choice["muted"] and not choice["enabled"] and choice["revision"] == 2
    assert set(accounts.group_speech(user, str(uuid4()))) == {"all"}
    assert not accounts.group_speech(other)


def test_auto_voice_preference_and_uncertain_dispatch_follow_the_account(accounts, clock):
    from types import SimpleNamespace
    from uuid import uuid4

    a, b = sign_up(accounts).account_id, sign_up(accounts, "second@example.test").account_id
    assert accounts.voice_setting(a) == {"enabled": None, "revision": 0}
    choose = accounts.set_voice_setting
    assert choose(a, False, 0) == {"enabled": False, "revision": 1}
    refused("voice_conflict", choose, a, True, 0)
    ask = SimpleNamespace(character_id="test", voice_id="synthetic", request_id=str(uuid4()),
                          utterance_index=1, delivery_id=str(uuid4()), automatic=True, manual_copy=False,
                          reviewed_attempt="")
    reserve = accounts.reserve_speech
    refused("voice_automatic_off", reserve, a, ask)
    assert not reserve(b, ask)
    assert choose(a, True, 1)["enabled"] and not reserve(a, ask)
    first = ask.delivery_id
    ask.delivery_id = str(uuid4())
    assert reserve(a, ask) == first
    ask.automatic, ask.manual_copy = False, True
    assert reserve(a, ask) == first  # explicit taps cannot override an uncertain dispatch
    ask.reviewed_attempt = first
    assert not reserve(a, ask)
    assert reserve(a, ask) == ask.delivery_id
    accounts.finish_speech(a, ask)
    ask.delivery_id, ask.reviewed_attempt = str(uuid4()), ""
    assert not reserve(a, ask)  # a deliberate copy on another device, after success
    clock.pass_time(days=31)
    assert accounts.cleanup()["acct_voice_dispatch"] == 2
    assert accounts.voice_setting(a)["enabled"] and accounts.voice_setting(b)["enabled"] is None


def test_one_address_is_one_account_and_nothing_identifying_is_stored_in_clear(accounts, engine):
    first = sign_up(accounts, "Some.One@Example.test")
    again = sign_up(accounts, "  some.one@EXAMPLE.TEST ")
    assert (first.created, again.created) == (True, False)
    assert first.account_id == again.account_id and first.token != again.token
    assert accounts.profile(first.account_id)["email"] == "some.one@example.test"
    accounts.set_password(first.account_id, "合成名字", "synthetic password 1")
    codes = accounts.issue_recovery_codes(first.account_id)
    pending = accounts.start_code("other@example.test")
    subject = accounts.resolve(first.token).subject_id
    stored = stored_text(engine)
    for secret in (first.token, again.token, "some.one", "example.test", "合成名字", "synthetic password 1", subject,
                   codes[0], codes[0].replace("-", ""), f"'{pending.code}'"):
        assert secret not in stored


@pytest.mark.parametrize("value", ["", "nobody", "a@b", "a b@example.test", "a@exa mple.test", "@example.test",
                                   "a@-bad.test", "x" * 65 + "@example.test", "a@" + "long." * 60 + "test"])
def test_bad_addresses_are_refused(value):
    refused("email_invalid", normalize_email, value)


def test_wrong_codes_share_one_allowance_and_a_new_code_replaces_the_old(accounts, clock):
    code = accounts.start_code("someone@example.test")
    wrong = f"{(int(code.code) + 1) % 1_000_000:06d}"
    for _ in range(5):
        refused("code_wrong", accounts.sign_in_with_code, code.challenge_id, wrong, platform="web")
    refused("code_expired", accounts.sign_in_with_code, code.challenge_id, code.code, platform="web")

    refused("code_too_soon", accounts.start_code, "someone@example.test")
    clock.pass_time(minutes=1)
    older = accounts.start_code("someone@example.test")
    clock.pass_time(minutes=1)
    newer = accounts.start_code("someone@example.test")
    refused("code_expired", accounts.sign_in_with_code, older.challenge_id, older.code, platform="web")
    # Signing in tells an address without an account so, and leaves the code for signing up.
    refused("email_unregistered", accounts.sign_in_with_code, newer.challenge_id, newer.code, platform="web")
    assert accounts.register("someone@example.test", "合成名字", "synthetic password 1", challenge_id=newer.challenge_id,
                             code=f" {newer.code} ", platform="web").created
    refused("code_expired", accounts.sign_in_with_code, newer.challenge_id, newer.code, platform="web")


def test_replacing_or_retiring_a_code_cancels_only_its_queued_delivery(accounts, engine, clock):
    def pending():
        with engine.connect() as db:
            return set(db.execute(text("SELECT mail_id FROM acct_mail")).scalars())

    other = accounts.start_code("other@example.test", mail=True)
    email = "delayed@example.test"
    first = accounts.start_code(email, mail=True)
    refused("code_too_soon", accounts.start_code, email, mail=True)
    assert pending() == {first.challenge_id, other.challenge_id}
    clock.pass_time(minutes=1)
    second = accounts.start_code(email, mail=True)
    assert pending() == {second.challenge_id, other.challenge_id}
    refused("code_expired", accounts.check_registration, email, first.challenge_id, first.code)
    wrong = f"{(int(second.code) + 1) % 1_000_000:06d}"
    for _ in range(5):
        refused("code_wrong", accounts.check_registration, email, second.challenge_id, wrong)
    assert pending() == {other.challenge_id}
    clock.pass_time(minutes=1)
    final = accounts.start_code(email, mail=True)
    accounts.register(email, "合成名字", "synthetic password 1", challenge_id=final.challenge_id, code=final.code, platform="web")
    assert pending() == {other.challenge_id}


def test_a_code_lasts_ten_minutes(accounts, clock):
    code = accounts.start_code("someone@example.test")
    clock.pass_time(minutes=10)
    refused("code_expired", accounts.sign_in_with_code, code.challenge_id, code.code, platform="web")
    assert {table: n for table, n in accounts.cleanup().items() if n} == {"acct_challenge": 1}


def test_linking_an_address_needs_its_own_code_and_cannot_take_one_in_use(accounts):
    owner = sign_up(accounts, "taken@example.test")
    other = sign_up(accounts, "other@example.test")
    refused("identity_taken", accounts.link_email, other.account_id,
            *vars_of(accounts.start_code("taken@example.test", link_account=other.account_id)))
    sign_in = accounts.start_code("free@example.test")
    refused("code_expired", accounts.link_email, other.account_id, *vars_of(sign_in))
    link = accounts.start_code("free@example.test", link_account=other.account_id)
    refused("code_expired", accounts.sign_in_with_code, *vars_of(link), platform="web")
    refused("code_expired", accounts.link_email, owner.account_id, *vars_of(link))

    for address in ("free@example.test", "changed@example.test"):
        accounts.link_email(other.account_id, *vars_of(accounts.start_code(address, link_account=other.account_id)))
        assert accounts.profile(other.account_id)["email"] == address
    assert sign_up(accounts, "changed@example.test").account_id == other.account_id
    assert sign_up(accounts, "free@example.test").created  # released by the change
    assert accounts.profile(owner.account_id)["email"] == "taken@example.test"


def vars_of(code):
    return code.challenge_id, code.code


def test_registration_race_leaves_the_code_ready_to_sign_in(accounts, engine, monkeypatch):
    # Reproduce READ COMMITTED seeing the winning sign-up between the two email lookups.
    address = "raced@example.test"
    winner = sign_up(accounts, address)
    accounts._clock.pass_time(minutes=1)
    sent = accounts.start_code(address)
    lookup = accounts._identity
    seen = []

    def another_signup_committed(db, kind, value):
        if kind == "email" and value == address and not seen:
            seen.append(True)
            return None
        return lookup(db, kind, value)

    monkeypatch.setattr(accounts, "_identity", another_signup_committed)
    attempt = partial(accounts.register, challenge_id=sent.challenge_id, code=sent.code)
    refused("email_taken", attempt, address, "第二个名字", "synthetic password 2", platform="web")
    assert accounts.sign_in_with_code(sent.challenge_id, sent.code, platform="web").account_id == winner.account_id
    with engine.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM acct_account")).scalar_one() == 1


def test_an_address_signs_in_with_its_password_and_names_may_repeat(accounts):
    made = sign_up(accounts, "Some@Example.test", name="Ｓｎｏｗ  分析员")
    assert accounts.profile(made.account_id)["username"] == "Snow 分析员"  # folded width and spaces, case kept
    twin = sign_up(accounts, "twin@example.test", name="Snow 分析员")
    assert twin.created and twin.account_id != made.account_id
    assert accounts.sign_in_with_password("some@example.test", "synthetic password 1", platform="web").account_id == made.account_id
    for name, password in (("some@example.test", "synthetic password 2"), ("nobody@example.test", "synthetic password 1"),
                           ("Snow 分析员", "synthetic password 1"), ("?", "x")):
        refused("password_wrong", accounts.sign_in_with_password, name, password, platform="web")
    sent = accounts.start_code("third@example.test")
    with_code = partial(accounts.register, challenge_id=sent.challenge_id, code=sent.code)
    refused("email_taken", accounts.register, "SOME@example.test", "名字", "synthetic password 3", check_code=False, platform="web")
    refused("password_length", with_code, "third@example.test", "short", "1234567", platform="web")
    refused("username_invalid", with_code, "third@example.test", "a@b", "synthetic password 1", platform="web")
    refused("username_invalid", with_code, "third@example.test", "x" * 25, "synthetic password 1", platform="web")
    refused("platform_invalid", with_code, "third@example.test", "名字", "synthetic password 1", platform="fridge")
    refused("code_wrong", with_code, "fourth@example.test", "名字", "synthetic password 1", platform="web")
    assert with_code("third@example.test", "名字", "synthetic password 1", platform="web").created  # nothing used it up
    accounts.set_password(made.account_id, "", "synthetic password 4")
    assert accounts.profile(made.account_id)["username"] == "Snow 分析员"  # an empty name keeps the name
    refused("password_wrong", accounts.sign_in_with_password, "some@example.test", "synthetic password 1", platform="web")
    assert accounts.sign_in_with_password("some@example.test", "synthetic password 4", platform="web")
    # A unique name from before 12-09 still signs in.
    with accounts._begin() as db:
        accounts._add_identity(db, twin.account_id, "username", "oldname", accounts.now_ms())
    assert accounts.sign_in_with_password("OldName", "synthetic password 1", platform="web").account_id == twin.account_id


def test_password_hashes_are_salted_and_unicode_equivalent(monkeypatch):
    # conftest.py lowers the cost for every other test. This one uses the cost that ships.
    shipped = re.search(r"^_SCRYPT = \((\d+), (\d+), (\d+)\)$", Path(keys.__file__).read_text(encoding="utf8"), re.M)
    monkeypatch.setattr(keys, "_SCRYPT", tuple(map(int, shipped.groups())))
    first, second = hash_password("密码 ｐａｓｓ"), hash_password("密码 ｐａｓｓ")
    assert first.startswith("scrypt$15$8$1$")
    assert first != second and verify_password("密码 pass", first) and verify_password("密码 pass", second)
    assert not verify_password("密码 Pass", first) and not verify_password("密码 pass", None)


def test_recovery_codes_work_once_and_a_new_set_retires_the_old(accounts):
    account = sign_up(accounts).account_id
    old = accounts.issue_recovery_codes(account)
    codes = accounts.issue_recovery_codes(account)
    assert len(set(codes)) == 8 and all(len(code) == 19 for code in codes)
    refused("recovery_code_wrong", accounts.sign_in_with_recovery_code, old[0], platform="web")
    assert accounts.sign_in_with_recovery_code(codes[0].lower().replace("-", " "), platform="web").account_id == account
    refused("recovery_code_wrong", accounts.sign_in_with_recovery_code, codes[0], platform="web")
    refused("recovery_code_wrong", accounts.sign_in_with_recovery_code, "", platform="web")
    assert accounts.profile(account)["recovery_codes_left"] == 7


def test_a_passkey_whose_counter_went_back_is_refused(accounts):
    account = sign_up(accounts).account_id
    accounts.add_passkey(account, "synthetic-credential", "synthetic-key", 5, "手机")
    refused("passkey_exists", accounts.add_passkey, account, "synthetic-credential", "synthetic-key", 5, "手机")
    assert accounts.passkey("synthetic-credential")["public_key"] == "synthetic-key"
    assert accounts.sign_in_with_passkey("synthetic-credential", 6, platform="android").account_id == account
    for count in (6, 4, 0):
        refused("passkey_rejected", accounts.sign_in_with_passkey, "synthetic-credential", count, platform="android")
    accounts.add_passkey(account, "counterless", "synthetic-key", 0, "")
    for _ in range(2):  # many platforms always report zero
        assert accounts.sign_in_with_passkey("counterless", 0, platform="web").account_id == account
    refused("passkey_rejected", accounts.sign_in_with_passkey, "unknown", 1, platform="web")


def test_a_remembered_device_stays_signed_in_thirty_days_and_no_longer(accounts, clock):
    token = sign_up(accounts).token
    for _ in range(5):
        clock.pass_time(days=5)
        assert accounts.resolve(token)  # used every few days
    clock.pass_time(days=4, hours=23)
    assert accounts.resolve(token)
    clock.pass_time(hours=2)  # day 30 has passed: using it all month did not make it last longer
    assert accounts.resolve(token) is None

    token = sign_up(accounts, remember=False).token
    clock.pass_time(hours=23)
    assert accounts.resolve(token)
    clock.pass_time(hours=2)
    assert accounts.resolve(token) is None
    for value in ("", None, "sns1_short", "x" * 48, token + "x"):
        assert accounts.resolve(value) is None


def test_signing_out_elsewhere(accounts):
    here, there, third = sign_up(accounts), sign_up(accounts), sign_up(accounts)
    stranger = sign_up(accounts, "stranger@example.test")
    assert {row["session_id"] for row in accounts.sessions(here.account_id)} == {
        here.session_id, there.session_id, third.session_id}
    assert accounts.sign_out(stranger.account_id, there.session_id) == 0  # not this account's session
    assert accounts.sign_out(here.account_id, there.session_id) == 1
    assert accounts.resolve(there.token) is None and accounts.resolve(third.token)
    assert accounts.sign_out(here.account_id, keep=here.session_id) == 1
    assert accounts.resolve(here.token) and accounts.resolve(third.token) is None and accounts.resolve(stranger.token)


def test_the_first_account_keeps_the_visitors_anonymous_subject(accounts):
    visitor = new_anonymous_id()
    first = accounts.resolve(sign_up(accounts, adopt_subject=visitor).token)
    second = accounts.resolve(sign_up(accounts, "second@example.test", adopt_subject=visitor).token)
    assert first.subject_id == visitor and second.subject_id != visitor
    assert is_valid_anonymous_id(second.subject_id)
    with accounts.engine.connect() as db:
        stored = set(db.execute(text("SELECT subject_hash FROM acct_account")).scalars())
    assert stored == {subject_hash(first.subject_id), subject_hash(second.subject_id)}
    assert accounts.resolve(sign_up(accounts, "third@example.test", adopt_subject="forged value").token)


def test_closing_has_a_cooling_off_period_then_removes_every_row(accounts, engine, clock):
    leaving = sign_up(accounts, "leaving@example.test")
    accounts.issue_recovery_codes(leaving.account_id)
    accounts.add_passkey(leaving.account_id, "synthetic-credential", "synthetic-key", 0, "手机")
    accounts.start_code("leaving@example.test", link_account=leaving.account_id)
    undecided = sign_up(accounts, "undecided@example.test")
    due = accounts.close(leaving.account_id)
    accounts.close(undecided.account_id)
    clock.pass_time(days=6)
    assert accounts.close(leaving.account_id) == due  # asking twice does not delay it
    assert accounts.purge_due() == 0 and accounts.resolve(leaving.token).closing
    accounts.reopen(undecided.account_id)
    clock.pass_time(days=2)
    assert accounts.purge_due() == 1
    assert accounts.resolve(leaving.token) is None and not accounts.resolve(undecided.token).closing
    assert leaving.account_id not in stored_text(engine)
    refused("account_missing", accounts.close, leaving.account_id)


def test_an_account_reopened_while_others_are_being_deleted_survives(accounts, clock):
    first, second = sign_up(accounts, "first@example.test"), sign_up(accounts, "second@example.test")
    accounts.close(first.account_id)
    clock.pass_time(minutes=1)
    accounts.close(second.account_id)
    clock.pass_time(days=8)

    def reopen_second(db, account_id):
        db.execute(text("UPDATE acct_account SET status='active',purge_after_ms=NULL WHERE account_id=:a"),
                   {"a": second.account_id})

    assert accounts.purge_due(reopen_second) == 1
    assert accounts.resolve(first.token) is None and accounts.resolve(second.token)


def test_replacing_the_host_key_keeps_every_way_in(accounts, engine, clock):
    old = sign_up(accounts)  # address, a name that may repeat, password
    legacy = sign_up(accounts, "legacy@example.test")
    with accounts._begin() as db:  # and an account whose unique name was given before 12-09
        accounts._add_identity(db, legacy.account_id, "username", "name", accounts.now_ms())
    recovery = accounts.issue_recovery_codes(old.account_id)
    subject = accounts.resolve(old.token).subject_id
    both = AccountStore(engine, KeyRing({**NEW_KEY, **OLD_KEY}), clock=clock)
    assert not sign_up(both).created  # found under the older key
    other = sign_up(both, "other@example.test").account_id
    link = both.start_code("someone@example.test", link_account=other)
    refused("identity_taken", both.link_email, other, link.challenge_id, link.code)
    # Two accounts and four identities were sealed under the old key.
    assert both.reseal(limit=1) == 2 and both.reseal() == 4 and both.reseal() == 0
    new = AccountStore(engine, KeyRing(NEW_KEY), clock=clock)
    assert new.resolve(old.token).subject_id == subject
    assert not sign_up(new).created and new.profile(old.account_id)["email"] == "someone@example.test"
    assert new.profile(old.account_id)["username"] == new.profile(other)["username"] == "合成名字"
    assert new.sign_in_with_password("someone@example.test", "synthetic password 1", platform="web").account_id == old.account_id
    assert new.sign_in_with_password("name", "synthetic password 1", platform="web").account_id == legacy.account_id
    refused("password_wrong", new.sign_in_with_password, "合成名字", "synthetic password 1", platform="web")
    assert new.sign_in_with_recovery_code(recovery[0], platform="web").account_id == old.account_id


def test_a_sealed_value_only_opens_in_its_own_row(accounts, engine):
    first, second = sign_up(accounts), sign_up(accounts, "second@example.test")
    with engine.begin() as db:
        db.execute(text("UPDATE acct_account SET subject_cipher=(SELECT subject_cipher FROM acct_account "
                        "WHERE account_id=:from_id) WHERE account_id=:to_id"),
                   {"from_id": first.account_id, "to_id": second.account_id})
    assert accounts.resolve(first.token)
    with pytest.raises(KeyRingError):
        accounts.resolve(second.token)


@pytest.mark.parametrize("keys", [{}, {"short": b"1" * 31}, {"": b"1" * 32}, {"x" * 17: b"1" * 32}])
def test_bad_key_rings_are_refused_and_never_printed(keys):
    with pytest.raises(ValueError):
        KeyRing(keys)
    assert "1111" not in repr(KeyRing(OLD_KEY))
    assert KeyRing(OLD_KEY).digest("email", "a@example.test") != KeyRing(NEW_KEY).digest("email", "a@example.test")


def test_voice_collection_is_sealed_isolated_revocable_and_versioned(accounts, engine, clock):
    aid = sign_up(accounts).account_id
    second = sign_up(accounts, "guest@example.test", "另一位").account_id
    key = "synthetic-private-voice"
    line = accounts.put_voice(aid, api_key=key, lifetime_ms=30 * 86400000)
    handle = line["credential"]
    kept = {"kept": "synthetic-selected", "hand": [], "paused": False}
    changed = accounts.change_voice(aid, handle, 0, "character", kept)
    assert accounts.voice(aid) == changed
    assert accounts.voice(second) is None
    assert accounts.voice_key(aid, handle, selection=("character", kept["kept"])) == key
    with engine.connect() as db:
        data = str(db.execute(text("SELECT * FROM acct_voice")).first())
        assert "synthetic-private" not in data and kept["kept"] not in data
    with pytest.raises(AccountError, match="line_expired"):
        accounts.voice_key(second, handle)
    with pytest.raises(AccountError, match="voice_conflict"):
        accounts.change_voice(aid, handle, 0, "character", {})
    accounts.change_voice(aid, handle, 1, "character", {**kept, "paused": True})
    with pytest.raises(AccountError, match="voice_not_kept"):
        accounts.voice_key(aid, handle, selection=("character", kept["kept"]))
    rotated = AccountStore(engine, KeyRing({**NEW_KEY, **OLD_KEY}), clock=clock)
    assert rotated.reseal() > 0 and rotated.reseal() == 0
    assert rotated.voice_key(aid, handle) == key
    rotated.save_line(aid, provider="other", secret={"api_key": "synthetic"}, retention="3d", lifetime_ms=3000)
    rotated.drop_line(aid)
    assert rotated.voice_key(aid, handle) == key
    clock.pass_time(days=30)
    assert rotated.voice(aid) is None and rotated.cleanup()["acct_voice"] == 1


def test_voice_link_follows_only_the_chosen_line(accounts):
    aid = sign_up(accounts).account_id
    args = dict(provider="dashscope", secret={"api_key": "synthetic-chat"}, retention="2h", lifetime_ms=7200000)
    line = accounts.save_line(aid, **args)
    link = accounts.put_voice(aid, linked_line=line["line_id"])
    assert link["linked"] and accounts.voice_key(aid, link["credential"]) == "synthetic-chat"
    accounts.save_line(aid, **args)
    assert accounts.voice(aid) is None
    with pytest.raises(AccountError, match="line_expired"):
        accounts.voice_key(aid, link["credential"])
    accounts.put_voice(aid, api_key="synthetic-separate", lifetime_ms=500)
    accounts.drop_line(aid, withdraw_consent=True)
    assert accounts.voice(aid) is None
