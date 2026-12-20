"""The local voice library is built from the September runs: every character's clips, nothing for anyone else."""
from __future__ import annotations

from unittest.mock import Mock

import json

import pytest

from backend.snow_app.voice_draw.library import load_library
from scripts import build_output
from scripts import build_voice_library as builder
from tests.test_voice_draw import tone

MIA, OTHER = "702f4375675b", "1b0a6b35719a"


def september(root):
    """The shape of the 2026-09 voice-lab runs, with synthetic tones and lines."""
    def reference(folder, pitch, words):
        folder.mkdir(parents=True)
        (folder / "reference.wav").write_bytes(tone(6, pitch))
        (folder / "transcript.txt").write_text(words + "\n", encoding="utf-8")
    main = root / builder.MAIN
    for number, character in enumerate((OTHER, MIA)):
        reference(main / character / "A", 200 + number * 50, f"合成台词{number}甲。")
        reference(main / character / "B", 210 + number * 50, f"合成台词{number}乙。")
    reference(main / (OTHER + "-morso") / "A", 400, "另一个说话人。")  # a variant, not a character of the site
    reference(main / "reused-smoke" / "A", 410, "旧的冒烟测试。")
    extra = root / builder.EXTRA[MIA][0]
    reference(extra / "candidate-1", 300, "米娅后来的录音。")
    reference(extra / "candidate-2", 250, "合成台词1甲。")  # repeats her first clip: kept once
    (extra / "candidate-2" / "reference.wav").write_bytes((main / MIA / "A" / "reference.wav").read_bytes())
    return root


def test_every_character_gets_her_own_clips_and_lines_and_nothing_else(tmp_path):
    runs, out = september(tmp_path / "runs"), tmp_path / "library"
    assert builder.build(runs, out, "fixture.1") == {"version": "fixture.1", "characters": 2, "clips": 5}
    library = load_library(out / "fixture.1")
    assert set(library.characters) == {OTHER, MIA}
    assert [clip.clip_id for clip in library.characters[MIA].clips] == ["a", "b", "c"]
    assert library.characters[MIA].lines == ("合成台词1甲。", "合成台词1乙。", "米娅后来的录音。")
    assert not library.local_test
    assert {p.name for p in (out / "fixture.1").iterdir()} == {"clips", "library.json"}
    document = json.loads((out / "fixture.1" / "library.json").read_bytes())
    assert all(set(row) == {"character_id", "clips", "lines"} for row in document["characters"])
    with pytest.raises(SystemExit, match="already exists"):
        builder.build(runs, out, "fixture.1")
    assert not (out / "fixture.1.staging").exists()


def test_a_clip_too_short_to_clone_stops_the_build(tmp_path):
    runs, out = september(tmp_path / "runs"), tmp_path / "library"
    (runs / builder.MAIN / OTHER / "B" / "reference.wav").write_bytes(tone(2, 220))
    with pytest.raises(SystemExit, match="5 to 60 seconds"):
        builder.build(runs, out, "fixture.2")
    assert not (out / "fixture.2").exists()


def test_two_builds_from_the_same_inputs_have_the_same_pin(tmp_path):
    runs, out = september(tmp_path / "runs"), tmp_path / "library"
    builder.build(runs, out, "first")
    builder.build(runs, out, "second")
    for folder in ("first", "second"):
        assert not load_library(out / folder).local_test
    assert (out / "first/library.json").read_bytes() == (out / "second/library.json").read_bytes()


def test_build_only_cleans_its_own_temporary_directory(tmp_path):
    runs, out = september(tmp_path / "runs"), tmp_path / "library"
    previous = out / "fixture.4.staging"
    previous.mkdir(parents=True)
    marker = previous / "keep"
    marker.write_bytes(b"another review")
    builder.build(runs, out, "fixture.4")
    assert marker.read_bytes() == b"another review"
    (runs / builder.MAIN / OTHER / "B" / "reference.wav").write_bytes(tone(2, 220))
    with pytest.raises(SystemExit, match="5 to 60 seconds"):
        builder.build(runs, out, "fixture.5")
    assert set(out.iterdir()) == {previous, out / "fixture.4"}


def test_build_checks_output_before_creating_or_removing_anything(tmp_path):
    source = tmp_path / "runs"
    source.mkdir()
    for version in (".", "..", "../another", "folder/version", "", "fixture.", "nul", "Com1.wav"):
        with pytest.raises(SystemExit, match="unsafe version"):
            builder.build(source, tmp_path / "out", version)
    with pytest.raises(SystemExit, match="read only"):
        builder.build(source, source / "library", "fixture.6")
    assert not list(source.iterdir()) and not (tmp_path / "out").exists()


def _locked(code):
    error = PermissionError("synthetic directory lock")
    error.winerror = code
    return error


def test_rename_is_retried_for_a_short_windows_lock_only(tmp_path, monkeypatch):
    staging, delays = Mock(), []
    monkeypatch.setattr(build_output, "sleep", delays.append)
    staging.rename.side_effect = [_locked(5), _locked(32), _locked(33), None]
    build_output.finish_directory(staging, tmp_path / "ready")
    assert staging.rename.call_count == 4 and 0 < sum(delays) < 2
    for code, expected in ((5, 6), (13, 1)):
        staging = Mock()
        delays.clear()
        staging.rename.side_effect = _locked(code)
        with pytest.raises(PermissionError):
            build_output.finish_directory(staging, tmp_path / "blocked")
        assert staging.rename.call_count == expected and len(delays) == expected - 1 and sum(delays) < 2


def test_rename_never_replaces_a_version_completed_by_another_run(tmp_path, monkeypatch):
    runs, out = september(tmp_path / "runs"), tmp_path / "library"
    target = out / "ready"
    rename = Mock(side_effect=_locked(32))
    monkeypatch.setattr(type(target), "rename", rename)
    monkeypatch.setattr(build_output, "sleep", lambda delay: target.mkdir())
    with pytest.raises(SystemExit, match="already exists"):
        builder.build(runs, out, "ready")
    assert rename.call_count == 1 and target.is_dir() and list(out.iterdir()) == [target]
