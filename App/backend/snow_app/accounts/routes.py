"""Sign-in over HTTP. The session is a cookie scripts cannot read; every write also passes the origin check."""
from __future__ import annotations

import hashlib
import ipaddress
import re
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import ConfigDict, Field, StrictBool

from ..public_contracts import StrictModel
from ..public_security import daily_ip_fingerprint, is_valid_anonymous_id, new_anonymous_id, subject_hash
from . import passkeys
from .runtime import AccountRuntime
from .store import CODE_INTERVAL_MS, REMEMBERED_MS, AccountError, AccountStore, Session, SignIn, normalize_email, normalize_username

PREFIX = "/public/v2/account"
# One counter for every code the site mails, whoever asks: a fixed name shaped like the other limit subjects.
SITE_MAIL, CODES_PER_DAY = hashlib.sha256(b"project-snow-account-mail-site").hexdigest(), 200
# What a visitor agrees to. Changing a text means a new version here and asking again.
DOCUMENTS = {"terms": "2026-12-30", "privacy": "2026-12-30", "key_hosting": "2026-12-30"}
SIGN_IN_DOCUMENTS = ("terms", "privacy")
LINE_PREFIX = "acct1."
_B64 = r"^[A-Za-z0-9_-]+$"
# Anything that reaches a query as text has a shape; PostgreSQL text cannot hold a NUL at all.
_ID = r"^(?:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})?$"
_DIGITS = r"^[0-9 ]*$"
_PLAIN = r"^[^\x00-\x1f\x7f]*$"
_STATUS = {"group_speech_conflict": 409, "group_speech_full": 409,
           "voice_conflict": 409, "voice_automatic_off": 409, "voice_not_kept": 409, "code_too_soon": 429, "identity_taken": 409, "email_taken": 409, "passkey_exists": 409, "account_missing": 401, "line_expired": 401,
           "admin_account": 409}


class AutomaticSpeech(StrictModel):
    enabled: StrictBool
    revision: int = Field(strict=True, ge=0, le=2**53 - 1)


class GroupSpeech(AutomaticSpeech):
    room: str = Field(min_length=3, max_length=36, pattern=r"^(?:all|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$")
    minutes: Literal[0, 120, 240, 360, 720]
    muted: StrictBool


class CodeRequest(StrictModel):
    email: str = Field(min_length=3, max_length=254)
    purpose: Literal["sign_in", "link"] = "sign_in"
    turnstile_token: str = Field(default="", max_length=4096)


class RegistrationCheck(StrictModel):
    email: str = Field(min_length=3, max_length=254)
    challenge_id: str = Field(min_length=36, pattern=_ID)
    code: str = Field(pattern=r"^[0-9]{6}$")
    turnstile_token: str = Field(default="", max_length=4096)


class PasskeyAnswer(StrictModel):
    credential_id: str = Field(min_length=16, max_length=1400, pattern=_B64)
    client_data: str = Field(min_length=16, max_length=4096, pattern=_B64)
    authenticator_data: str = Field(min_length=32, max_length=4096, pattern=_B64)
    signature: str = Field(default="", max_length=1400, pattern=r"^[A-Za-z0-9_-]*$")
    public_key: str = Field(default="", max_length=1400, pattern=r"^[A-Za-z0-9_-]*$")


class Device(StrictModel):
    accepted: dict[str, str] = Field(default_factory=dict, max_length=4)
    platform: Literal["web", "android", "desktop"] = "web"
    device: str = Field(default="", max_length=80)
    turnstile_token: str = Field(default="", max_length=4096)
    # 「记住本设备」: signed in for 30 days. Off, the session ends with the browser. Older clients mean on.
    remember: StrictBool = True


class SignInRequest(Device):
    method: Literal["code", "password", "recovery", "passkey"]
    challenge_id: str = Field(default="", pattern=_ID)
    code: str = Field(default="", max_length=12, pattern=_DIGITS)
    # With a password: the address, or a unique name from before 12-09 (sent as username by older pages).
    email: str = Field(default="", max_length=254)
    username: str = Field(default="", max_length=64)
    password: str = Field(default="", max_length=128)
    recovery_code: str = Field(default="", max_length=40)
    passkey: PasskeyAnswer | None = None
    # Proves identity again for the session already signed in, instead of opening another one.
    confirm: StrictBool = False


