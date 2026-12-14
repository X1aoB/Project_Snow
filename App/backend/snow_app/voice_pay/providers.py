"""One-attempt speech transports. No paid transport is constructed on app startup."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import io
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4
import wave

from ..voice_v1.cache import AudioCache as AudioCache
from ..voice_v1.providers import MAX_AUDIO, ai_wave
from ..voice_v1.registry import load_registry
from ..voice_v1.security import VoiceError, require
from .pricing import billable_characters
from .rights import VerifiedLine, authorize_voice


@dataclass(frozen=True)
class SynthesisResult:
    audio: bytes = field(repr=False)
    billable_characters: int


@dataclass(frozen=True)
class ProviderStatement:
    billable_characters: int
    evidence_sha256: str


def _check_line(line, voice, *, private_loopback=False):
    require(isinstance(line, VerifiedLine) and line.character_id == voice.character_id,
            "reply_attestation_invalid", 403)
    authorize_voice(voice, private_loopback=private_loopback)


class FakeSpeechProvider:
    def __init__(self, *, outcome="complete"):
        require(outcome in {"complete", "failed", "unknown"})
        self.outcome = outcome
        self.calls = 0

    def synthesize(self, line, voice):
        _check_line(line, voice)
        self.calls += 1
        if self.outcome != "complete":
            raise VoiceError("voice_not_submitted" if self.outcome == "failed" else "voice_result_unknown")
        return SynthesisResult(ai_wave(b"\x00\x00"*2400), billable_characters(line.text))


def build_local_bridge(runtime_path, *, port=8883, billing_path=None):
    from scripts.local_communicator_voice.bridge import Bridge
    from scripts.local_communicator_voice.transport import PrivateService, Session, private_helpers

    launcher, source, runtime = private_helpers()
    require(Path(runtime_path).resolve() == runtime.resolve() and 8880 <= port <= 8889,
            "voice_local_configuration", 503)
    billing = Path(billing_path) if billing_path else runtime / "configuration" / "billing-20261021-plus.json"

    class VerifiedOwnerService(PrivateService):
        def connect(self):
            descriptor = launcher.existing(source, runtime, port, billing)
            require(descriptor, "voice_not_submitted", 503)
            token = urlsplit(descriptor[1]["url"]).fragment.removeprefix("token=")
            return Session(token, port=port)

        def statement(self, operation, text):
            # Only the authenticated private service owns this ACL-protected journal.
            require(str(UUID(operation)) == operation, "voice_result_unknown")
            directory = runtime / "journals" / operation
            read = launcher.read_file
            inputs = read(directory / "input.json", 16000)
            claims = json.loads(inputs)
            receipt_bytes = read(directory / "completion.json", 16000)
            receipt = json.loads(receipt_bytes)
            require(receipt["schema"] == "xiaoji-private-audio-task-1-completion"
                    and receipt["input_sha256"] == hashlib.sha256(inputs).hexdigest()
                    and claims["text_sha256"] == hashlib.sha256(text.encode()).hexdigest()
                    and claims["model"] == receipt["metadata"]["model"] == "qwen-audio-3.1-tts-plus"
                    and receipt["pcm_sha256"] == hashlib.sha256(read(directory / "audio.pcm", MAX_AUDIO)).hexdigest(),
                    "voice_result_unknown")
            usage = receipt["metadata"]["provider_usage_characters"]
            require(type(usage) is int and usage >= 0, "voice_result_unknown")
            return ProviderStatement(usage, hashlib.sha256(receipt_bytes).hexdigest())

        def usage(self, operation, text):
            return self.statement(operation, text).billable_characters

    roster_path = Path(__file__).resolve().parents[1] / "mvp_character_registry.json"
    roster = {v["character_id"]: v["display_name"] for v in json.loads(roster_path.read_bytes())["characters"]}
    return Bridge(roster, VerifiedOwnerService(), runtime / "communicator-preview")


class LocalBridgeProvider:
    def __init__(self, bridge):
        self.bridge = bridge

    @staticmethod
    def _line_ref(line, voice):
        from scripts.local_communicator_voice.bridge import Line

        _check_line(line, voice, private_loopback=True)
        require(voice.kind == "private_clone" and voice.provider == "local", "voice_unavailable")
        return Line("solo" if line.utterance_index == 0 else "group", line.request_id,
                    line.character_id, line.utterance_index, 0)

    def read_statement(self, line, voice):
        """Read exact owner evidence. Never create a bridge row or submit provider work."""
        ref = self._line_ref(line, voice)
        texts = [line.text[i:i+1000] for i in range(0,len(line.text),1000) if line.text[i:i+1000].strip()]
        try:
            parts = self.bridge.statement_parts(line.subject, ref, texts)
            session = self.bridge.upstream.connect()  # reauthenticate the descriptor and server instance
            confirmations = {}
            if any(state == "pending" or not billed for _,billed,state in parts):
                confirmations = {row["request_id"]: row for row in session.request("GET", "/history")["items"]}
            evidence = []
            total = 0
            for (operation,billed,state),text in zip(parts,texts,strict=True):
                if state == "pending" or not billed:
                    confirmed = confirmations.get(operation, {})
                    require(confirmed.get("status") == "completed" and type(confirmed.get("cached")) is bool)
                    if not billed:
                        require(confirmed["cached"])
                    billed = not confirmed["cached"]
                if billed:
                    statement = self.bridge.upstream.statement(operation,text)
                    total += statement.billable_characters
                    proof = statement.evidence_sha256
                else:
                    proof = "owner-confirmed-cache"
                evidence.append([operation, proof])
            encoded = json.dumps([line.subject,vars(ref),voice.binding(),evidence,total],
                                 sort_keys=True, separators=(",",":")).encode()
            return ProviderStatement(total, hashlib.sha256(encoded).hexdigest())
        except Exception:
            raise VoiceError("voice_statement_unavailable", 409) from None

    def synthesize(self, line, voice):
        from scripts.local_communicator_voice.transport import VoiceFault

        ref = self._line_ref(line, voice)
        self.bridge.observe(line.subject, ref, {"type": "speech", "text": line.text})
        try:
            audio = self.bridge.render(line.subject, ref)
            parts = [line.text[i:i+1000] for i in range(0, len(line.text), 1000) if line.text[i:i+1000].strip()]
            records = self.bridge.completed_parts(line.subject, ref)
            require(len(parts) == len(records), "voice_result_unknown")
            usage = sum(self.bridge.upstream.usage(operation, text) if billed else 0
                        for text, (operation, billed) in zip(parts, records, strict=True))
            with wave.open(io.BytesIO(audio)) as source:
                require(source.getsampwidth() == 2 and source.getnchannels() == 1, "voice_result_unknown")
                labelled = ai_wave(source.readframes(source.getnframes()), source.getframerate())
            return SynthesisResult(labelled, usage)
        except VoiceFault as exc:
            # Once a multi-part render starts, a failure may follow a completed part.
            raise VoiceError("voice_not_submitted" if exc.not_submitted
                             else "voice_result_unknown") from None
        except Exception:
            raise VoiceError("voice_result_unknown") from None


class BailianProvider:
    """Host-only Beijing Plus voice. Key file has api_key and workspace_id fields."""

    def __init__(self, *, registry_path, secret_path, connect=None):
        self.registry_path, self.secret_path = Path(registry_path), Path(secret_path)
        self.connect = connect

    def validate_voice(self, voice):
        """Re-read both authorization files before lookup, playback, and dispatch."""
        try:
            authorize_voice(voice)
            registered = next(v for v in load_registry(self.registry_path) if v.key == voice.key)
            require(registered.binding() == voice.binding() and registered.public_allowed()
                    and registered.model == "qwen-audio-3.1-tts-plus" and registered.provider == "qwen"
                    and registered.provider_voice.startswith(registered.model + "-"))
        except Exception:
            raise VoiceError("voice_rights_required", 403) from None

    def synthesize(self, line, voice):
        try:
            _check_line(line, voice)
            self.validate_voice(voice)
            require(self.secret_path.is_file() and not self.secret_path.is_symlink()
                    and self.secret_path.stat().st_size <= 16000, "voice_not_submitted")
            secret = json.loads(self.secret_path.read_bytes())
            key, workspace = secret["api_key"], secret["workspace_id"]
            require(isinstance(key, str) and 0 < len(key) <= 4096 and key.isascii()
                    and not any(c.isspace() for c in key)
                    and re.fullmatch("[a-z0-9][a-z0-9-]{2,62}", workspace), "voice_not_submitted")
            connect = self.connect
            if connect is None:
                from websockets.sync.client import connect
        except Exception:
            raise VoiceError("voice_not_submitted", 503) from None
        task = str(uuid4())
        endpoint = f"wss://{workspace}.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference"
        submitted = False
        try:
            with connect(endpoint, additional_headers={"Authorization": "Bearer " + key},
                         proxy=None, compression=None, open_timeout=10, close_timeout=3,
                         max_size=MAX_AUDIO) as socket:
                def send(action, payload):
                    socket.send(json.dumps({"header": {"action": action, "task_id": task, "streaming": "duplex"},
                                            "payload": payload}, ensure_ascii=False))

                send("run-task", {"task_group": "audio", "task": "tts", "function": "SpeechSynthesizer",
                                  "model": voice.model, "input": {}, "parameters": {
                                      "text_type": "PlainText", "voice": voice.provider_voice,
                                      "format": "pcm", "sample_rate": 24000, "language_hints": ["zh"]}})
                pcm, usage = bytearray(), None
                deadline = time.monotonic() + 120
                for _ in range(8192):
                    remaining = deadline - time.monotonic()
                    require(remaining > 0)
                    event = socket.recv(timeout=remaining)
                    if isinstance(event, bytes):
                        require(submitted and len(pcm) + len(event) <= MAX_AUDIO)
                        pcm.extend(event)
                        continue
                    event = json.loads(event)
                    require(event["header"]["task_id"] == task)
                    kind = event["header"]["event"]
                    if kind == "task-started":
                        require(not submitted)
                        submitted = True
                        send("continue-task", {"input": {"text": line.text}})
                        send("finish-task", {"input": {}})
                    elif kind in {"result-generated", "task-finished"}:
                        require(submitted)
                        count = event.get("payload", {}).get("usage", {}).get("characters")
                        if count is not None:
                            require(type(count) is int and count >= (usage or 0))
                            usage = count
                        if kind == "task-finished":
                            require(usage is not None and pcm)
                            return SynthesisResult(ai_wave(bytes(pcm)), usage)
                    else:
                        raise ValueError("invalid_voice_event")
        except Exception:
            pass
        raise VoiceError("voice_result_unknown" if submitted else "voice_not_submitted")
