"""Account rows. Every public method is one short transaction; none of them sends mail or logs a value.

The caller delivers one-time codes, applies rate limits and turns ``AccountError.code`` into a response.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import bindparam, inspect, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..public_security import is_valid_anonymous_id, new_anonymous_id, subject_hash
from ..public_store import PublicStoreUnavailable
from .keys import KeyRing, hash_password, verify_password

DAY_MS = 86_400_000
CODE_LIFETIME_MS = 10 * 60_000
CODE_ATTEMPTS = 5
CODE_INTERVAL_MS = 60_000
CONFIRM_WINDOW_MS = 15 * 60_000
DOCUMENTS = ("terms", "privacy", "key_hosting")
# 「记住本设备」keeps a device signed in for 30 days from signing in, however often it is used.
# Without it the cookie ends with the browser, and the session within a day.
REMEMBERED_MS = 30 * DAY_MS
UNREMEMBERED_MS = DAY_MS
CLOSE_GRACE_MS = 7 * DAY_MS
RECOVERY_CODES = 8
# No 0/O or 1/I: people copy these by hand.
RECOVERY_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


class AccountError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Code:
    """Returned once to the caller that delivers it. Only a keyed digest of ``code`` is stored."""
    challenge_id: str
    code: str
    expires_ms: int


@dataclass(frozen=True)
class SignIn:
    token: str
    session_id: str
    account_id: str
    created: bool


@dataclass(frozen=True)
class Session:
    session_id: str
    account_id: str
    # Takes the place of the anonymous cookie value, so state binding and limits need no second scheme.
    subject_id: str
    closing: bool
    # The one account in the administrator seat.
    admin: bool
    # Deleting data, changing how to sign in and moving money ask for a recent proof of identity.
    recently_confirmed: bool


def normalize_email(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).strip()
    local, at, domain = value.rpartition("@")
    try:
        domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError:
        domain = ""
    result = f"{local.casefold()}@{domain}"
    if (not at or not re.fullmatch(r"[^\s@\x00-\x1f\x7f]{1,64}", local) or len(result.encode()) > 254
            or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}", domain)):
        raise AccountError("email_invalid")
    return result


def normalize_username(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).strip().casefold()
    if not re.fullmatch(r"[\w-]{2,24}", value):
        raise AccountError("username_invalid")
    return value


def normalize_display_name(value: str) -> str:
    """What the account is called. 12-09: 「用户名不是必须非重复字段，邮箱是」, so it is shown, never used to sign in."""
    value = " ".join(unicodedata.normalize("NFKC", str(value or "")).split())
    if not 1 <= len(value) <= 24 or not re.fullmatch(r"[\w\-·・. ]+", value):
        raise AccountError("username_invalid")
    return value


def _check_password(value: str) -> str:
    if not isinstance(value, str) or not 8 <= len(value) <= 128:
        raise AccountError("password_length")
    return value


def _label(value: str) -> str:
    cleaned = "".join(c for c in unicodedata.normalize("NFKC", str(value or "")) if c.isprintable())
    return cleaned.strip()[:60] or "未命名设备"


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def hosted_line(db, account_id, session_id, now, version):
    """Read public line metadata and the live hosting decision under the account lock."""
    lock = " FOR UPDATE" if db.dialect.name == "postgresql" else ""
    row = db.execute(text("""SELECT l.line_id,l.provider,l.model,l.expires_ms,l.retention
        FROM acct_line l JOIN acct_session s ON s.account_id=l.account_id
        WHERE l.account_id=:a AND l.expires_ms>:now AND s.session_id=:s AND s.expires_ms>:now""" + lock),
        {"a": account_id, "s": session_id, "now": now}).mappings().first()
    if not row:
        return None, "line_expired"
    decisions = db.execute(text("""SELECT version,accepted_ms,withdrawn_ms FROM acct_consent
        WHERE account_id=:a AND document='key_hosting'""" + lock), {"a": account_id}).all()
    current = next((d for d in decisions if d.version == version), None)
    if current and current.withdrawn_ms is None:
        return {**row, "accepted_ms": current.accepted_ms}, ""
    # A previous version can be renewed only while its original authorization
    # is still live. This path never clears a withdrawal or creates a new line.
    if current is None and any(d.withdrawn_ms is None for d in decisions):
        return dict(row), "key_hosting_required"
    return None, "key_hosting_revoked"


class AccountStore:
    def __init__(self, engine: Engine, keys: KeyRing, *, clock: Callable[[], datetime] | None = None,
                 invalidate_letters: Callable[[Connection, str], None] | None = None):
        self._invalidate_letters = invalidate_letters
        self.engine = engine
        self.keys = keys
        self._clock = clock or (lambda: datetime.now(UTC))

    def now(self) -> datetime:
        return self._clock()

    def now_ms(self) -> int:
        return int(self.now().timestamp() * 1000)

    @contextmanager
    def _begin(self, conflict: str = "conflict") -> Iterator[Connection]:
        """One transaction. ``conflict`` names the error when a parallel request won a unique value."""
        try:
            with self.engine.begin() as db:
                yield db
        except IntegrityError as exc:
            raise AccountError(conflict) from exc
        except SQLAlchemyError as exc:
            raise PublicStoreUnavailable("account database operation failed") from exc

    @staticmethod
    def _rows(db: Connection, sql: str, **params):
        statement = text(sql)
        if "digests" in params:
            statement = statement.bindparams(bindparam("digests", expanding=True))
        return db.execute(statement, params).mappings()

    # ---- identities ----------------------------------------------------------------------------

    def _identity(self, db, kind: str, value: str):
        return self._rows(db, "SELECT * FROM acct_identity WHERE kind=:kind AND lookup_hash IN :digests",
                          kind=kind, digests=self.keys.digests(kind, value)).first()

    def _add_identity(self, db, account_id: str, kind: str, value: str, now: int, *, conflict="identity_taken") -> None:
        """Set or replace this account's address or name; someone else's stays theirs."""
        owner = self._identity(db, kind, value)
        if owner is not None and owner["account_id"] != account_id:
            raise AccountError(conflict)
        self._rows(db, "DELETE FROM acct_identity WHERE account_id=:a AND kind=:kind", a=account_id, kind=kind)
        self._rows(db, "INSERT INTO acct_identity (kind,lookup_hash,account_id,value_cipher,key_id,created_ms) "
                       "VALUES (:kind,:hash,:a,:cipher,:key,:now)",
                   kind=kind, hash=self.keys.digest(kind, value), a=account_id, key=self.keys.current, now=now,
                   cipher=self.keys.seal(kind, account_id, value.encode()))

    def _set_name(self, db, account_id: str, name: str, now: int) -> None:
        """The account's name. Its lookup value is keyed by the account, not by the name, so names may repeat
        and none of them signs in. Names given before 12-09 were unique; those rows keep their old lookup."""
        self._rows(db, "DELETE FROM acct_identity WHERE account_id=:a AND kind='username'", a=account_id)
        self._rows(db, "INSERT INTO acct_identity (kind,lookup_hash,account_id,value_cipher,key_id,created_ms) "
                       "VALUES ('username',:hash,:a,:cipher,:key,:now)",
                   hash=self.keys.digest("name", account_id), a=account_id, key=self.keys.current, now=now,
                   cipher=self.keys.seal("username", account_id, name.encode()))

    def _sign_in_identity(self, db, name: str):
        """The address, or a unique name from before 12-09."""
        try:
            return (self._identity(db, "email", normalize_email(name)) if "@" in str(name or "")
                    else self._identity(db, "username", normalize_username(name)))
        except AccountError:
            return None

    def _create(self, db, now: int, adopt_subject: str | None) -> str:
        """Open an account, keeping the visitor's anonymous subject when nobody else has it.

        Scene state, retained credentials and the daily schedule are bound to that subject, so they
        carry over without being re-signed.
        """
        subject = adopt_subject if adopt_subject and is_valid_anonymous_id(adopt_subject) else None
        if subject is None or self._rows(db, "SELECT 1 FROM acct_account WHERE subject_hash=:s",
                                         s=subject_hash(subject)).first():
            subject = new_anonymous_id()
        account_id = str(uuid4())
        self._rows(db, "INSERT INTO acct_account (account_id,subject_hash,subject_cipher,key_id,status,created_ms) "
                       "VALUES (:a,:hash,:cipher,:key,'active',:now)",
                   a=account_id, hash=subject_hash(subject), key=self.keys.current, now=now,
                   cipher=self.keys.seal("subject", account_id, subject.encode()))
        return account_id

    def _is_admin(self, db, account_id: str) -> bool:
        return self._rows(db, "SELECT 1 FROM acct_admin WHERE account_id=:a", a=account_id).first() is not None

    def appoint(self, name: str) -> None:
        """Give the only admin seat to the account with this address or user name, taking it from whoever had it.

        No route calls this. It needs the database owner, because the API's own role cannot write the table.
        """
        kind, value = ("email", normalize_email(name)) if "@" in name else ("username", normalize_username(name))
        with self._begin() as db:
            owner = self._identity(db, kind, value)
            if owner is None:
                raise AccountError("account_missing")
            self._rows(db, "INSERT INTO acct_admin (seat,account_id,since_ms) VALUES (1,:a,:now) ON CONFLICT (seat) "
                           "DO UPDATE SET account_id=EXCLUDED.account_id,since_ms=EXCLUDED.since_ms",
                       a=owner["account_id"], now=self.now_ms())
            # Reassignment must retire the independent grant even if the same
            # seat is returned within one clock tick. A pre-0029 DB has no grants.
            if inspect(db).has_table("acct_world_reviewer"):
                self._rows(db, "DELETE FROM acct_world_reviewer WHERE seat=1")

    def profile(self, account_id: str) -> dict:
        """What the account page shows. Addresses are opened only here, for their owner."""
        with self._begin() as db:
            account = self._rows(db, "SELECT * FROM acct_account WHERE account_id=:a", a=account_id).first()
            if account is None:
                raise AccountError("account_missing")
            admin = self._is_admin(db, account_id)
            names = {row["kind"]: self.keys.open(row["kind"], account_id, row["key_id"], row["value_cipher"]).decode()
                     for row in self._rows(db, "SELECT * FROM acct_identity WHERE account_id=:a", a=account_id)}
            count = {name: self._rows(db, f"SELECT count(*) AS n FROM {table} WHERE account_id=:a{extra}",
                                      a=account_id).one()["n"]
                     for name, table, extra in (("passkeys", "acct_passkey", ""), ("password", "acct_password", ""),
                                                ("recovery_codes", "acct_recovery_code", " AND used_ms IS NULL"))}
        return {"email": names.get("email"), "username": names.get("username"),
                "has_password": bool(count["password"]), "passkeys": count["passkeys"],
                "recovery_codes_left": count["recovery_codes"], "created_ms": account["created_ms"],
                "purge_after_ms": account["purge_after_ms"], "role": "admin" if admin else "user"}

    # ---- one-time codes ------------------------------------------------------------------------

    def start_code(self, email: str, *, link_account: str | None = None, mail: bool = False) -> Code:
        """Make a six-digit code. A newer code for the same address replaces the previous one.

        With ``mail`` the code is also queued, sealed, for the mail worker in the same transaction.
        """
        email, now = normalize_email(email), self.now_ms()
        result = Code(str(uuid4()), f"{secrets.randbelow(1_000_000):06d}", now + CODE_LIFETIME_MS)
        purpose, target = "link" if link_account else "sign_in", self.keys.digest("email", email)
        with self._begin() as db:
            prior = self._rows(db, "SELECT challenge_id FROM acct_challenge WHERE purpose=:purpose AND target_hash=:target",
                               purpose=purpose, target=target).first()
            # A separate cooldown check races a second request. The unique row
            # serializes both the initial insert and all subsequent replacements.
            issued = self._rows(db, "INSERT INTO acct_challenge (challenge_id,purpose,target_hash,target_cipher,key_id,code_hash,"
                                    "account_id,attempts,created_ms,expires_ms) "
                                    "VALUES (:id,:purpose,:target,:cipher,:key,:code,:account,0,:now,:expires) "
                                    "ON CONFLICT (purpose,target_hash) DO UPDATE SET challenge_id=EXCLUDED.challenge_id,"
                                    "target_cipher=EXCLUDED.target_cipher,key_id=EXCLUDED.key_id,code_hash=EXCLUDED.code_hash,"
                                    "account_id=EXCLUDED.account_id,attempts=0,created_ms=EXCLUDED.created_ms,"
                                    "expires_ms=EXCLUDED.expires_ms WHERE acct_challenge.created_ms<=:since "
                                    "RETURNING challenge_id",
                                id=result.challenge_id, purpose=purpose, account=link_account, target=target, key=self.keys.current,
                                cipher=self.keys.seal("challenge", result.challenge_id, email.encode()),
                                code=self.keys.digest("code", result.challenge_id + result.code), now=now,
                                expires=result.expires_ms, since=now - CODE_INTERVAL_MS).first()
            if not issued:
                raise AccountError("code_too_soon")
            if prior:
                # A failed delivery can still be waiting for its next attempt.
                self._rows(db, "DELETE FROM acct_mail WHERE mail_id=:id", id=prior["challenge_id"])
            if mail:
                # The letter says 「注册」 to an address without an account. Only its owner reads that; the answer to
                # the page is the same either way.
                act = purpose if link_account or self._identity(db, "email", email) is not None else "register"
                payload = json.dumps({"to": email, "code": result.code, "purpose": act}).encode()
                self._rows(db, "INSERT INTO acct_mail (mail_id,payload_cipher,key_id,next_ms,expires_ms) VALUES (:id,:c,:key,:now,:e)",
                           id=result.challenge_id, c=self.keys.seal("mail", result.challenge_id, payload), key=self.keys.current, now=now,
                           e=result.expires_ms)
        return result

    def _check_code(self, db, challenge_id: str, code: str, purpose: str, now: int, *, consume: bool = True):
        """Count the attempt first, so parallel guesses share one allowance. The right code works once."""
        row = self._rows(db, "UPDATE acct_challenge SET attempts=attempts+1 WHERE challenge_id=:id AND purpose=:purpose "
                             "AND expires_ms>:now AND attempts<:limit RETURNING *",
                         id=str(challenge_id), purpose=purpose, now=now, limit=CODE_ATTEMPTS).first()
        if row is None:
            return None, "code_expired"
        expected = self.keys.digest("code", row["challenge_id"] + str(code or "").strip(), row["key_id"])
        if not secrets.compare_digest(expected, row["code_hash"]):
            if row["attempts"] == CODE_ATTEMPTS:
                self._rows(db, "DELETE FROM acct_mail WHERE mail_id=:id", id=row["challenge_id"])
            return None, "code_wrong"
        if consume:
            self._rows(db, "DELETE FROM acct_challenge WHERE challenge_id=:id", id=row["challenge_id"])
            self._rows(db, "DELETE FROM acct_mail WHERE mail_id=:id", id=row["challenge_id"])
        else:
            # A correct first step must still work on the last allowed attempt. The row stays locked
            # until this transaction ends. Neither the expiry nor any earlier mistakes are reset.
            self._rows(db, "UPDATE acct_challenge SET attempts=attempts-1 WHERE challenge_id=:id", id=row["challenge_id"])
        email = self.keys.open("challenge", row["challenge_id"], row["key_id"], row["target_cipher"]).decode()
        return {"email": email, "account_id": row["account_id"]}, ""

    def check_registration(self, email: str, challenge_id: str, code: str) -> bool:
        """Prove the address before asking for a password. Only register/sign-in can consume the proof."""
        email = normalize_email(email)
        with self._begin() as db:
            proof, problem = self._check_code(db, challenge_id, code, "sign_in", self.now_ms(), consume=False)
            if proof and proof["email"] == email:
                return self._identity(db, "email", email) is None
        raise AccountError(problem or "code_wrong")

    def sign_in_with_code(self, challenge_id: str, code: str, *, platform: str, label: str = "",
                          remember: bool = True) -> SignIn:
        """Sign in with a code sent to the address. Signing up needs a name too (12-09), so an address
        without an account is told so, and the code, rolled back unused, still finishes signing up."""
        now = self.now_ms()
        with self._begin() as db:
            proof, problem = self._check_code(db, challenge_id, code, "sign_in", now)
            if proof:
                owner = self._identity(db, "email", proof["email"])
                if owner is None:
                    raise AccountError("email_unregistered")
                return self._session(db, owner["account_id"], platform, label, now, remember=remember)
        # Outside the transaction: a wrong guess must stay counted.
        raise AccountError(problem)

    def link_email(self, account_id: str, challenge_id: str, code: str) -> None:
        now = self.now_ms()
        with self._begin("identity_taken") as db:
            proof, problem = self._check_code(db, challenge_id, code, "link", now)
            if proof and proof["account_id"] == account_id:
                self._add_identity(db, account_id, "email", proof["email"], now)
                return
        raise AccountError(problem or "code_expired")

    # ---- name and password ---------------------------------------------------------------------

    def register(self, email: str, name: str, password: str, *, challenge_id: str = "", code: str = "",
                 check_code: bool = True, platform: str, label: str = "", adopt_subject: str | None = None,
                 remember: bool = True) -> SignIn:
        """Open an account. 12-09 「注册必须使用邮箱+用户名」: one account per address, proved by a code
        when the site sends mail; a name anyone may share; a password."""
        email, name = normalize_email(email), normalize_display_name(name)
        hashed, now, problem = hash_password(_check_password(password)), self.now_ms(), ""
        with self._begin("email_taken") as db:
            if check_code:
                proof, problem = self._check_code(db, challenge_id, code, "sign_in", now)
                if proof and proof["email"] != email:
                    raise AccountError("code_wrong")  # sent to another address; rolled back, it still works there
            if not problem:
                if self._identity(db, "email", email) is not None:
                    raise AccountError("email_taken")  # rolled back: the same code still signs in
                account_id = self._create(db, now, adopt_subject)
                # A concurrent sign-up can become visible after the initial lookup.
                self._add_identity(db, account_id, "email", email, now, conflict="email_taken")
                self._set_name(db, account_id, name, now)
                self._store_password(db, account_id, hashed, now)
                return self._session(db, account_id, platform, label, now, created=True, remember=remember)
        # Outside the transaction: a wrong guess must stay counted.
        raise AccountError(problem)

    def set_password(self, account_id: str, name: str, password: str) -> None:
        """A new password, and a new name when one is given and differs."""
        name = normalize_display_name(name) if str(name or "").strip() else ""
        hashed, now = hash_password(_check_password(password)), self.now_ms()
        with self._begin() as db:
            if name and name != self.profile_name(db, account_id):
                self._set_name(db, account_id, name, now)
            self._store_password(db, account_id, hashed, now)

    def profile_name(self, db, account_id: str) -> str:
        row = self._rows(db, "SELECT * FROM acct_identity WHERE account_id=:a AND kind='username'", a=account_id).first()
        return self.keys.open("username", account_id, row["key_id"], row["value_cipher"]).decode() if row else ""

    def _store_password(self, db, account_id, hashed, now):
        self._rows(db, "INSERT INTO acct_password (account_id,password_hash,updated_ms) VALUES (:a,:hash,:now) "
                       "ON CONFLICT (account_id) DO UPDATE SET password_hash=EXCLUDED.password_hash,"
                       "updated_ms=EXCLUDED.updated_ms", a=account_id, hash=hashed, now=now)

    def sign_in_with_password(self, name: str, password: str, *, platform: str, label: str = "",
                             remember: bool = True) -> SignIn:
        """By address. A unique name from before 12-09 still works; newer names may repeat and never sign in."""
        with self._begin() as db:
            owner = self._sign_in_identity(db, name)
            stored = self._rows(db, "SELECT password_hash FROM acct_password WHERE account_id=:a",
                                a=owner["account_id"]).first() if owner else None
        # The slow hash runs with no transaction open.
        if not verify_password(str(password or "")[:128], stored["password_hash"] if stored else None):
            raise AccountError("password_wrong")
        with self._begin() as db:
            return self._session(db, owner["account_id"], platform, label, self.now_ms(), remember=remember)

    # ---- recovery codes and passkeys -----------------------------------------------------------

    def issue_recovery_codes(self, account_id: str) -> list[str]:
        """Replace every earlier code. The list is shown once and cannot be read back.

        80 random bits need no keyed digest, so these keep working when the host key changes.
        """
        codes = ["".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(16)) for _ in range(RECOVERY_CODES)]
        now = self.now_ms()
        with self._begin() as db:
            self._rows(db, "DELETE FROM acct_recovery_code WHERE account_id=:a", a=account_id)
            for code in codes:
                self._rows(db, "INSERT INTO acct_recovery_code (code_hash,account_id,created_ms) VALUES (:hash,:a,:now)",
                           hash=_sha256("recovery:" + code), a=account_id, now=now)
        return ["-".join(code[i:i + 4] for i in range(0, 16, 4)) for code in codes]

    def sign_in_with_recovery_code(self, code: str, *, platform: str, label: str = "", remember: bool = True) -> SignIn:
        compact, now = re.sub(r"[^0-9A-Z]", "", str(code or "").upper()), self.now_ms()
        with self._begin() as db:
            used = self._rows(db, "UPDATE acct_recovery_code SET used_ms=:now WHERE code_hash=:hash "
                                  "AND used_ms IS NULL RETURNING account_id",
                              now=now, hash=_sha256("recovery:" + compact)).first()
            if used:
                return self._session(db, used["account_id"], platform, label, now, remember=remember)
        raise AccountError("recovery_code_wrong")

    def add_passkey(self, account_id: str, credential_id: str, public_key: str, sign_count: int, label: str) -> None:
        """Store a verified WebAuthn credential (both values base64url). Verification belongs to the caller."""
        with self._begin("passkey_exists") as db:
            self._rows(db, "INSERT INTO acct_passkey (credential_hash,account_id,credential_id,public_key,sign_count,"
                           "label,created_ms) VALUES (:hash,:a,:id,:key,:count,:label,:now)",
                       hash=_sha256(credential_id), a=account_id, id=credential_id, key=public_key,
                       count=sign_count, label=_label(label), now=self.now_ms())

    def passkey(self, credential_id: str) -> dict | None:
        with self._begin() as db:
            row = self._rows(db, "SELECT * FROM acct_passkey WHERE credential_hash=:h", h=_sha256(credential_id)).first()
        return dict(row) if row else None

    def sign_in_with_passkey(self, credential_id: str, sign_count: int, *, platform: str, label: str = "",
                             remember: bool = True) -> SignIn:
        """Record a verified assertion. A counter that did not advance means the key may have been copied."""
        now = self.now_ms()
        with self._begin() as db:
            row = self._rows(db, "UPDATE acct_passkey SET sign_count=:count,last_used_ms=:now WHERE credential_hash=:h "
                                 "AND (sign_count<:count OR (sign_count=0 AND :count=0)) RETURNING account_id",
                             h=_sha256(credential_id), count=sign_count, now=now).first()
            if row:
                return self._session(db, row["account_id"], platform, label, now, remember=remember)
        raise AccountError("passkey_rejected")

    # ---- sessions ------------------------------------------------------------------------------

    def _session(self, db, account_id, platform, label, now, *, created=False, remember=True) -> SignIn:
        if platform not in {"web", "android", "desktop"}:
            raise AccountError("platform_invalid")
        token, session_id = "sns1_" + secrets.token_urlsafe(32), str(uuid4())
        self._rows(db, "INSERT INTO acct_session (session_id,token_hash,account_id,platform,label,created_ms,confirmed_ms,"
                       "last_used_ms,expires_ms) VALUES (:id,:hash,:a,:platform,:label,:now,:now,:now,:expires)",
                   id=session_id, hash=_sha256(token), a=account_id, platform=platform, label=_label(label), now=now,
                   expires=now + (REMEMBERED_MS if remember else UNREMEMBERED_MS))
        return SignIn(token, session_id, account_id, created)

    def resolve(self, token: str) -> Session | None:
        """Who a session token belongs to. Use is noted at most once a day; it never makes the session last longer."""
        if not re.fullmatch(r"sns1_[A-Za-z0-9_-]{43}", str(token or "")):
            return None
        now = self.now_ms()
        with self._begin() as db:
            row = self._rows(db, "SELECT s.session_id,s.created_ms,s.confirmed_ms,s.last_used_ms,a.account_id,a.subject_cipher,a.key_id,"
                                 "a.status,m.seat FROM acct_session s JOIN acct_account a ON a.account_id=s.account_id "
                                 "LEFT JOIN acct_admin m ON m.account_id=a.account_id "
                                 "WHERE s.token_hash=:h AND s.expires_ms>:now", h=_sha256(token), now=now).first()
            if row is None:
                return None
            if now - row["last_used_ms"] >= DAY_MS:
                self._rows(db, "UPDATE acct_session SET last_used_ms=:now WHERE session_id=:id", now=now, id=row["session_id"])
        subject = self.keys.open("subject", row["account_id"], row["key_id"], row["subject_cipher"]).decode()
        return Session(row["session_id"], row["account_id"], subject, row["status"] == "closing", row["seat"] == 1,
                       now - row["confirmed_ms"] < CONFIRM_WINDOW_MS)

    def confirm(self, session: Session, proof: SignIn) -> None:
        """Count a fresh sign-in as this session's proof of identity, and drop the extra session it made."""
        with self._begin() as db:
            self._rows(db, "DELETE FROM acct_session WHERE session_id=:s", s=proof.session_id)
            if proof.account_id == session.account_id:
                self._rows(db, "UPDATE acct_session SET confirmed_ms=:now WHERE session_id=:s AND account_id=:a",
                           now=self.now_ms(), s=session.session_id, a=session.account_id)
                return
        raise AccountError("confirmation_mismatch")

    def sessions(self, account_id: str) -> list[dict]:
        with self._begin() as db:
            return [dict(row) for row in self._rows(
                db, "SELECT session_id,platform,label,created_ms,last_used_ms FROM acct_session "
                    "WHERE account_id=:a AND expires_ms>:now ORDER BY last_used_ms DESC, session_id",
                a=account_id, now=self.now_ms())]

    def sign_out(self, account_id: str, session_id: str | None = None, *, keep: str | None = None) -> int:
        """End one session, or every session of the account except ``keep``."""
        with self._begin() as db:
            if session_id:
                done = db.execute(text("DELETE FROM acct_session WHERE account_id=:a AND session_id=:s"),
                                  {"a": account_id, "s": session_id})
            else:
                done = db.execute(text("DELETE FROM acct_session WHERE account_id=:a AND session_id<>:keep"),
                                  {"a": account_id, "keep": keep or ""})
        return done.rowcount

    # ---- consents and the stored model line ----------------------------------------------------

    def accept(self, account_id: str, versions: dict[str, str]) -> None:
        """Record which version of each document was accepted, and when."""
        now = self.now_ms()
        with self._begin("account_missing") as db:
            for document, version in versions.items():
                self._rows(db, "INSERT INTO acct_consent (account_id,document,version,accepted_ms) VALUES (:a,:d,:v,:now) "
                               "ON CONFLICT (account_id,document,version) DO UPDATE SET accepted_ms=EXCLUDED.accepted_ms,"
                               "withdrawn_ms=NULL WHERE acct_consent.withdrawn_ms IS NOT NULL",
                           a=account_id, d=document, v=version, now=now)

    def consents(self, account_id: str) -> dict[str, set[str]]:
        with self._begin() as db:
            result: dict[str, set[str]] = {document: set() for document in DOCUMENTS}
            for row in self._rows(db, "SELECT document,version FROM acct_consent WHERE account_id=:a AND withdrawn_ms IS NULL",
                                  a=account_id):
                result[row["document"]].add(row["version"])
        return result

    def _lock_line_owner(self, db, account_id: str) -> None:
        # Admission locks the account before looking at a hosted line. Use the
        # same order when retiring permits, including a device-only permit on
        # an account that previously had no stored line at all.
        if self._invalidate_letters and db.dialect.name == "postgresql":
            self._rows(db, "SELECT account_id FROM acct_account WHERE account_id=:a FOR UPDATE", a=account_id).first()

    def save_line(self, account_id: str, *, provider: str, secret: dict, retention: str, lifetime_ms: int) -> dict:
        """Keep one sealed model key for the account, replacing any earlier one."""
        now, line_id = self.now_ms(), str(uuid4())
        with self._begin("account_missing") as db:
            self._lock_line_owner(db, account_id)
            self._rows(db, "DELETE FROM acct_voice WHERE account_id=:a AND linked_line<>''", a=account_id)
            self._rows(db, "INSERT INTO acct_line (account_id,line_id,provider,secret_cipher,key_id,retention,created_ms,expires_ms) "
                           "VALUES (:a,:id,:p,:c,:key,:r,:now,:e) ON CONFLICT (account_id) DO UPDATE SET line_id=EXCLUDED.line_id,"
                           "provider=EXCLUDED.provider,model='',secret_cipher=EXCLUDED.secret_cipher,key_id=EXCLUDED.key_id,"
                           "retention=EXCLUDED.retention,created_ms=EXCLUDED.created_ms,expires_ms=EXCLUDED.expires_ms",
                       a=account_id, id=line_id, p=provider, key=self.keys.current, r=retention, now=now, e=now + lifetime_ms,
                       c=self.keys.seal("line", account_id, json.dumps(secret).encode()))
            if self._invalidate_letters:
                self._invalidate_letters(db, account_id)
        return self.line(account_id)

    def line(self, account_id: str) -> dict | None:
        """What other devices of the account may know about the line. Never the key."""
        with self._begin() as db:
            row = self._rows(db, "SELECT line_id,provider,model,retention,expires_ms FROM acct_line "
                                 "WHERE account_id=:a AND expires_ms>:now", a=account_id, now=self.now_ms()).first()
        return dict(row) if row else None

    def confirm_line_hosting(self, session, line_id, provider, expected_model, model, version):
        """Confirm only key hosting. Preserve the existing line, key and expiry."""
        from .hosted_letters import require_session

        owner = session.account_id
        with self._begin() as db:
            login_until = require_session(db, self, session)
            line, reason = hosted_line(db, owner, session.session_id, self.now_ms(), version)
            if not line:
                raise AccountError(reason)
            if line["line_id"] != line_id or line["provider"] != provider:
                raise AccountError("heim_auto_line_changed")
            if line["model"] and line["model"] != model:
                raise AccountError("heim_auto_line_changed")
            if line["model"] != expected_model and not (
                    not expected_model and not reason and line["model"] == model):
                raise AccountError("heim_auto_line_changed")
            now = self.now_ms()
            if min(login_until, line["expires_ms"]) <= now:
                raise AccountError("line_expired")
            if not reason and line["model"]:
                return line  # A lost reply must not rotate active grants or their schedules.
            if reason:
                self._rows(db, """INSERT INTO acct_consent (account_id,document,version,accepted_ms)
                    VALUES (:a,'key_hosting',:v,:now)""", a=owner, v=version, now=now)
            if not line["model"]:
                written = db.execute(text("""UPDATE acct_line SET model=:model
                    WHERE account_id=:a AND line_id=:id AND model='' AND expires_ms>:now"""),
                    {"a": owner, "id": line_id, "now": now, "model": model})
                if written.rowcount != 1:
                    raise AccountError("heim_auto_line_changed")
                line["model"] = model
            if self._invalidate_letters:
                self._invalidate_letters(db, owner)
            return line

    def choose_model(self, account_id: str, model: str) -> None:
        with self._begin() as db:
            self._lock_line_owner(db, account_id)
            changed = db.execute(text("UPDATE acct_line SET model=:m WHERE account_id=:a AND model<>:m"),
                                 {"a": account_id, "m": model})
            if changed.rowcount and self._invalidate_letters:
                self._invalidate_letters(db, account_id)

    def open_line(self, account_id: str, line_id: str) -> dict:
        with self._begin() as db:
            row = self._rows(db, "SELECT * FROM acct_line WHERE account_id=:a AND line_id=:id AND expires_ms>:now",
                             a=account_id, id=str(line_id), now=self.now_ms()).first()
        if row is None:
            raise AccountError("line_expired")
        secret = json.loads(self.keys.open("line", account_id, row["key_id"], row["secret_cipher"]))
        return {**secret, "provider": row["provider"], "exp": row["expires_ms"] // 1000}

    def group_speech(self, account_id: str, room: str = "") -> dict:
        with self._begin() as db:
            rows = self._rows(db, "SELECT room,enabled,muted,minutes,revision,changed_ms FROM acct_group_speech "
                              "WHERE account_id=:a" + (" AND room IN ('all',:room)" if room else ""),
                              a=account_id, room=room)
            return {row["room"]: {"enabled": bool(row["enabled"]), "muted": bool(row["muted"]),
                                  "minutes": row["minutes"], "revision": row["revision"],
                                  "changed_ms": row["changed_ms"]} for row in rows}

    def set_group_speech(self, account_id, room, enabled, muted, minutes, revision):
        now = self.now_ms()
        with self._begin("group_speech_conflict") as db:
            params = dict(a=account_id, room=room, enabled=enabled, muted=muted, m=minutes, v=revision, now=now)
            if not revision:
                lock = " FOR UPDATE" if db.dialect.name == "postgresql" else ""
                db.execute(text("SELECT 1 FROM acct_account WHERE account_id=:a" + lock), params)
                if room != "all" and db.execute(text("SELECT COUNT(*) FROM acct_group_speech "
                        "WHERE account_id=:a AND room<>'all'"), params).scalar_one() >= 256:
                    raise AccountError("group_speech_full")
                changed = db.execute(text("INSERT INTO acct_group_speech "
                        "(account_id,room,enabled,muted,minutes,revision,changed_ms) "
                        "VALUES (:a,:room,:enabled,:muted,:m,1,:now) ON CONFLICT (account_id,room) DO NOTHING"), params)
            else:
                changed = db.execute(text("UPDATE acct_group_speech SET enabled=:enabled,muted=:muted,"
                        "minutes=:m,revision=revision+1,changed_ms=:now "
                        "WHERE account_id=:a AND room=:room AND revision=:v"), params)
            if not changed.rowcount:
                raise AccountError("group_speech_conflict")
        return {"enabled": enabled, "muted": muted, "minutes": minutes,
                "revision": revision + 1, "changed_ms": now}

    def voice_setting(self, account_id: str) -> dict:
        with self._begin() as db:
            row = self._rows(db, "SELECT automatic,revision FROM acct_voice_setting WHERE account_id=:a",
                             a=account_id).first()
            # No choice yet: respect an existing off switch on a pre-upgrade device.
            return {"enabled": bool(row["automatic"]), "revision": row["revision"]} if row else {"enabled": None, "revision": 0}

    def set_voice_setting(self, account_id: str, enabled: bool, revision: int) -> dict:
        with self._begin("voice_conflict") as db:
            params = {"a": account_id, "enabled": enabled, "v": revision}
            if revision:
                changed = db.execute(text("UPDATE acct_voice_setting SET automatic=:enabled,revision=revision+1 "
                                          "WHERE account_id=:a AND revision=:v"), params)
            else:
                changed = db.execute(text("INSERT INTO acct_voice_setting (account_id,automatic,revision) "
                                          "VALUES (:a,:enabled,1) ON CONFLICT (account_id) DO NOTHING"), params)
            if not changed.rowcount:
                raise AccountError("voice_conflict")
        return {"enabled": enabled, "revision": revision + 1}

    @staticmethod
    def _speech_hash(payload) -> str:
        return hashlib.sha256(json.dumps([payload.character_id, payload.request_id, payload.utterance_index,
                                         payload.voice_id], separators=(",", ":")).encode()).hexdigest()

    def finish_speech(self, account_id: str, payload) -> None:
        with self._begin() as db:
            self._rows(db, "UPDATE acct_voice_dispatch SET served=TRUE "
                           "WHERE account_id=:a AND line_hash=:h AND attempt=:attempt",
                       a=account_id, h=self._speech_hash(payload), attempt=payload.delivery_id)

    def reserve_speech(self, account_id: str, payload) -> str:
        """Reserve before calling the vendor. A timeout never frees an uncertain purchase."""
        key = self._speech_hash(payload)
        with self._begin() as db:
            # Cross-device disable wins even when the other window still has an old UI.
            if payload.automatic:
                row = self._rows(db, "SELECT automatic FROM acct_voice_setting WHERE account_id=:a",
                                 a=account_id).first()
                if row and not row["automatic"]:
                    raise AccountError("voice_automatic_off")
            if not payload.delivery_id:  # legacy clients lack delivery receipts
                return ""
            now = self.now_ms()
            args = dict(a=account_id, h=key, attempt=payload.delivery_id,
                        previous=payload.reviewed_attempt if not payload.automatic else "",
                        intentional=payload.manual_copy and not payload.automatic,
                        now=now, expires=now + 30 * 86_400_000)
            reserved = db.execute(text(
                "INSERT INTO acct_voice_dispatch (account_id,line_hash,attempt,expires_ms) VALUES (:a,:h,:attempt,:expires) "
                "ON CONFLICT (account_id,line_hash) DO UPDATE SET attempt=:attempt,expires_ms=:expires,served=FALSE "
                "WHERE acct_voice_dispatch.expires_ms<=:now OR "
                "(acct_voice_dispatch.attempt<>:attempt AND "
                "(acct_voice_dispatch.attempt=:previous OR (:intentional AND acct_voice_dispatch.served)))"), args)
            if reserved.rowcount:
                return ""
            row = self._rows(db, "SELECT attempt FROM acct_voice_dispatch WHERE account_id=:a AND line_hash=:h",
                             a=account_id, h=key).one()
            return row["attempt"]

    def put_voice(self, account_id: str, *, api_key: str = "", linked_line: str = "", lifetime_ms: int = 0) -> dict:
        """A link stores a reference, never a second copy of the current model credential."""
        if bool(api_key) == bool(linked_line):
            raise AccountError("line_expired")
        now, uid = self.now_ms(), str(uuid4())
        with self._begin() as db:
            if linked_line:
                row = self._rows(db, "SELECT expires_ms FROM acct_line WHERE account_id=:a AND line_id=:line "
                                 "AND provider='dashscope' AND expires_ms>:now", a=account_id, line=linked_line, now=now).first()
                if not row:
                    raise AccountError("line_expired")
                expires = row["expires_ms"]
            else:
                if not 0 < lifetime_ms <= 30 * 86400000:
                    raise AccountError("line_expired")
                expires = now + lifetime_ms
            previous = self._voice_row(db, account_id)
            if previous and previous["data"].get("private_import"):
                raise AccountError("voice_conflict")
            same = previous and (previous["linked_line"] == linked_line and previous["data"]["api_key"] == api_key)
            data = {"api_key": api_key, "voices": previous["data"]["voices"] if same else {}}
            sealed = self.keys.seal("voice", account_id + ":" + uid, json.dumps(data).encode())
            self._rows(db, "INSERT INTO acct_voice (account_id,voice_line_id,linked_line,data_cipher,key_id,revision,expires_ms) "
                       "VALUES (:a,:v,:l,:c,:k,0,:e) ON CONFLICT (account_id) DO UPDATE SET voice_line_id=EXCLUDED.voice_line_id,"
                       "linked_line=EXCLUDED.linked_line,data_cipher=EXCLUDED.data_cipher,key_id=EXCLUDED.key_id,"
                       "revision=0,expires_ms=EXCLUDED.expires_ms",
                       a=account_id, v=uid, l=linked_line, c=sealed, k=self.keys.current, e=expires)
            return self._voice_view(self._voice_row(db, account_id))

    def _voice_row(self, db, account_id: str):
        row = self._rows(db, "SELECT * FROM acct_voice v WHERE account_id=:a AND expires_ms>:now "
                         "AND (linked_line='' OR EXISTS (SELECT 1 FROM acct_line l WHERE l.account_id=v.account_id "
                         "AND l.line_id=v.linked_line AND l.provider='dashscope' AND l.expires_ms>:now))",
                         a=account_id, now=self.now_ms()).first()
        if row is None:
            return None
        owner = account_id + ":" + row["voice_line_id"]
        return {**row, "data": json.loads(self.keys.open("voice", owner, row["key_id"], row["data_cipher"]))}

    @staticmethod
    def _voice_view(row):
        if not row:
            return None
        return {"credential": "vkey1." + row["voice_line_id"], "linked": bool(row["linked_line"]),
                "expires_ms": row["expires_ms"], "revision": row["revision"], "voices": row["data"]["voices"]}

    def voice(self, account_id: str) -> dict | None:
        with self._begin() as db:
            row = self._voice_row(db, account_id)
            return None if row and row["data"].get("private_import") else self._voice_view(row)

    def voice_key(self, account_id: str, handle: str, *, selection=None) -> str:
        with self._begin() as db:
            row = self._voice_row(db, account_id)
            if not row or row["data"].get("private_import") or handle != "vkey1." + row["voice_line_id"]:
                raise AccountError("line_expired")
            if selection:
                character, voice = selection
                entry = row["data"]["voices"].get(character, {})
                if entry.get("paused") or entry.get("kept") != voice:
                    raise AccountError("voice_not_kept")
            if not row["linked_line"]:
                return row["data"]["api_key"]
        return self.open_line(account_id, row["linked_line"])["api_key"]

    def change_voice(self, account_id: str, handle: str, revision: int, character: str, entry: dict | None):
        """Compare and swap. A delayed reply from another tab may not undo a choice or a removal."""
        with self._begin() as db:
            row = self._voice_row(db, account_id)
            if not row or row["data"].get("private_import") or handle != "vkey1." + row["voice_line_id"]:
                raise AccountError("line_expired")
            where = " WHERE account_id=:a AND voice_line_id=:v AND revision=:r AND expires_ms>:now"
            args = dict(a=account_id, v=row["voice_line_id"], r=revision, now=self.now_ms())
            if row["revision"] != revision:
                raise AccountError("voice_conflict")
            if entry is None:
                updated = db.execute(text("DELETE FROM acct_voice" + where), args)
            else:
                row["data"]["voices"][character] = entry
                owner = account_id + ":" + row["voice_line_id"]
                args.update(c=self.keys.seal("voice", owner, json.dumps(row["data"]).encode()), k=self.keys.current)
                updated = db.execute(text("UPDATE acct_voice SET revision=revision+1,data_cipher=:c,key_id=:k" + where), args)
            if updated.rowcount != 1:
                raise AccountError("voice_conflict")
            return self._voice_view(self._voice_row(db, account_id))

    def drop_line(self, account_id: str, *, withdraw_consent: bool = False) -> None:
        with self._begin() as db:
            self._lock_line_owner(db, account_id)
            if self._invalidate_letters:
                self._invalidate_letters(db, account_id)
            self._rows(db, "DELETE FROM acct_line WHERE account_id=:a", a=account_id)
            self._rows(db, "DELETE FROM acct_voice WHERE account_id=:a AND (linked_line<>'' OR :all_lines)",
                       a=account_id, all_lines=withdraw_consent)
            if withdraw_consent:
                self._rows(db, "UPDATE acct_consent SET withdrawn_ms=:now WHERE account_id=:a AND document='key_hosting' "
                               "AND withdrawn_ms IS NULL", a=account_id, now=self.now_ms())

    def use_challenge(self, challenge: str, expires_ms: int) -> None:
        """A passkey challenge may be answered once."""
        with self._begin("challenge_used") as db:
            self._rows(db, "INSERT INTO acct_used_challenge (challenge_hash,expires_ms) VALUES (:h,:e)",
                       h=_sha256(challenge), e=expires_ms)

    # ---- closing, retention, key change --------------------------------------------------------

    def close(self, account_id: str) -> int:
        """Start the cooling-off period. Asking again does not push the date back."""
        with self._begin() as db:
            if self._is_admin(db, account_id):  # keep the administrator seat assigned
                raise AccountError("admin_account")
            row = self._rows(db, "UPDATE acct_account SET status='closing',purge_after_ms=COALESCE(purge_after_ms,:after) "
                                 "WHERE account_id=:a RETURNING purge_after_ms",
                             a=account_id, after=self.now_ms() + CLOSE_GRACE_MS).first()
            if row and self._invalidate_letters:
                self._invalidate_letters(db, account_id)
            if row:
                self._rows(db, "DELETE FROM acct_apns_device WHERE account_id=:a", a=account_id)
                self._rows(db, "DELETE FROM acct_apns_permit WHERE account_id=:a", a=account_id)
                self._rows(db, "DELETE FROM acct_letter_grant WHERE account_id=:a", a=account_id)
        if row is None:
            raise AccountError("account_missing")
        return row["purge_after_ms"]

    def reopen(self, account_id: str) -> None:
        with self._begin() as db:
            self._rows(db, "UPDATE acct_account SET status='active',purge_after_ms=NULL WHERE account_id=:a", a=account_id)

    def purge_due(self, *before: Callable[[Connection, str], None]) -> int:
        """Delete accounts whose cooling-off period ended, each in its own transaction.

        Hooks remove other features' data before deleting an account. Synced history is
        intentionally not a cascading child, so missing hooks cannot strand files.
        An account on hold does not block cleanup of other accounts.
        """
        now, purged, problem = self.now_ms(), 0, None
        with self._begin() as db:
            due = [row["account_id"] for row in self._rows(
                db, "SELECT account_id FROM acct_account WHERE purge_after_ms<=:now ORDER BY purge_after_ms", now=now)]
        for account_id in due:
            try:
                with self._begin() as db:
                    # Locks the row and re-checks it: the owner may have reopened the account meanwhile.
                    if not self._rows(db, "UPDATE acct_account SET status='closing' WHERE account_id=:a "
                                          "AND purge_after_ms<=:now RETURNING account_id", a=account_id, now=now).first():
                        continue
                    for hook in before:
                        hook(db, account_id)
                    self._rows(db, "DELETE FROM acct_account WHERE account_id=:a", a=account_id)
                purged += 1
            except AccountError as exc:
                if exc.code != "account_held":
                    problem = exc
        if problem:
            raise problem
        return purged

    def cleanup(self) -> dict[str, int]:
        with self._begin() as db:
            return {table: db.execute(text(f"DELETE FROM {table} WHERE expires_ms<=:now"), {"now": self.now_ms()}).rowcount
                    for table in ("acct_session", "acct_challenge", "acct_mail", "acct_used_challenge", "acct_line", "acct_voice",
                                  "acct_voice_dispatch", "acct_apns_dispatch", "acct_apns_permit",
                                  "acct_letter_inbox", "acct_letter_grant")}

    def reseal(self, limit: int = 200) -> int:
        """Move rows sealed by an older host key to the current one; repeat until it returns 0."""
        from . import letter_inbox, notifications
        from ..heim_circle import sealing
        from ..world_circle import sealing as world_sealing

        key, moved = self.keys.current, 0
        with self._begin() as db:
            for row in self._rows(db, "SELECT * FROM acct_account WHERE key_id<>:key ORDER BY account_id LIMIT :n",
                                  key=key, n=limit).all():
                subject = self.keys.open("subject", row["account_id"], row["key_id"], row["subject_cipher"])
                self._rows(db, "UPDATE acct_account SET subject_cipher=:c,key_id=:key WHERE account_id=:a",
                           c=self.keys.seal("subject", row["account_id"], subject), key=key, a=row["account_id"])
                moved += 1
            for row in self._rows(db, "SELECT * FROM acct_identity WHERE key_id<>:key ORDER BY account_id,kind LIMIT :n",
                                  key=key, n=limit).all():
                value = self.keys.open(row["kind"], row["account_id"], row["key_id"], row["value_cipher"])
                # A name since 12-09 is looked up by its account; addresses and older names by their value.
                named = row["kind"] == "username" and row["lookup_hash"] in self.keys.digests("name", row["account_id"])
                self._rows(db, "UPDATE acct_identity SET lookup_hash=:hash,value_cipher=:c,key_id=:key "
                               "WHERE account_id=:a AND kind=:kind",
                           hash=self.keys.digest("name", row["account_id"]) if named else self.keys.digest(row["kind"], value.decode()),
                           key=key, a=row["account_id"],
                           c=self.keys.seal(row["kind"], row["account_id"], value), kind=row["kind"])
                moved += 1
            for row in self._rows(db, "SELECT * FROM acct_line WHERE key_id<>:key ORDER BY account_id LIMIT :n", key=key, n=limit).all():
                secret = self.keys.open("line", row["account_id"], row["key_id"], row["secret_cipher"])
                self._rows(db, "UPDATE acct_line SET secret_cipher=:c,key_id=:key WHERE account_id=:a", key=key, a=row["account_id"],
                           c=self.keys.seal("line", row["account_id"], secret))
                moved += 1
            for row in self._rows(db, "SELECT * FROM acct_voice WHERE key_id<>:key ORDER BY account_id LIMIT :n",
                                  key=key, n=limit).all():
                owner = row["account_id"] + ":" + row["voice_line_id"]
                data = self.keys.open("voice", owner, row["key_id"], row["data_cipher"])
                moved += db.execute(text("UPDATE acct_voice SET data_cipher=:c,key_id=:key WHERE account_id=:a "
                                         "AND voice_line_id=:v AND revision=:r"),
                                    dict(a=row["account_id"], v=row["voice_line_id"], r=row["revision"],
                                         key=key, c=self.keys.seal("voice", owner, data))).rowcount
            moved += letter_inbox.reseal(db, self.keys, limit)
            moved += notifications.reseal(db, self.keys, limit)
            moved += sealing.reseal(db, self.keys, limit)
            moved += world_sealing.reseal(db, self.keys, limit)
        return moved