class RegisterRequest(Device):
    """12-09 「注册必须使用邮箱+用户名」: the address is the account, the name may repeat."""
    email: str = Field(min_length=3, max_length=254)
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    # The code sent to the address, when the site sends mail.
    challenge_id: str = Field(default="", pattern=_ID)
    code: str = Field(default="", max_length=12, pattern=_DIGITS)


class SignOutRequest(StrictModel):
    scope: Literal["this", "others", "one"] = "this"
    session_id: str = Field(default="", pattern=_ID)


class LinkEmailRequest(StrictModel):
    challenge_id: str = Field(pattern=_ID)
    code: str = Field(max_length=12, pattern=_DIGITS)


class PasswordRequest(StrictModel):
    # Empty keeps the name.
    username: str = Field(default="", max_length=64)
    password: str = Field(min_length=8, max_length=128)


class PasskeyOptionsRequest(StrictModel):
    purpose: Literal["register", "sign_in"]


class PasskeyRegisterRequest(StrictModel):
    passkey: PasskeyAnswer
    label: str = Field(default="", max_length=60)


class LineRequest(StrictModel):
    action: Literal["remove", "withdraw", "model"]
    model: str = Field(default="", max_length=160, pattern=_PLAIN)


class HostingConfirmation(StrictModel):
    model_config = ConfigDict(str_strip_whitespace=False)
    credential: str = Field(min_length=42, max_length=42, repr=False)
    provider: str = Field(min_length=1, max_length=24, pattern=_PLAIN)
    expected_model: str = Field(max_length=160, pattern=_PLAIN, repr=False)
    model: str = Field(max_length=160, pattern=_PLAIN, repr=False)
    accepted_key_hosting: str = Field(max_length=32)
    confirmed: StrictBool


class EmptyRequest(StrictModel):
    pass


def problem(code: str, status: int = 422, **extra: Any) -> HTTPException:
    return HTTPException(status, detail={"code": code, **extra})


class AccountGate:
    """Recognises the session cookie. A signed-in request acts as its account's subject."""

    def __init__(self, settings, accounts: AccountStore, runtime: AccountRuntime):
        self.accounts, self.runtime = accounts, runtime
        self._dev = settings.allow_insecure_dev
        self.cookie = "snow_session_dev" if self._dev else "__Host-snow_session"

    async def identify(self, request: Request) -> bool:
        """Attach the account to the request. False means the cookie no longer opens a session."""
        request.state.account = None
        token = request.cookies.get(self.cookie)
        if not token:
            return True
        session = await self.runtime.run(self.accounts.resolve, token)
        if session is None:
            return False
        request.state.account = session
        request.state.anonymous_id = session.subject_id
        request.state.subject_hash = subject_hash(session.subject_id)
        return True

    def remember(self, response: Response, token: str, *, device: bool = True) -> None:
        """A remembered device keeps the cookie as long as the session lasts; otherwise it ends with the browser."""
        response.set_cookie(self.cookie, token, max_age=REMEMBERED_MS // 1000 if device else None, httponly=True,
                            secure=not self._dev, samesite="lax", path="/")

    def forget(self, response: Response) -> None:
        response.delete_cookie(self.cookie, httponly=True, secure=not self._dev, samesite="lax", path="/")

    async def open_line(self, request: Request, handle: str, provider: str) -> dict:
        """The stored key behind a line handle, for the account whose session made this request."""
        session, line_id = signed_in(request), handle.removeprefix(LINE_PREFIX)
        claims = await self.runtime.run(self.accounts.open_line, session.account_id, line_id) if re.match(_ID, line_id) else {}
        if claims.get("provider") != provider:
            raise AccountError("line_expired")
        return claims


def mail_offered(settings) -> bool:
    return bool(settings.account_email_from) or settings.allow_insecure_dev


def local_preview(settings, address: str) -> bool:
    """A development server talking to its own machine. It can display test codes locally."""
    try:
        return settings.allow_insecure_dev and ipaddress.ip_address(address).is_loopback
    except ValueError:
        return settings.allow_insecure_dev and address == "testclient"


def signed_in(request: Request, *, confirmed: bool = False) -> Session:
    session = getattr(request.state, "account", None)
    if session is None:
        raise problem("sign_in_required", 401)
    if confirmed and not session.recently_confirmed:
        raise problem("confirmation_required", 403)
    return session


def check_documents(accepted: dict[str, str], names: tuple[str, ...]) -> dict[str, str]:
    wanted = {name: DOCUMENTS[name] for name in names}
    if any(accepted.get(name) != version for name, version in wanted.items()):
        raise problem("agreement_required", 422, documents=wanted)
    return wanted


