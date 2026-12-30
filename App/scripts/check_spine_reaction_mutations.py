"""Run synthetic regressions against each named fault in a temporary checkout."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

APP = Path(__file__).resolve().parents[1]
CASES = [
    ("wrong_face", "reaction-overlay.mjs", "const state = row[variant]", "const state = row.standard",
     "spine-reaction-overlay", "chosen variant"),
    ("face_stranded", "reaction-overlay.mjs", "if (!(time > 0 && time < end)) return 0;",
     "if (time <= 0) return 0; if (time >= end) return 1;",
     "spine-reaction-overlay", "running gesture"),
    ("party_wrong_actor", "webgl.mjs", "snapshot.characters?.find(c => c.characterId === actor.characterId)",
     "snapshot.characters?.[0]", "spine-stage-renderer", "reviewed bone cue"),
    ("static_reduced_motion_load", "character-stage.mjs", "if (reduced()) { report('reduced_motion'); return; }",
     "", "spine-stage", "disabled, text"),
    ("speech_mouth_overwritten", "reaction-overlay.mjs", "if (!speaking && !mouthDisabled &&",
     "if (!mouthDisabled &&", "spine-reaction-overlay", "speech and both closed-mouth"),
    ("seek_accumulates_bones", "reaction-overlay.mjs", "restoreReactionBones(savedBones);",
     "", "spine-stage-renderer", "reviewed bone cue"),
    ("bubu_loses_brows", "reaction-overlay.mjs", "applyPart(face.brows, skeleton, face.time, weight);",
     "", "spine-bubu-expression", "020 repeated"),
    ("bubu_crosses_looks", "animation.mjs", "['look-020','look-020a'].includes(lookId)",
     "true", "spine-bubu-expression", "both approved outfits"),
]


def run(test, pattern):
    return subprocess.run(["node", "--test", "--test-reporter=tap", "--test-name-pattern=" + pattern, str(test)],
                          capture_output=True, text=True, encoding="utf8")


def verify(output):
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise ValueError("Choose a new evidence file")
    rows = []
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        stage = root / "public_frontend/modules/character-stage"
        shutil.copytree(APP / "public_frontend/modules/character-stage", stage)
        shutil.copyfile(APP / "public_frontend/modules/ios-bridge.mjs", stage.parent / "ios-bridge.mjs")
        source = root / "public_frontend_src"
        shutil.copytree(APP / "public_frontend_src/spine-stage", source / "spine-stage",
                        ignore=shutil.ignore_patterns("preview", "phone-review", "motion-review"))
        tests = source / "tests"
        tests.mkdir()
        for name, module, before, after, suite, pattern in CASES:
            test = tests / (suite + ".test.mjs")
            shutil.copyfile(APP / "public_frontend_src/tests" / test.name, test)
            baseline = run(test, pattern)
            if baseline.returncode or f"ok 1 - {pattern}" not in baseline.stdout:
                raise RuntimeError(baseline.stdout + baseline.stderr)
            file = stage / module
            original = file.read_text(encoding="utf8")
            if original.count(before) != 1:
                raise ValueError("Ambiguous fault location for " + name)
            file.write_text(original.replace(before, after), encoding="utf8")
            result = run(test, pattern)
            file.write_text(original, encoding="utf8")
            failed = [line for line in result.stdout.splitlines() if line.startswith("not ok ") and pattern in line]
            rows.append({"fault": name, "caught": bool(result.returncode and failed), "failed": failed})
    with output.open("x", encoding="utf8") as stream:
        json.dump(rows, stream, indent=2)
    return all(row["caught"] for row in rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    raise SystemExit(0 if verify(parser.parse_args().output) else 1)
