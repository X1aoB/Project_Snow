"""Build the voice library for this computer from the September recordings.


The September voice-lab run is read only. Every character's prepared reference clips are copied, her own words from
the transcripts become the lines to try a voice with, and each character gets two placeholder agreements whose first
line marks them as local (``voice_draw.library.LOCAL_TEST_RIGHTS``). Only a development site on its own computer
accepts those, so this library gives no voice anywhere else. An existing version is never overwritten.

    python scripts/build_voice_library.py --runs <voice-lab runs folder> --version 2026.12.10.1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from backend.snow_app.voice_draw.library import LOCAL_TEST_RIGHTS, MODELS, SCHEMA, load_library, wave_seconds  # noqa: E402
from scripts.build_output import finish_directory  # noqa: E402

# Two prepared references per character (A, B). 米娅's later run added two more. 琴诺's "morso" variant is another
# speaker and stays out; so does the old smoke test.
MAIN = "2026-09-07-all-characters/references"
EXTRA = {"702f4375675b": ("2026-09-08-mia-v2/references",)}
MODEL = "qwen-audio-3.1-tts-plus"
_CHARACTER = re.compile(r"[0-9a-f]{12}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_DEVICE = re.compile(r"(?i)(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\.|$)")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def references(runs: Path) -> dict[str, list[Path]]:
    """Clip folders (each with reference.wav and transcript.txt) per character, in a fixed order."""
    found: dict[str, list[Path]] = {}
    for folder in sorted((runs / MAIN).iterdir()):
        if folder.is_dir() and _CHARACTER.fullmatch(folder.name):
            found[folder.name] = [side for side in sorted(folder.iterdir()) if (side / "reference.wav").is_file()]
    for character, extras in EXTRA.items():
        for extra in extras:
            found.setdefault(character, []).extend(
                candidate for candidate in sorted((runs / extra).iterdir()) if (candidate / "reference.wav").is_file())
    return found


def build(runs: Path, out: Path, version: str) -> dict:
    # A version must identify exactly one child directory even on Windows.
    if not re.fullmatch(r"[0-9A-Za-z._-]{1,40}", version) or version.endswith(".") or _DEVICE.match(version):
        raise SystemExit("unsafe version")
    target = out / version
    if target.exists() or target.is_symlink():
        raise SystemExit(f"{target} already exists; pick a new version")
    if out.resolve().is_relative_to(runs.resolve()):
        raise SystemExit("the reference recordings are read only")
    if MODEL not in MODELS:
        raise SystemExit("the library model is no longer accepted by the site")
    out.mkdir(parents=True, exist_ok=True)
    # The previous version or another run can own <version>.staging. Only clean up
    # the private directory allocated for this invocation, on the same filesystem.
    with tempfile.TemporaryDirectory(prefix=".snow-voice-", dir=out) as workspace:
        staging = Path(workspace) / "library"
        result = _prepare(runs, staging, version)
        try:
            finish_directory(staging, target)
        except FileExistsError:
            raise SystemExit(f"{target} already exists; pick a new version") from None
        return result


def _prepare(runs: Path, staging: Path, version: str) -> dict:
    (staging / "clips").mkdir(parents=True)
    (staging / "rights").mkdir()
    entries = []
    for character, folders in references(runs).items():
        clips, lines, seen = [], [], set()
        for folder in folders:
            data = (folder / "reference.wav").read_bytes()
            digest = sha(data)
            if digest in seen:
                continue  # a rerun that only repeats an earlier clip
            seen.add(digest)
            if not 5 <= wave_seconds(data) <= 60:
                raise SystemExit(f"{character}: a clip is outside 5 to 60 seconds")
            clip_id = "abcdefghijkl"[len(clips)]
            name = f"clips/{character}-{clip_id}.wav"
            (staging / name).write_bytes(data)
            clips.append({"id": clip_id, "file": name, "sha256": digest})
            words = _CONTROL.sub(" ", (folder / "transcript.txt").read_text(encoding="utf-8")).strip()
            if 2 <= len(words) <= 200 and words not in lines:
                lines.append(words)
        if not clips or not lines:
            raise SystemExit(f"{character}: no usable clip or line")
        rights = {"user_account_clone": True}
        for party in ("performer", "game_owner"):
            text = LOCAL_TEST_RIGHTS + f"本机测试用的占位文件，不是授权。角色 {character}，{party}。\n".encode()
            (staging / "rights" / f"{character}-{party}.txt").write_bytes(text)
            rights[party] = {"file": f"rights/{character}-{party}.txt", "sha256": sha(text)}
        entries.append({"character_id": character, "clips": clips, "lines": lines[:20], "rights": rights})
    document = {"schema": SCHEMA, "model": MODEL, "characters": entries}
    (staging / "library.json").write_text(json.dumps(document, ensure_ascii=False, indent=1), encoding="utf-8")
    loaded = load_library(staging, local_test_rights=True)
    if len(loaded.characters) != len(entries) or loaded.left_out:
        raise SystemExit("the site does not accept every character of this library")
    if load_library(staging).characters:
        raise SystemExit("placeholder agreements must not count outside a development site")
    return {"version": version, "characters": len(entries), "clips": sum(len(item["clips"]) for item in entries)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, required=True, help="the September voice-lab runs folder (read only)")
    parser.add_argument("--version", required=True, help="for example 2026.12.10.1")
    parser.add_argument("--out", type=Path, default=APP / "runtime/voice-library")
    args = parser.parse_args()
    print(json.dumps(build(args.runs.resolve(), args.out, args.version)))


if __name__ == "__main__":
    main()
