"""A pre-provisioned collection for one administrator. Never enables public drawings or enrollment."""
from __future__ import annotations

import json
import re
from typing import Literal

from fastapi import Request, Response
from pydantic import Field, StrictBool, StrictInt
from sqlalchemy import text

from ..accounts.routes import problem, signed_in
from ..accounts.store import AccountError
from ..public_contracts import StrictModel
from ..voice_marks import verified_speech
from .routes import SpeakRequest
from .vendor import Bailian, VendorError, open_socket

MODEL = "qwen-audio-3.1-tts-plus"
# The Beijing DashScope endpoint is already on the appliance's outbound allow list.
# Neither a request field nor an imported workspace name can change this target.
BASE = "https://dashscope.aliyuncs.com"
PREFIX = "/public/v2/voices/private"
SAMPLE = "分析员，我在这里。今天想聊点什么？"
SAMPLES = (SAMPLE, "窗边还有个位置，要不要一起坐会儿？", "分析员，先歇一会儿吧。我去倒杯水。")


class Choice(StrictModel):
    credential: str = Field(pattern=r"^vkey1\.[0-9a-f-]{36}$")
    character_id: str = Field(pattern=r"^[0-9a-f]{12}$")
    voice_id: str = Field(pattern=r"^v[0-9a-f]{32}$")
    revision: StrictInt = Field(ge=0, le=2**53 - 1)


class Manage(Choice):
    action: Literal["save", "unpin", "remove", "restore"]


class Preview(Choice):
    accepted_cost: StrictBool
    line: StrictInt = Field(default=0, ge=0, le=len(SAMPLES) - 1)


class Speech(SpeakRequest):
    revision: StrictInt = Field(ge=0, le=2**53 - 1)
    accepted_cost: StrictBool


class PrivateVoices:
    def __init__(self, accounts):
        self.accounts = accounts

    def _get(self, db, user, payload=None):
        store = self.accounts
        if not store._is_admin(db, user):
            return None
        row = store._voice_row(db, user)
        if not row or row["linked_line"]:
            return None
        data = row["data"]
        info = data.get("private_import", {})
        if (info.get("schema") != 1 or info.get("model") != MODEL
                or not re.fullmatch(r"https://[a-z0-9-]{1,63}\.cn-beijing\.maas\.aliyuncs\.com", info.get("origin", ""))):
            return None
        if payload is not None:
            if "vkey1." + row["voice_line_id"] != payload.credential:
                raise AccountError("line_expired")
            if row["revision"] != payload.revision:
                raise AccountError("voice_conflict")
        return row

    @staticmethod
    def view(row):
        data = row["data"]
        # Construct the public representation field by field. Do not pass the import manifest through.
        voices = {}
        for character, entry in data["voices"].items():
            keys = [entry["kept"], *(choice["voice"] for choice in entry["hand"])]
            choices, removed = [], []
            saved = set(entry.get("saved", []))
            hidden = set(entry.get("removed", []))
            for alias in keys:
                record = data["private_import"]["catalog"].get(alias, {})
                if (not re.fullmatch(r"v[0-9a-f]{32}", alias) or record.get("character") != character
                        or record.get("source") not in {"selected", "variant", "site"}):
                    raise AccountError("voice_not_kept")
                choice = {"voice": alias, "source": record["source"]}
                if alias in saved:
                    choice["saved"] = True
                target = removed if alias != entry["kept"] and alias in hidden else choices
                target.append(choice)
            voices[character] = {"kept": entry["kept"], "choices": choices}
            if removed:
                voices[character]["removed"] = removed
        return {"credential": "vkey1." + row["voice_line_id"], "revision": row["revision"],
                "voices": voices, "expires_ms": row["expires_ms"]}

    def describe(self, user):
        with self.accounts._begin() as db:
            row = self._get(db, user)
            return {"private_voice": self.view(row)} if row else {}

    def use(self, user, payload, action: Literal["select", "preview", "speak", "manage"]):
        store = self.accounts
        with store._begin() as db:
            row = self._get(db, user, payload)
            if not row:
                raise AccountError("line_expired")
            data, alias = row["data"], payload.voice_id
            record = data["private_import"]["catalog"].get(alias, {})
            entry = data["voices"].get(payload.character_id)
            if (not entry or not re.fullmatch(r"v[0-9a-f]{32}", alias) or record.get("character") != payload.character_id
                    or not re.fullmatch(re.escape(MODEL) + r"-[A-Za-z0-9_.-]{1,170}", record.get("voice", ""))):
                raise AccountError("voice_not_kept")
            alternate = next((item for item in entry["hand"] if item["voice"] == alias and item["state"] == "ready"), None)
            if entry["kept"] != alias and (alternate is None or action == "speak"):
                raise AccountError("voice_not_kept")
            if alias in entry.get("removed", []) and not (action == "manage" and payload.action == "restore"):
                raise AccountError("voice_not_kept")
            if action in ("preview", "speak"):
                if not payload.accepted_cost or entry["paused"] or entry["pending"]:
                    raise AccountError("voice_not_kept")
                return data["api_key"], record["voice"]
            if action == "manage":
                # Removing from this shelf never deletes a provider resource. Keep
                # the sealed import intact and let the same admin restore it.
                saved, removed = set(entry.get("saved", [])), set(entry.get("removed", []))
                if not alternate or entry["pending"]:
                    raise AccountError("voice_not_kept")
                if payload.action == "save":
                    saved.add(alias)
                elif payload.action == "unpin":
                    saved.discard(alias)
                elif payload.action == "remove" and alias not in saved:
                    removed.add(alias)
                elif payload.action == "restore" and alias in removed:
                    removed.remove(alias)
                else:
                    raise AccountError("voice_not_kept")
                entry.update(saved=sorted(saved), removed=sorted(removed))
            elif action == "select" and alternate is not None:
                alternate["voice"], entry["kept"] = entry["kept"], alias
            elif action != "select":
                raise AccountError("voice_not_kept")
            if alternate is not None:
                line = row["voice_line_id"]
                cipher = store.keys.seal("voice", user + ":" + line, json.dumps(data).encode())
                changed = db.execute(text(
                    "UPDATE acct_voice SET data_cipher=:c,key_id=:k,revision=revision+1 "
                    "WHERE account_id=:a AND voice_line_id=:v AND expires_ms>:now AND revision=:r "
                    "AND EXISTS (SELECT 1 FROM acct_admin WHERE account_id=:a)"),
                    dict(c=cipher, k=store.keys.current, a=user, v=line, now=store.now_ms(), r=payload.revision))
                if changed.rowcount != 1:
                    raise AccountError("voice_conflict")
                row["revision"] += 1
            return self.view(row)


