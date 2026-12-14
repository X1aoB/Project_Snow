"""Offline candidate checks; only synthetic tests, local inputs and ignored evidence."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as f:
        f.write(text.encode("utf-8"))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--reserve", required=True, type=Path)
    args = parser.parse_args()
    package, evidence = args.package.resolve(), args.evidence.resolve()
    if not evidence.is_relative_to(APP / "runtime") or not package.is_relative_to(APP / "runtime"):
        raise ValueError("only this worktree's ignored runtime directory")
    sums = (package / "SHA256SUMS").read_bytes()
    assert b"\r" not in sums
    for line in sums.decode().splitlines():
        expected, name = line.split("  ", 1)
        assert sha(package / name) == expected, name
    protected = ["App/public_frontend", "App/public_frontend_src/src", "App/public_frontend_src/build.mjs",
                 "App/public_frontend_src/package.json", "App/public_frontend_src/package-lock.json", "App/backend", "App/infra", "App/config", "AGENTS.md"]
    subprocess.run(["git", "diff", "--exit-code", "9e44c7d8", "--", *protected], cwd=ROOT, check=True, capture_output=True)
    w1 = json.loads((APP / "runtime/spine-stage-assets/versions/2026.11.02.w1.3/manifest.json").read_bytes())
    original = []
    for c in w1["characters"]:
        for file in c["source_files"].values():
            assert sha(args.reserve / file["path"]) == file["sha256"]
            original.append(file["sha256"])
    tests = subprocess.run(["node", "--test", "tests/*.test.mjs"], cwd=APP / "public_frontend_src", capture_output=True, encoding="utf-8")
    write(evidence / "node-tests.txt", tests.stdout + tests.stderr)
    assert tests.returncode == 0
    source = APP / "public_frontend_src"
    mutations = [
        ("text-guard", " || channel !== 'in_person'", "", "zero dynamic requests"),
        ("motion-guard", "if (reduced()) { report('reduced_motion'); return; }", "", "zero dynamic requests"),
        ("late-dispose", "if (!current()) { candidate.dispose(); element.remove(); return; }", "if (!current()) { element.remove(); return; }", "late renderer"),
        ("mobile-fps", "new FrameClock(mobile ? 30 : 60)", "new FrameClock(60)", "mobile controller"),
    ]
    mutations = [(name, "character-stage.mjs", old, new, assertion) for name, old, new, assertion in mutations]
    mutations += [
        ("pair-mix", "animation.mjs", "body.mixDuration = entry.mix[previous?.sourceLoop] || 0.25;", "body.mixDuration = 0.25;", "actual renderer"),
        ("pause-mouth", "playback.mjs", "if (paused) { this.motion = 'none'; this.animation?.mouthTo(false); }", "if (paused) { this.motion = 'none'; }", "actual renderer"),
        ("event-replay", "playback.mjs", "const fresh = !!value.eventKey && value.eventKey !== this.eventKey;", "const fresh = !!value.eventKey;", "actual renderer"),
        ("history-motion", "playback.mjs", "this.motion = value.live ? value.stageMotion : 'none'", "this.motion = value.stageMotion", "actual renderer"),
        ("framing-pad", "geometry.mjs", "const pad = (top - y) * 0.025;", "const pad = 0;", "actual renderer"),
        ("slide", "playback.mjs", "return start + (end - start) * p * p * (3 - 2 * p);", "return end;", "same context"),
        ("mapping-load", "resources.mjs", "...(character.mapping ? [character.mapping] : [])", "...[]", "asset source fetches"),
        ("talk-source", "animation.mjs", "const talkSource = entry.talk_source || entry.loop;", "const talkSource = entry.loop;", "actual renderer"),
        ("budget", "webgl.mjs", "skeletonBytes: sum('skeletonBytes')", "skeletonBytes: 0", "large DPR"),
    ]
    caught = []
    for name, filename, old, new, assertion in mutations:
        target = evidence / "mutations" / name
        shutil.copytree(source / "spine-stage", target / "spine-stage")
        (target / "tests").mkdir()
        for file in (source / "tests").glob("spine-stage*.test.mjs"):
            shutil.copyfile(file, target / "tests" / file.name)
        controller = target / "spine-stage" / filename
        text = controller.read_text(encoding="utf-8")
        assert text.count(old) == 1
        controller.write_bytes(text.replace(old, new).encode())
        run = subprocess.run(["node", "--test", "--test-reporter=tap", "tests/spine-stage*.test.mjs"], cwd=target, capture_output=True, encoding="utf-8")
        failures = [line for line in run.stdout.splitlines() if line.startswith("not ok")]
        assert run.returncode == 1 and any(assertion in line for line in failures), name
        write(target / "result.txt", run.stdout + run.stderr)
        caught.append({"mutation": name, "failures": failures})
    result = {"originalSourceHashesChecked": len(original), "packageFilesChecked": len(sums.decode().splitlines()),
              "protectedPathsUnchanged": protected, "mutationsCaught": caught, "testsExit": tests.returncode,
              "packageSHA256SUMS": sha(package / "SHA256SUMS"), "productionIntegrated": False, "humanApproval": False}
    write(evidence / "offline-verification.json", json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
