"""Tie a single supplier dispatch to a durable hold for a signed assistant reply."""
from __future__ import annotations

import hashlib

from ..voice_v1.security import VoiceError, canonical
from .ledger import AccountOwner
from .pricing import amount_for, quote
from .rights import authorize_voice, verify_line


class PaidSpeech:
    def __init__(self, ledger, signer, provider, voice, cache, *, private_loopback=False):
        self.ledger = ledger
        self.signer = signer
        self.provider = provider
        self.voice = voice
        self.cache = cache
        self.private_loopback = private_loopback

    def validate_voice(self):
        authorize_voice(self.voice, private_loopback=self.private_loopback)
        validate = getattr(self.provider, "validate_voice", None)
        if validate is not None:
            validate(self.voice)

    @staticmethod
    def subject(code):
        """Who the signed reply was written for: the account's subject, or the holder of a test balance code."""
        if isinstance(code, AccountOwner):
            return code.subject
        return hashlib.sha256(code.encode("utf-8")).hexdigest()

    def synthesize(self, code, character_id, text, attestation, price):
        # Resolve the operator-assigned voice and rights before reserving a single microyuan.
        self.validate_voice()
        if character_id != self.voice.character_id:
            raise VoiceError("voice_unavailable", 404)
        subject = self.subject(code)
        line = verify_line(self.signer, subject=subject, character_id=character_id, text=text,
                           attestation=attestation)
        request_id = line.request_id
        binding = self.voice.binding()
        fingerprint = hashlib.sha256(canonical([subject, binding, request_id, line.utterance_index,
                                                line.style, text])).hexdigest()
        # The ledger verifies this accepted quote against the effective tariff.
        if price != quote(text, self.ledger.policy) or price["model"] != self.voice.model:
            raise VoiceError("voice_price_unavailable", 503)
        row = self.ledger.reserve(code, request_id, fingerprint, price)
        if not row["claimed"]:
            return row
        try:
            result = self.provider.synthesize(line, self.voice)
            actual = amount_for(result.billable_characters, price["rate_micro_per_10000"])
        except Exception as error:
            # Failure after submission (including a lost response) is never permission to repeat it.
            status = "failed" if isinstance(error, VoiceError) and error.code == "voice_not_submitted" else "unknown"
            return self.ledger.finish(code, request_id, status)
        row = self.ledger.finish(code, request_id, "settled", actual,
                                 actual_billable_characters=result.billable_characters)
        self.cache.put((subject, binding, request_id), result.audio)
        return row

    def audio(self, code, request_id):
        self.validate_voice()
        row = self.ledger.get_request(code, request_id)
        if row and row["status"] == "settled":
            audio = self.cache.get((self.subject(code), self.voice.binding(), request_id))
            if audio is not None:
                return audio
        raise VoiceError("voice_audio_unavailable", 404)
