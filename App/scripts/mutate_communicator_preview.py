"""Run three deliberate regressions against the loopback preview's behavioral tests."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

APP=Path(__file__).resolve().parents[1]
CASES=[
    ("production_verification","backend.snow_app.public_main",
     "preview_verification = public_settings.allow_insecure_dev and getattr(",
     "preview_verification = getattr(",
     "tests/test_communicator_preview_access.py::test_new_byok_subject_requires_production_verification[False-True-403]"),
    ("demo_all_members","scripts.communicator_demo_round","optional[:count], optional, required","optional, optional, required",
     "tests/test_communicator_demo_round.py::test_demo_director_uses_required_then_at_most_two_volunteers"),
    ("demo_ignores_stop","scripts.communicator_demo_round","self.stopped_count = count","self.stopped_count = None",
     "tests/test_communicator_demo_round.py::test_demo_stop_replays_only_committed_prefix_and_early_stop_costs_nothing"),
]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    rows=[]
    for name,module,old,new,node in CASES:
        program=f"""
from pathlib import Path
import importlib,pytest
m=importlib.import_module({module!r})
f=Path(m.__file__)
source=f.read_text(encoding="utf8")
assert source.count({old!r})==1
exec(compile(source.replace({old!r},{new!r}),str(f),"exec"),m.__dict__)
raise SystemExit(pytest.main(["-q","-p","no:cacheprovider",{node!r}]))
"""
        run=subprocess.run([sys.executable,"-B","-"],input=program.encode("utf8"),cwd=APP,
                           env={**os.environ,"PYTHONIOENCODING":"utf8"},capture_output=True)
        killed=run.returncode==1 and b"1 failed" in run.stdout
        rows.append({"mutation":name,"expected_test":node,"detected":killed})
        print(name,killed)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(rows,indent=2)+"\n",encoding="utf8")
    return int(not all(r["detected"] for r in rows))


if __name__=="__main__":
    raise SystemExit(main())
