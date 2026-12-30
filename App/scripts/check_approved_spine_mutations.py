"""Prove the synthetic product-stage tests detect the previous regressions."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

APP=Path(__file__).resolve().parents[1]
MUTATIONS=[
    ('no_ordinary_yield','preparation.mjs','this.now()-this.lastOrdinary>=this.fairnessMs','false','wall-clock timer'),
    ('warm_disabled','warm-slot.mjs','if(!this.enabled||this.disposed)','if(true)','prepared actor is consumed'),
    ('drop_prefetch_memory_budget','warm-slot.mjs','||!this.canFit(asset,null)','', 'speculation refuses insufficient budget'),
    ('reset_clock','approved-actor.mjs','pose.actor.trigger(pose.recipe.trigger,value.live?time:', 'pose.actor.trigger(pose.recipe.trigger,value.live?0:', 'controller changes retain'),
    ('action_opens_mouth','approved-actor.mjs','if(!speaking)return;', '', 'speech borrows only native'),
    ('retained_webgl','webgl.mjs',"gl.getExtension('WEBGL_lose_context')?.loseContext();", '', 'renderer'),
    ('bad_mesh_trim','approved-actor.mjs','offsetX:g.offset[0]*scale','offsetX:g.offset[0]', '1024 mesh UVs'),
]


def run(root):
    return subprocess.run(['node','--test','--test-reporter=tap',
        *(str(f) for f in sorted((root/'public_frontend_src/tests').glob('*.test.mjs')))],
        cwd=root,capture_output=True,text=True,encoding='utf8')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('output',type=Path);args=p.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    if args.output.exists():raise ValueError('Choose a new evidence file')
    rows=[]
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        root=Path(temp).resolve();stage=root/'public_frontend/modules/character-stage'
        shutil.copytree(APP/'public_frontend/modules/character-stage',stage)
        shutil.copyfile(APP/'public_frontend/modules/ios-bridge.mjs',stage.parent/'ios-bridge.mjs')
        shutil.copytree(APP/'public_frontend_src/spine-stage',root/'public_frontend_src/spine-stage',ignore=shutil.ignore_patterns('preview','motion-review'))
        tests=root/'public_frontend_src/tests';tests.mkdir()
        for name in ['spine-approved-stage.test.mjs','spine-stage-renderer.test.mjs','spine-stage-fairness.test.mjs']:
            shutil.copyfile(APP/'public_frontend_src/tests'/name,tests/name)
        baseline=run(root)
        if baseline.returncode:raise RuntimeError(baseline.stdout+baseline.stderr)
        for name,file,before,after,expected in MUTATIONS:
            dest=stage/file;original=dest.read_text(encoding='utf8')
            if original.count(before)!=1:raise ValueError('Mutation does not match '+name)
            dest.write_text(original.replace(before,after),encoding='utf8')
            result=run(root);dest.write_text(original,encoding='utf8')
            failed=[line for line in result.stdout.splitlines() if line.startswith('not ok ')]
            rows.append(dict(name=name,failed=failed,caught=bool(result.returncode and failed and any(expected in line for line in failed))))
    args.output.write_text(json.dumps(rows,indent=2),encoding='utf8')
    if not all(row['caught'] for row in rows):raise SystemExit(1)