def install_private_voices(app, settings, gate, async_store, provider_http):
    shelf = PrivateVoices(gate.accounts)
    app.state.account_details.append(shelf.describe)
    vendor = Bailian(provider_http, BASE, MODEL, sockets=lambda url, headers:
                     (getattr(app.state, "voice_sockets", None) or open_socket)(url, headers))

    def owner(request):
        session = signed_in(request)
        if not session.admin or session.closing:
            raise problem("voice_unavailable", 404)
        return session.account_id

    @app.post(PREFIX + "/select")
    async def select(request: Request, payload: Choice):
        return {"collection": await gate.runtime.run(shelf.use, owner(request), payload, "select")}

    @app.post(PREFIX + "/manage")
    async def manage(request: Request, payload: Manage):
        return {"collection": await gate.runtime.run(shelf.use, owner(request), payload, "manage")}

    async def audio(request, payload, action, words):
        account = owner(request)
        if not payload.accepted_cost:
            raise problem("agreement_required", 403)
        await async_store.call("consume_limits", request.state.subject_hash, [("voice_private_hour", "hour", 300)])
        key, voice = await gate.runtime.run(shelf.use, account, payload, action)
        if action == "speak":
            from .routes import reserve_speech
            await reserve_speech(request, gate, payload)
        try:
            data = await vendor.speak(key, voice, words)
        except VendorError as exc:
            raise problem(exc.code, exc.status) from None
        if action == "speak":
            await reserve_speech(request, gate, payload, served=True)
        return Response(data, media_type="audio/wav", headers={"Cache-Control": "private, no-store",
                                                                "X-Snow-Voice-Characters": str(len(words))})

    @app.post(PREFIX + "/preview")
    async def preview(request: Request, payload: Preview):
        return await audio(request, payload, "preview", SAMPLES[payload.line])

    @app.post(PREFIX + "/speak")
    async def speak(request: Request, payload: Speech):
        owner(request)
        if not await verified_speech(settings, async_store, request.state.subject_hash, payload):
            raise problem("line_not_hers", 403)
        return await audio(request, payload, "speak", payload.text)
