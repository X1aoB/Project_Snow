"""Exercise the bone-motion review tests against known animation regressions in memory."""
from argparse import ArgumentParser
import json
from pathlib import Path
from types import ModuleType

APP = Path(__file__).resolve().parents[1]
MUTATIONS = [
    ("end_pose_leaks", "(15,0)", "(15,.4)"),
    ("face_or_arm_tracks_leak", "if bone in arm_names or bone in face_only:continue", "if False:continue"),
    ("timebase_not_30fps", '"time":frame/30', '"time":frame/28'),
]


def main(output):
    import sys
    sys.path.insert(0, str(APP))
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location("motion_cases", APP / "tests/test_spine_motion_review.py")
    tests = module_from_spec(spec)
    spec.loader.exec_module(tests)
    source = (APP / "scripts/build_spine_motion_review.py").read_text(encoding="utf8")
    cases = [f for name, f in vars(tests).items() if name.startswith("test_")]
    for test in cases:
        test()
    results = []
    for name, before, after in MUTATIONS:
        if before not in source:
            raise ValueError(name)
        module = ModuleType("mutated_review")
        module.__file__ = str(APP / "scripts/build_spine_motion_review.py")
        exec(compile(source.replace(before, after), module.__file__, "exec"), module.__dict__)
        tests.generate = module.generate
        failures = []
        for test in cases:
            try:
                test()
            except AssertionError:
                failures.append(test.__name__)
        results.append({"fault": name, "caught": bool(failures), "tests": failures})
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf8") as stream:
        json.dump(results, stream, indent=2)
    if not all(row["caught"] for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    main(parser.parse_args().output)
