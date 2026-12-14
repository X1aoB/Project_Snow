"""Where a visitor asks to hear a line. Money is held first, the supplier is asked once, and the bill decides what is kept."""
from __future__ import annotations

import asyncio
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from uuid import UUID

from ..voice_v1.cache import AudioCache
from ..voice_v1.security import Voice, VoiceError, canonical
from .ledger import AccountOwner, Ledger
from .pricing import LedgerError, amount_for, quote
from .proofs import is_hers
from .rights import VerifiedLine, authorize_voice

LOGGER = logging.getLogger("snow.voice")


@dataclass(frozen=True)
class Wish:
    character_id: str
    request_id: str
    utterance_index: int
    text: str = field(repr=False)
    proof: str = field(repr=False)
    # The same line again after its recording is gone, or after a failure, is a new purchase.
    take: int = 0


class SpeechDesk:
    def __init__(self, settings, ledger: Ledger, run):
        self.settings, self.ledger, self._run = settings, ledger, run
        self.voices: dict[str, Voice] = {}
        self.provider = None
        self.private_loopback = self.demo = False
        self.cache = AudioCache()
        self.jobs: dict[str, asyncio.Task] = {}
        self.pool: ThreadPoolExecutor | None = None

    def open(self, voices, provider, *, private_loopback: bool = False, demo: bool = False, workers: int = 4) -> None:
        """Voices without rights are left out here, and every request checks again."""
        self.private_loopback, self.provider, self.demo = private_loopback, provider, demo
        for voice in voices:
            try:
                authorize_voice(voice, private_loopback=private_loopback)
            except VoiceError:
                continue
            self.voices[voice.character_id] = voice
        self.pool = ThreadPoolExecutor(workers, thread_name_prefix="speech")

    def describe(self) -> dict | None:
        return {"characters": sorted(self.voices), "demo": self.demo} if self.voices else None

    def _voice(self, character_id: str) -> Voice:
        voice = self.voices.get(character_id)
        if voice is None:
            raise VoiceError("voice_unavailable", 404)
        authorize_voice(voice, private_loopback=self.private_loopback)
        validate = getattr(self.provider, "validate_voice", None)
        if validate is not None:
            validate(voice)
        return voice

    async def speak(self, owner: AccountOwner, wish: Wish) -> bytes:
        # Rights and authorship come before a single microyuan is held.
        voice = await asyncio.to_thread(self._voice, wish.character_id)
        if not is_hers(self.settings, owner.subject, wish.character_id, wish.request_id, wish.utterance_index, wish.text, wish.proof):
            raise VoiceError("line_not_hers", 403)
        identity = canonical([owner.account_id, voice.binding(), wish.request_id, wish.utterance_index, wish.text, wish.take])
        fingerprint = hashlib.sha256(identity).hexdigest()
        job_id = str(UUID(fingerprint[:32], version=4))
        if job_id not in self.jobs:
            price = quote(wish.text, self.ledger.policy)
            if price["model"] != voice.model:
                raise VoiceError("voice_price_unavailable", 503)
            try:
                row = await self._run(self.ledger.reserve, owner, job_id, fingerprint, price)
            except LedgerError as exc:
                if str(exc) != "wallet_not_found":
                    raise
                raise LedgerError("insufficient_balance") from exc  # Nobody has a wallet before the first payment.
            if row["claimed"]:
                line = VerifiedLine(owner.subject, wish.character_id, wish.text, wish.request_id, wish.utterance_index, "neutral")
                job = self.jobs[job_id] = asyncio.create_task(self._render(owner, job_id, line, voice, price))
                job.add_done_callback(lambda done: (self.jobs.pop(job_id, None), done.cancelled() or done.exception()))
            elif job_id not in self.jobs:
                return self._again(row, job_id)
        # Closing the page does not stop the job: the hold must end in a bill or go back.
        return await asyncio.shield(self.jobs[job_id])

    def _again(self, row: dict, job_id: str) -> bytes:
        if row["status"] == "settled" and (audio := self.cache.get(job_id)) is not None:
            return audio
        code, status = {"settled": ("voice_audio_gone", 410), "held": ("voice_in_progress", 409),
                        "unknown": ("voice_result_unknown", 409)}.get(row["status"], ("voice_not_submitted", 503))
        raise VoiceError(code, status)

    async def _render(self, owner, job_id: str, line: VerifiedLine, voice: Voice, price: dict) -> bytes:
        try:
            result = await asyncio.get_running_loop().run_in_executor(self.pool, self.provider.synthesize, line, voice)
            actual = amount_for(result.billable_characters, price["rate_micro_per_10000"])
        except Exception as error:  # noqa: BLE001 - after submission even a lost reply is never permission to ask again
            refused = isinstance(error, VoiceError) and error.code == "voice_not_submitted"
            await self._run(self.ledger.finish, owner, job_id, "failed" if refused else "unknown")
            LOGGER.warning("voice_line_%s", "failed" if refused else "unknown")
            raise VoiceError(*(("voice_not_submitted", 503) if refused else ("voice_result_unknown", 502))) from None
        self.cache.put(job_id, result.audio)
        await self._run(self.ledger.finish, owner, job_id, "settled", actual, actual_billable_characters=result.billable_characters)
        return result.audio

    async def close(self) -> None:
        if self.jobs:
            await asyncio.wait(list(self.jobs.values()), timeout=20)
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)