def line_view(line: dict | None) -> dict | None:
    """The handle only works together with the account's own session, so every signed-in device may hold it."""
    return line and {"provider": line["provider"], "model": line["model"], "retention": line["retention"],
                     "expires_ms": line["expires_ms"], "credential": LINE_PREFIX + line["line_id"]}


def install_account_routes(app: FastAPI, settings, gate: AccountGate, async_store, *, client_ip, verify_human,
                           anonymous_cookie: str) -> None:
    accounts, run = gate.accounts, gate.runtime.run
    rp_id, origins = urlsplit(settings.public_origin).hostname or "", (settings.public_origin,)
    if settings.allow_insecure_dev:
        rp_id, origins = "localhost", tuple(o for o in settings.allowed_origins if urlsplit(o).hostname == "localhost")
    # Other features add what they know about an account, and may object to closing it.
    app.state.account_details = []
    online_owner = settings.world_circle_v1 and settings.world_direct_v1
    if online_owner and settings.world_review_v1:
        raise RuntimeError("Choose either direct world publishing or private filtered review")
    review_enabled = online_owner or (settings.world_circle_v1 and settings.world_review_v1)
    if review_enabled:
        from ..world_circle import reviewer

    @app.exception_handler(AccountError)
    async def account_error(request: Request, exc: AccountError):
        return await app.exception_handlers[HTTPException](request, problem(exc.code, _STATUS.get(exc.code, 422)))

    def ip_key(request: Request) -> str:
        return daily_ip_fingerprint(settings, client_ip(request))

    async def limit(subject: str, *limits: tuple[str, str, int]) -> None:
        await async_store.call("consume_limits", subject, list(limits))

    async def human(request: Request, token: str) -> None:
        if getattr(request.state, "account", None) is not None or (
                settings.allow_insecure_dev and getattr(request.state, "local_preview_byok", False)):
            return
        if await async_store.call("verification_required", request.state.subject_hash, "account"):
            if not await verify_human(settings, token, client_ip(request), action="account"):
                raise problem("turnstile_required", 403)
            await async_store.call("mark_verified", request.state.subject_hash, "account")

    def adoptable(request: Request) -> str | None:
        """Only an identity this browser already presented, never one made up for this request."""
        value = str(request.cookies.get(anonymous_cookie) or "")
        return value if is_valid_anonymous_id(value) else None

    def fresh_visitor(response: Response) -> None:
        # The account now owns the old anonymous identity; this browser gets another for when it signs out.
        response.set_cookie(anonymous_cookie, new_anonymous_id(), max_age=30 * 86_400, httponly=True,
                            secure=not settings.allow_insecure_dev, samesite="lax", path="/")

    async def welcome(response: Response, proof: SignIn, accepted: dict[str, str], device: bool = True) -> dict:
        await run(accounts.accept, proof.account_id, accepted)
        gate.remember(response, proof.token, device=device)
        fresh_visitor(response)
        return {"signed_in": True, "created": proof.created, "account": await run(accounts.profile, proof.account_id)}

    def challenge_owner(request: Request) -> str:
        session = getattr(request.state, "account", None)
        return session.account_id if session else request.state.subject_hash

    @app.get(PREFIX)
    async def account(request: Request) -> dict:
        session = getattr(request.state, "account", None)
        common = {"documents": DOCUMENTS, "passkeys": bool(origins)}
        if session is None:
            return {"signed_in": False, **common}
        consents = await run(accounts.consents, session.account_id)
        # The browser needs the same opaque owner even with sync disabled.
        # Never use a display name, address or a short-lived session as an archive identifier.
        scope = hashlib.sha256(f"project-snow-record-owner-1\x1f{session.account_id}".encode()).hexdigest()
        result = {"signed_in": True, **common, "session_id": session.session_id, "history_scope": scope,
                  "account": await run(accounts.profile, session.account_id),
                  "voice_auto": await run(accounts.voice_setting, session.account_id),
                  "group_speech": await run(accounts.group_speech, session.account_id),
                  "accepted": {name: version in consents[name] for name, version in DOCUMENTS.items()},
                  "line": line_view(await run(accounts.line, session.account_id))}
        for describe in app.state.account_details:
            result.update(await run(describe, session.account_id))
        if review_enabled and session.admin and await run(reviewer.grant_for, accounts, session):
            result["world_review"] = {"available": True}
            if online_owner:
                result["world_review"]["online"] = True
        return result

    @app.post(PREFIX + "/group-speech")
    async def set_group_speech(request: Request, payload: GroupSpeech) -> dict:
        session = signed_in(request)
        if session.closing or request.headers.get("X-Snow-Record-Session") != session.session_id:
            raise problem("record_session_changed", 409)
        if payload.room == "all" and (payload.minutes or payload.muted):
            raise problem("invalid_request")
        await limit(request.state.subject_hash, ("account_group_preference", "hour", 120))
        value = await run(accounts.set_group_speech, session.account_id, **payload.model_dump())
        return {"setting": value}

    @app.post(PREFIX + "/voice-auto")
    async def set_voice_auto(request: Request, payload: AutomaticSpeech) -> dict:
        session = signed_in(request)
        if session.closing or request.headers.get("X-Snow-Record-Session") != session.session_id:
            raise problem("record_session_changed", 409)
        await limit(request.state.subject_hash, ("account_voice_preference", "hour", 120))
        choice = await run(accounts.set_voice_setting, session.account_id, payload.enabled, payload.revision)
        return {"voice_auto": choice}

    @app.post(PREFIX + "/code")
    async def send_code(request: Request, payload: CodeRequest) -> dict:
        if not mail_offered(settings):
            raise problem("email_unavailable", 503)
        link = signed_in(request, confirmed=True).account_id if payload.purpose == "link" else None
        await human(request, payload.turnstile_token)
        email = normalize_email(payload.email)
        # The connected loopback launcher can deliver real mail. A missing mailbox must never
        # downgrade an arbitrary address to a code visible in the browser.
        delivery = getattr(app.state, "local_code_delivery", None) if settings.allow_insecure_dev else None
        preview = local_preview(settings, client_ip(request))
        if delivery is not None:
            if not preview:
                raise problem("email_unavailable", 503)
            mode = delivery(email)
            if mode not in ("test", "smtp"):
                raise problem("local_mail_unavailable", 503)
            preview = mode == "test"
        await limit(ip_key(request), ("account_code_ip", "hour", 10), ("account_code_ip_day", "day", 30))
        await limit(accounts.keys.digest("email", email), ("account_code_to", "hour", 5), ("account_code_to_day", "day", 10))
        # The whole site. Codes leave through the admin mailbox, which stops sending for up to a day after 500
        # letters in a day. Leave room for feedback notices and operator mail.
        await limit(SITE_MAIL, ("account_code_site_day", "day", CODES_PER_DAY))
        # The same answer whether or not the address has an account.
        code = await run(accounts.start_code, email, link_account=link, mail=not preview)
        return {"challenge_id": code.challenge_id, "expires_ms": code.expires_ms, "resend_after_ms": CODE_INTERVAL_MS,
                **({"preview_code": code.code} if preview else {})}

    @app.post(PREFIX + "/check-registration")
    async def check_registration(request: Request, payload: RegistrationCheck) -> dict:
        if getattr(request.state, "account", None) is not None:
            raise problem("already_signed_in", 409)
        if not mail_offered(settings):
            raise problem("email_unavailable", 503)
        await human(request, payload.turnstile_token)
        await limit(ip_key(request), ("account_try_ip", "hour", 30), ("account_try_ip_day", "day", 120))
        available = await run(accounts.check_registration, payload.email, payload.challenge_id, payload.code)
        return {"available": available}

    async def prove(request: Request, payload: SignInRequest) -> SignIn:
        device = {"platform": payload.platform, "label": payload.device, "remember": payload.remember}
        await limit(ip_key(request), ("account_try_ip", "hour", 30), ("account_try_ip_day", "day", 120))
        if payload.method == "code":
            return await run(accounts.sign_in_with_code, payload.challenge_id, payload.code, **device)
        if payload.method == "password":
            name = payload.email or payload.username
            try:
                key = normalize_email(name) if "@" in name else normalize_username(name)
            except AccountError:
                key = "?"
            await limit(accounts.keys.digest("username", key), ("account_password", "hour", 10),
                        ("account_password_day", "day", 40))
            return await run(accounts.sign_in_with_password, name, payload.password, **device)
        if payload.method == "recovery":
            return await run(accounts.sign_in_with_recovery_code, payload.recovery_code, **device)
        answer = payload.passkey.model_dump() if payload.passkey else None
        known = await run(accounts.passkey, answer["credential_id"]) if answer and origins else None
        if known is None:
            raise problem("passkey_rejected")
        challenge, count = passkeys.verify_assertion(answer, known["public_key"], rp_id=rp_id, origins=origins)
        expires = passkeys.check_challenge(accounts.keys, challenge, "sign_in", challenge_owner(request), accounts.now_ms())
        await run(accounts.use_challenge, challenge, expires)
        return await run(accounts.sign_in_with_passkey, answer["credential_id"], count, **device)

    if review_enabled:
        # The scoped grant is separate from login, admin role and name.
        async def review_owner(request: Request) -> tuple[Session, str]:
            session = signed_in(request)
            if request.headers.getlist("X-Snow-Record-Session") != [session.session_id] or session.closing:
                raise problem("record_session_changed", 409)
            if request.query_params or "X-Snow-Recovery-Only" in request.headers:
                raise problem("invalid_request")
            if len(request.headers.getlist("Origin")) != 1 or not session.admin:
                raise problem("review_unavailable", 403)
            grant = await run(reviewer.grant_for, accounts, session)
            if not grant:
                raise problem("review_unavailable", 403)
            return session, grant

        @app.post(PREFIX + "/review-unlock")
        async def review_unlock(request: Request, payload: SignInRequest) -> dict:
            session, grant = await review_owner(request)
            if payload.method == "recovery" or not payload.confirm:
                raise problem("confirmation_required", 403)
            # Reuse all sign-in constraints, including code, password and passkey checks and throttles.
            proof = await prove(request, payload)
            return await run(reviewer.issue, accounts, session, grant, proof, online=online_owner)

        @app.post(PREFIX + "/review-lock")
        async def review_lock(request: Request, payload: EmptyRequest) -> dict:
            session, grant = await review_owner(request)
            return await run(reviewer.cancel, accounts, session, grant)

        if online_owner:
            from ..world_circle.owner import install as install_online_owner

            install_online_owner(app, accounts, run, review_owner, EmptyRequest)

    @app.post(PREFIX + "/sign-in")
    async def sign_in(request: Request, response: Response, payload: SignInRequest) -> dict:
        if payload.confirm:
            current = signed_in(request)
            await run(accounts.confirm, current, await prove(request, payload))
            return {"signed_in": True, "confirmed": True}
        if getattr(request.state, "account", None) is not None:
            raise problem("already_signed_in", 409)
        accepted = check_documents(payload.accepted, SIGN_IN_DOCUMENTS)
        await human(request, payload.turnstile_token)
        return await welcome(response, await prove(request, payload), accepted, payload.remember)

    @app.post(PREFIX + "/register")
    async def register(request: Request, response: Response, payload: RegisterRequest) -> dict:
        if getattr(request.state, "account", None) is not None:
            raise problem("already_signed_in", 409)
        # Sign-up requires a verification code delivered to the provided address.
        if not mail_offered(settings):
            raise problem("email_unavailable", 503)
        accepted = check_documents(payload.accepted, SIGN_IN_DOCUMENTS)
        await human(request, payload.turnstile_token)
        await limit(ip_key(request), ("account_register_ip", "hour", 5), ("account_register_ip_day", "day", 10))
        # Guessing the code here counts like guessing it when signing in.
        await limit(ip_key(request), ("account_try_ip", "hour", 30), ("account_try_ip_day", "day", 120))
        proof = await run(accounts.register, payload.email, payload.username, payload.password,
                          challenge_id=payload.challenge_id, code=payload.code,
                          platform=payload.platform, label=payload.device, adopt_subject=adoptable(request),
                          remember=payload.remember)
        return await welcome(response, proof, accepted, payload.remember)

    @app.post(PREFIX + "/sign-out")
    async def sign_out(request: Request, response: Response, payload: SignOutRequest) -> dict:
        session = signed_in(request)
        if payload.scope == "others":
            return {"ended": await run(accounts.sign_out, session.account_id, keep=session.session_id)}
        target = (payload.session_id or "-") if payload.scope == "one" else session.session_id
        ended = await run(accounts.sign_out, session.account_id, target)
        if target == session.session_id:
            gate.forget(response)
            fresh_visitor(response)
        return {"ended": ended}

    @app.get(PREFIX + "/sessions")
    async def sessions(request: Request) -> dict:
        session = signed_in(request)
        return {"current": session.session_id, "sessions": await run(accounts.sessions, session.account_id)}

    @app.post(PREFIX + "/email")
    async def link_email(request: Request, payload: LinkEmailRequest) -> dict:
        session = signed_in(request, confirmed=True)
        await limit(ip_key(request), ("account_try_ip", "hour", 30), ("account_try_ip_day", "day", 120))
        await run(accounts.link_email, session.account_id, payload.challenge_id, payload.code)
        return {"account": await run(accounts.profile, session.account_id)}

    @app.post(PREFIX + "/password")
    async def set_password(request: Request, payload: PasswordRequest) -> dict:
        session = signed_in(request, confirmed=True)
        await run(accounts.set_password, session.account_id, payload.username, payload.password)
        # Whoever knew the old password is signed out everywhere else.
        await run(accounts.sign_out, session.account_id, keep=session.session_id)
        return {"account": await run(accounts.profile, session.account_id)}

    @app.post(PREFIX + "/recovery-codes")
    async def recovery_codes(request: Request, payload: EmptyRequest) -> dict:
        session = signed_in(request, confirmed=True)
        return {"recovery_codes": await run(accounts.issue_recovery_codes, session.account_id)}

    @app.post(PREFIX + "/passkey/options")
    async def passkey_options(request: Request, payload: PasskeyOptionsRequest) -> dict:
        if not origins:
            raise problem("passkey_unavailable", 404)
        result: dict[str, Any] = {"rp_id": rp_id}
        if payload.purpose == "register":
            session = signed_in(request, confirmed=True)
            profile = await run(accounts.profile, session.account_id)
            result["user"] = {"id": session.account_id, "name": profile["email"] or profile["username"] or "小吉终端"}
        result["challenge"] = passkeys.issue_challenge(accounts.keys, payload.purpose, challenge_owner(request),
                                                       accounts.now_ms())
        return result

    @app.post(PREFIX + "/passkey")
    async def add_passkey(request: Request, payload: PasskeyRegisterRequest) -> dict:
        session = signed_in(request, confirmed=True)
        answer = payload.passkey.model_dump()
        challenge, count = passkeys.verify_registration(answer, rp_id=rp_id, origins=origins)
        expires = passkeys.check_challenge(accounts.keys, challenge, "register", session.account_id, accounts.now_ms())
        await run(accounts.use_challenge, challenge, expires)
        await run(accounts.add_passkey, session.account_id, answer["credential_id"], answer["public_key"], count,
                  payload.label)
        return {"account": await run(accounts.profile, session.account_id)}

    @app.post(PREFIX + "/line")
    async def line(request: Request, payload: LineRequest) -> dict:
        session = signed_in(request)
        if payload.action == "model":
            await run(accounts.choose_model, session.account_id, payload.model)
        else:
            await run(accounts.drop_line, session.account_id, withdraw_consent=payload.action == "withdraw")
        return {"line": line_view(await run(accounts.line, session.account_id))}

    @app.post(PREFIX + "/line/hosting")
    async def confirm_hosting(request: Request, payload: HostingConfirmation) -> dict:
        from ..model_catalogue import incompatible_model
        from ..public_subscription import PROVIDER as SUBSCRIPTION

        session = signed_in(request)
        if session.closing or request.headers.getlist("X-Snow-Record-Session") != [session.session_id]:
            raise problem("record_session_changed", 409)
        if request.query_params or "X-Snow-Recovery-Only" in request.headers:
            raise problem("invalid_request")
        if not payload.confirmed:
            raise problem("agreement_required")
        check_documents({"key_hosting": payload.accepted_key_hosting}, ("key_hosting",))
        line_id = payload.credential.removeprefix(LINE_PREFIX)
        if not re.fullmatch(_ID, line_id):
            raise problem("invalid_request")
        if payload.provider == SUBSCRIPTION or payload.provider not in settings.enabled_providers:
            raise problem("provider_not_enabled", 409)
        if not payload.model.strip():
            raise problem("line_model_required", 409)
        if payload.model != payload.model.strip() or incompatible_model(payload.model):
            raise problem("model_not_chat")
        try:
            saved = await run(accounts.confirm_line_hosting, session, line_id, payload.provider,
                              payload.expected_model, payload.model, DOCUMENTS["key_hosting"])
        except AccountError as exc:
            raise problem(exc.code, 409) from None
        return {"line": line_view(saved), "accepted_key_hosting": DOCUMENTS["key_hosting"]}

    @app.post(PREFIX + "/close")
    async def close(request: Request, payload: EmptyRequest) -> dict:
        session = signed_in(request, confirmed=True)
        return {"purge_after_ms": await run(accounts.close, session.account_id)}

    @app.post(PREFIX + "/reopen")
    async def reopen(request: Request, payload: EmptyRequest) -> dict:
        session = signed_in(request)
        await run(accounts.reopen, session.account_id)
        return {"account": await run(accounts.profile, session.account_id)}
