"""The voice library on disk: per character the recorded clips, the lines to try a voice with, and two agreements.

Nothing here is in the repository. The operator keeps it in one folder:

    library.json
    clips/<file>.wav            what a visitor's account clones from
    rights/<file>               the voice actor's and the game operator's written agreements

A character whose agreements are missing, changed, or do not allow cloning in a visitor's account is left out, and
the site behaves as if it had no voice for her.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA = "project-snow-voice-library-1"
# The voices were chosen with this model (2026-10-21). Another model needs every voice cloned again.
MODELS = frozenset({"qwen-audio-3.1-tts-plus"})
STYLES = ("neutral", "happy", "sad", "angry", "gentle", "serious")
TONES = {"neutral": "", "happy": "开心", "sad": "悲伤", "angry": "生气", "gentle": "温柔", "serious": "严肃"}
PARTIES = ("performer", "game_owner")
# Development-only agreements never enable a voice on the released service.
LOCAL_TEST_RIGHTS = b"project-snow-local-test-rights-1\n"
MAX_CLIP = 10 * 1024 * 1024
MEDIA = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4"}
_CHARACTER = re.compile(r"[0-9a-f]{12}")
_CLIP = re.compile(r"[a-z0-9]{1,12}")
_SHA = re.compile(r"[0-9a-f]{64}")
_PLAIN = re.compile(r"[^\x00-\x1f\x7f]+")


class LibraryError(ValueError):
    pass


def _require(condition, message: str = "voice_library_invalid") -> None:
    if not condition:
        raise LibraryError(message)


def _inside(root: Path, relative) -> Path:
    _require(isinstance(relative, str) and 0 < len(relative) <= 200 and not relative.startswith(("/", "\\")))
    path = (root / relative).resolve()
    _require(path.is_relative_to(root) and path.is_file() and not path.is_symlink(), "voice_library_file_missing")
    return path


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def wave_seconds(data: bytes) -> float:
    """Seconds of a 16-bit WAV that the vendor accepts (at least 16 kHz). Anything else is refused."""
    _require(len(data) >= 44 and data[:4] == b"RIFF" and data[8:12] == b"WAVE", "voice_clip_format")
    at, rate, channels, frames = 12, 0, 0, None
    while at + 8 <= len(data):
        kind, size = data[at:at + 4], struct.unpack("<I", data[at + 4:at + 8])[0]
        if kind == b"fmt " and size >= 16:
            codec, channels, rate, _, _, bits = struct.unpack("<HHIIHH", data[at + 8:at + 24])
            _require(codec in (1, 0xFFFE) and bits == 16 and channels in (1, 2) and rate >= 16000, "voice_clip_format")
        elif kind == b"data":
            _require(rate and channels, "voice_clip_format")
            frames = min(size, len(data) - at - 8) // (2 * channels)
            break
        at += 8 + size + (size & 1)
    _require(frames is not None, "voice_clip_format")
    return frames / rate


@dataclass(frozen=True)
class Clip:
    clip_id: str
    path: Path = field(repr=False)
    sha256: str = field(repr=False)
    media_type: str

    def read(self) -> bytes:
        """The bytes, checked again: a clip replaced on disk is never sent."""
        data = self.path.read_bytes()
        _require(len(data) <= MAX_CLIP and _sha(data) == self.sha256, "voice_clip_changed")
        return data


@dataclass(frozen=True)
class Character:
    character_id: str
    clips: tuple[Clip, ...]
    lines: tuple[str, ...] = field(repr=False)
    tones: dict = field(default_factory=dict, repr=False)

    @property
    def prefix(self) -> str:
        """Part of every voice name this site creates for her. The vendor allows ten letters and digits."""
        return "xj" + self.character_id[:8]

    def tone(self, style: str) -> str:
        return self.tones.get(style, TONES.get(style, ""))


@dataclass(frozen=True)
class Library:
    model: str
    characters: dict
    # Named in the file but left out, for the operator: no agreement, a changed one, or one without visitor accounts.
    left_out: tuple = ()
    # Somebody here only has placeholder agreements: the local test build, which the page says it is.
    local_test: bool = False

    def describe(self) -> list[dict]:
        return [{"character_id": item.character_id, "clips": len(item.clips), "lines": len(item.lines)}
                for item in self.characters.values()]


def _agreed(root: Path, rights, local_test_rights: bool = False) -> bool:
    if not isinstance(rights, dict) or rights.get("user_account_clone") is not True:
        return False
    hashes = []
    for party in PARTIES:
        proof = rights.get(party)
        if not isinstance(proof, dict) or not isinstance(proof.get("sha256"), str) or not _SHA.fullmatch(proof["sha256"]):
            return False
        try:
            path = _inside(root, proof.get("file"))
        except LibraryError:
            return False
        data = path.read_bytes()
        if _sha(data) != proof["sha256"] or (data.startswith(LOCAL_TEST_RIGHTS) and not local_test_rights):
            return False
        hashes.append(proof["sha256"])
    return len(set(hashes)) == len(PARTIES)


def _clip(root: Path, item, seen: set) -> Clip:
    _require(isinstance(item, dict) and isinstance(item.get("id"), str) and _CLIP.fullmatch(item["id"]) and item["id"] not in seen)
    seen.add(item["id"])
    path = _inside(root, item.get("file"))
    media_type = MEDIA.get(path.suffix.lower())
    _require(media_type is not None, "voice_clip_format")
    data = path.read_bytes()
    _require(len(data) <= MAX_CLIP and isinstance(item.get("sha256"), str) and _sha(data) == item["sha256"], "voice_clip_changed")
    if media_type == "audio/wav":
        _require(5 <= wave_seconds(data) <= 60, "voice_clip_length")
    return Clip(item["id"], path, item["sha256"], media_type)


def load_library(root, *, local_test_rights: bool = False) -> Library:
    """``local_test_rights`` only for a development site on its own computer (``PUBLIC_ALLOW_INSECURE_DEV``)."""
    root = Path(root).resolve()
    file = _inside(root, "library.json")
    raw = file.read_bytes()
    _require(len(raw) <= 1024 * 1024)
    document = json.loads(raw)
    _require(isinstance(document, dict) and document.get("schema") == SCHEMA and document.get("model") in MODELS)
    entries = document.get("characters")
    _require(isinstance(entries, list) and len(entries) <= 64)
    characters, left_out, placeholders = {}, [], False
    for entry in entries:
        _require(isinstance(entry, dict) and isinstance(entry.get("character_id"), str) and _CHARACTER.fullmatch(entry["character_id"]))
        identifier = entry["character_id"]
        _require(identifier not in characters and identifier not in left_out)
        if not _agreed(root, entry.get("rights"), local_test_rights):
            left_out.append(identifier)
            continue
        clips, seen = entry.get("clips"), set()
        _require(isinstance(clips, list) and 0 < len(clips) <= 64)
        lines = entry.get("lines")
        _require(isinstance(lines, list) and 0 < len(lines) <= 20
                 and all(isinstance(line, str) and 2 <= len(line) <= 200 and _PLAIN.fullmatch(line) for line in lines))
        tones = entry.get("tones") or {}
        _require(isinstance(tones, dict) and set(tones) <= set(STYLES)
                 and all(isinstance(tone, str) and len(tone) <= 100 and (not tone or _PLAIN.fullmatch(tone)) for tone in tones.values()))
        characters[identifier] = Character(identifier, tuple(_clip(root, item, seen) for item in clips), tuple(lines), dict(tones))
        placeholders = placeholders or any(_inside(root, entry["rights"][party]["file"]).read_bytes().startswith(LOCAL_TEST_RIGHTS)
                                           for party in PARTIES)
    return Library(document["model"], characters, tuple(left_out), placeholders)
