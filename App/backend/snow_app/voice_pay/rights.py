"""Trust boundaries between a signed assistant response and a voice provider."""
from dataclasses import dataclass, field
from uuid import UUID

from ..voice_v1.security import ReplySigner, Voice, VoiceError, require


@dataclass(frozen=True)
class VerifiedLine:
    subject: str
    character_id: str
    text: str = field(repr=False)
    request_id: str
    utterance_index: int
    style: str


def verify_line(signer: ReplySigner, *, subject: str, character_id: str,
                text: str, attestation: str) -> VerifiedLine:
    claims = signer.verify(attestation, subject=subject, character_id=character_id, text=text)
    try:
        request_id = str(UUID(claims["request"]))
    except (ValueError, TypeError, AttributeError):
        raise VoiceError("reply_attestation_invalid", 403) from None
    require(request_id == claims["request"] and type(claims["utterance"]) is int
            and 0 <= claims["utterance"] < 22, "reply_attestation_invalid", 403)
    return VerifiedLine(subject, character_id, text, request_id, claims["utterance"], claims["style"])


def authorize_voice(voice: Voice, *, private_loopback: bool = False) -> None:
    if private_loopback and voice.kind == "private_clone":
        return
    require(voice.public_allowed(), "voice_rights_required", 403)
