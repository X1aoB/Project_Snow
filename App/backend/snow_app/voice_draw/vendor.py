"""Alibaba Cloud Bailian, called with the visitor's own key. One request per call and never a retry here.

Cloning is free and a clone can be deleted, so a lost answer costs nothing but a leftover the visitor can clear.
Speech is billed to the visitor's account, so a lost answer is never a reason to ask again by itself.

Speech uses the task protocol over WebSocket, as the private test of 2026-10-21 did when it read lines with this
model for real: run-task, then the text, then finish-task; the audio comes back as binary frames.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import re
import struct
import uuid
import wave
from urllib.parse import urlsplit

import httpx

ENROL = "/api/v1/services/audio/tts/customization"
SOCKET = "/api-ws/v1/inference"
RATE = 24000
MAX_AUDIO = 8 * 1024 * 1024
MAX_EVENTS = 4096
STATES = {"OK": "ready", "DEPLOYING": "reviewing", "UNDEPLOYED": "refused"}
_VOICE = re.compile(r"[A-Za-z0-9_.-]{1,200}")


class VendorError(Exception):
    def __init__(self, code: str, status: int = 502):
        super().__init__(code)
        self.code, self.status = code, status


def belongs(voice, model: str, prefix: str) -> bool:
    """A voice this site made for this character, so the only kind it may use or delete."""
    if not isinstance(voice, str) or not _VOICE.fullmatch(voice) or not voice.startswith(model + "-"):
        return False
    return re.search(rf"(?:^|-){re.escape(prefix)}(?:-|$)", voice[len(model) + 1:]) is not None


def prefix_of(voice: str, model: str) -> str:
    found = re.search(r"(?:^|-)(xj[0-9a-f]{8})(?:-|$)", voice[len(model) + 1:]) if voice.startswith(model + "-") else None
    return found.group(1) if found else ""


def wave_of(pcm: bytes) -> bytes:
    """A WAV file with a written note that the voice is generated, as the labelling rules ask."""
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(pcm)
    raw, note = out.getvalue(), b"AI-generated audio; Project Snow voice-draw-1\x00"
    note += b"\x00" * (len(note) % 2)
    chunk = b"INFO" + b"ICMT" + struct.pack("<I", len(note)) + note
    raw += b"LIST" + struct.pack("<I", len(chunk)) + chunk
    return raw[:4] + struct.pack("<I", len(raw) - 8) + raw[8:]


def _refusal(status: int, body: bytes) -> VendorError:
    try:
        code = str(json.loads(body or b"{}").get("code") or "")
    except ValueError:
        code = ""
    if status in (401, 403) or "InvalidApiKey" in code or "AccessDenied" in code:
        return VendorError("voice_key_refused", 403)
    if "Arrearage" in code or "Balance" in code:
        return VendorError("voice_vendor_balance", 402)
    if status == 429 or "Throttling" in code:
        return VendorError("voice_vendor_busy", 429)
    if "Quota" in code or "LimitExceeded" in code:
        return VendorError("voice_vendor_full", 409)
    if 400 <= status < 500:
        return VendorError("voice_vendor_refused", 422)
    return VendorError("voice_vendor_failed", 502)


def open_socket(url: str, headers: dict):
    """The real connection. Imported here: only a site that offers voices needs the WebSocket client."""
    from websockets.asyncio.client import connect

    class FixedEndpoint(connect):
        def process_redirect(self, exc):
            # The Authorization header is only for the original vendor host.
            return exc

    return FixedEndpoint(url, additional_headers=headers, open_timeout=15, close_timeout=5,
                         max_size=MAX_AUDIO, compression=None)


def _socket_errors() -> tuple:
    try:
        from websockets.exceptions import WebSocketException
    except ImportError:
        return (OSError, ValueError)
    return (WebSocketException, OSError, ValueError)


class Bailian:
    def __init__(self, pool, base: str, model: str, sockets=None):
        """``pool`` is the shared provider connection pool; its client is looked up for every call. ``sockets``
        opens a WebSocket for speech, ``(url, headers) -> async context manager``; tests and the offline demo pass
        their own."""
        self.pool, self.base, self.model, self.sockets = pool, base.rstrip("/"), model, sockets or open_socket

    async def client(self) -> httpx.AsyncClient:
        return await self.pool.client()

    async def _enrol(self, key: str, payload: dict, timeout: float) -> dict:
        client = await self.client()
        try:
            response = await client.post(self.base + ENROL, json={"model": "voice-enrollment", "input": payload},
                                         headers={"Authorization": "Bearer " + key}, timeout=httpx.Timeout(timeout, connect=10))
        except httpx.TimeoutException:
            raise VendorError("voice_vendor_timeout", 504) from None
        except httpx.HTTPError:
            raise VendorError("voice_vendor_unreachable", 502) from None
        if response.status_code != 200:
            raise _refusal(response.status_code, response.content)
        try:
            output = response.json().get("output")
        except ValueError:
            output = None
        if not isinstance(output, dict):
            raise VendorError("voice_vendor_failed", 502)
        return output

    async def clone(self, key: str, audio: bytes, media_type: str, prefix: str) -> str:
        source = "data:" + media_type + ";base64," + base64.b64encode(audio).decode()
        # The same request that made the 23 private voices on 2026-10-21; the clips are already trimmed and normalised.
        output = await self._enrol(key, {"action": "create_voice", "target_model": self.model, "prefix": prefix,
                                         "audio": source, "language_hints": ["zh"], "max_prompt_audio_length": 30.0,
                                         "enable_preprocess": False}, 60)
        voice = output.get("voice_id")
        if not belongs(voice, self.model, prefix):
            raise VendorError("voice_vendor_failed", 502)
        return voice

    async def state(self, key: str, voice: str) -> str:
        output = await self._enrol(key, {"action": "query_voice", "voice_id": voice}, 15)
        if output.get("target_model") not in (None, self.model):
            raise VendorError("voice_vendor_failed", 502)
        return STATES.get(str(output.get("status")), "unknown")

    async def mine(self, key: str) -> list[dict]:
        """Every voice in the account that this site made. Other voices are never returned."""
        found = []
        for page in range(10):
            output = await self._enrol(key, {"action": "list_voice", "page_index": page, "page_size": 100}, 15)
            rows = output.get("voice_list")
            if not isinstance(rows, list):
                break
            found += [{"voice_id": row["voice_id"], "state": STATES.get(str(row.get("status")), "unknown")} for row in rows
                      if isinstance(row, dict) and prefix_of(str(row.get("voice_id") or ""), self.model)
                      and _VOICE.fullmatch(str(row["voice_id"]))]
            if len(rows) < 100:
                break
        return found

    async def delete(self, key: str, voice: str) -> None:
        try:
            await self._enrol(key, {"action": "delete_voice", "voice_id": voice}, 15)
        except VendorError as error:
            if error.code != "voice_vendor_refused":  # already gone counts as deleted
                raise

    async def speak(self, key: str, voice: str, text: str, instruction: str = "") -> bytes:
        """One line, billed to the visitor. ``instruction`` (her tone) is not sent yet: the call that worked with this
        model on 2026-10-21 had none, and whether Plus accepts one is still to be seen with a real key."""
        task, pcm, started = str(uuid.uuid4()), bytearray(), False

        def message(action: str, payload: dict) -> str:
            return json.dumps({"header": {"action": action, "task_id": task, "streaming": "duplex"}, "payload": payload},
                              ensure_ascii=False)

        run = {"task_group": "audio", "task": "tts", "function": "SpeechSynthesizer", "model": self.model, "input": {},
               "parameters": {"text_type": "PlainText", "voice": voice, "format": "pcm", "sample_rate": RATE,
                              "language_hints": ["zh"]}}
        url = "wss://" + urlsplit(self.base).netloc + SOCKET
        try:
            async with asyncio.timeout(90):
                async with self.sockets(url, {"Authorization": "Bearer " + key}) as connection:
                    await connection.send(message("run-task", run))
                    for _ in range(MAX_EVENTS):
                        raw = await connection.recv()
                        if isinstance(raw, (bytes, bytearray)):
                            if not started:
                                raise VendorError("voice_vendor_failed", 502)
                            pcm += raw
                            if len(pcm) > MAX_AUDIO:
                                raise VendorError("voice_vendor_failed", 502)
                            continue
                        event = json.loads(raw)
                        header = event.get("header") if isinstance(event, dict) else None
                        if not isinstance(header, dict) or header.get("task_id") != task:
                            raise VendorError("voice_vendor_failed", 502)
                        kind = header.get("event")
                        if kind == "task-failed":
                            raise _refusal(400, json.dumps({"code": str(header.get("error_code") or "")}).encode())
                        if kind == "task-started" and not started:
                            started = True
                            await connection.send(message("continue-task", {"input": {"text": text}}))
                            await connection.send(message("finish-task", {"input": {}}))
                        elif kind == "task-finished":
                            break
                    else:
                        raise VendorError("voice_vendor_failed", 502)
        except VendorError:
            raise
        except TimeoutError:
            raise VendorError("voice_vendor_timeout", 504) from None
        except _socket_errors() as error:
            # A refused handshake carries the HTTP answer; nothing else of the error reaches a log.
            if getattr(getattr(error, "response", None), "status_code", 0) in (401, 403):
                raise VendorError("voice_key_refused", 403) from None
            raise VendorError("voice_vendor_failed", 502) from None
        if not started or not pcm or len(pcm) % 2:
            raise VendorError("voice_vendor_incomplete", 502)
        return wave_of(bytes(pcm))
