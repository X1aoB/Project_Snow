"""A server-side manifest pins each clip and its audition lines. Legacy metadata is ignored."""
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
MAX_CLIP = 10 * 1024 * 1024
MEDIA = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4"}
_CHARACTER = re.compile(r"[0-9a-f]{12}")
_CLIP = re.compile(r"[a-z0-9]{1,12}")
_PLAIN = re.compile(r"[^\x00-\x1f\x7f]+")


class LibraryError(ValueError):
    pass


def _require(condition, message: str = "voice_library_invalid") -> None:
    if not condition:
        raise LibraryError(message)


def _inside(root: Path, relative) -> Path:
    _require(isinstance(relative, str) and 0 < len(relative) <= 200 and not relative.startswith(("/", "\\")))
    parts = relative.split("/")
    _require(not any(part in ("", ".", "..") or chr(92) in part or ":" in part for part in parts))
    path = root.joinpath(*parts)
    _require(path.resolve() == path)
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
        _require(self.path.resolve() == self.path and self.path.stat().st_size <= MAX_CLIP, "voice_clip_changed")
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
    local_test: bool = False

    def describe(self) -> list[dict]:
        return [{"character_id": item.character_id, "clips": len(item.clips), "lines": len(item.lines)}
                for item in self.characters.values()]


def _clip(root: Path, item, seen: set) -> Clip:
    _require(isinstance(item, dict) and isinstance(item.get("id"), str) and _CLIP.fullmatch(item["id"]) and item["id"] not in seen)
    seen.add(item["id"])
    path = _inside(root, item.get("file"))
    _require(path.parent == root / "clips" and path.stat().st_size <= MAX_CLIP, "voice_clip_format")
    media_type = MEDIA.get(path.suffix.lower())
    _require(media_type is not None, "voice_clip_format")
    data = path.read_bytes()
    _require(len(data) <= MAX_CLIP and isinstance(item.get("sha256"), str) and _sha(data) == item["sha256"], "voice_clip_changed")
    if media_type == "audio/wav":
        _require(5 <= wave_seconds(data) <= 60, "voice_clip_length")
    return Clip(item["id"], path, item["sha256"], media_type)


def load_library(root, *, allow_demo: bool = False, expected_digest: str | None = None) -> Library:
    root = Path(root).absolute()
    _require(root.resolve() == root and root.is_dir(), "voice_library_file_missing")
    file = _inside(root, "library.json")
    _require(file.stat().st_size <= 1024 * 1024)
    raw = file.read_bytes()
    if expected_digest is not None:
        _require(_sha(raw) == expected_digest, "voice_library_changed")
    document = json.loads(raw)
    _require(isinstance(document, dict) and document.get("schema") == SCHEMA and document.get("model") in MODELS)
    demo = document.get("demo", False)
    _require(type(demo) is bool and (not demo or allow_demo and expected_digest is None), "voice_demo_only")
    entries = document.get("characters")
    _require(isinstance(entries, list) and 0 < len(entries) <= 64)
    characters = {}
    for entry in entries:
        _require(isinstance(entry, dict) and isinstance(entry.get("character_id"), str) and _CHARACTER.fullmatch(entry["character_id"]))
        identifier = entry["character_id"]
        _require(identifier not in characters and all(identifier[:8] != other[:8] for other in characters))
        clips, seen = entry.get("clips"), set()
        _require(isinstance(clips, list) and 0 < len(clips) <= 64)
        lines = entry.get("lines")
        _require(isinstance(lines, list) and 0 < len(lines) <= 20
                 and all(isinstance(line, str) and 2 <= len(line) <= 200 and _PLAIN.fullmatch(line) for line in lines))
        tones = entry.get("tones") or {}
        _require(isinstance(tones, dict) and set(tones) <= set(STYLES)
                 and all(isinstance(tone, str) and len(tone) <= 100 and (not tone or _PLAIN.fullmatch(tone)) for tone in tones.values()))
        characters[identifier] = Character(identifier, tuple(_clip(root, item, seen) for item in clips), tuple(lines), dict(tones))
    return Library(document["model"], characters, demo)
