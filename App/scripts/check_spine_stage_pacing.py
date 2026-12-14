"""Synthetic controller pacing and mutations, in isolated temporary copies."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

APP = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    parent = APP/'runtime/spine-pacing-tests'; parent.mkdir(parents=True, exist_ok=True)
    original = (APP/'public_frontend/modules/character-stage/character-stage.mjs').read_text(encoding='utf8')
    model_original = (APP/'public_frontend/modules/character-stage/model.mjs').read_text(encoding='utf8')
    mutations = {
        'callback_execution_time': ('clock.tick(Math.max(now, frameFloor))', 'clock.tick(win.performance?.now() ?? now)'),
        'missing_commit_floor': ('clock.tick(Math.max(now, frameFloor))', 'clock.tick(now)'),
        'missing_commit_reset': ('        clock.reset();\n        frameFloor =', '        frameFloor ='),
    }
    report = {'synthetic': True, 'realPhone': False, 'controller_sha256': hashlib.sha256(original.encode()).hexdigest(),
              'model_sha256':hashlib.sha256(model_original.encode()).hexdigest(), 'metrics': [], 'quantized_metrics': [], 'mutations': []}
    with tempfile.TemporaryDirectory(dir=parent) as directory:
        root = Path(directory).resolve()
        if not root.is_relative_to(parent.resolve()): raise RuntimeError('temporary path outside test workspace')
        shutil.copytree(APP/'public_frontend/modules/character-stage', root/'spine-stage')
        (root/'tests').mkdir()
        shutil.copy2(APP/'public_frontend_src/tests/spine-stage.test.mjs', root/'tests/spine-stage.test.mjs')
        controller = root/'spine-stage/character-stage.mjs'
        model = root/'spine-stage/model.mjs'
        def run():
            return subprocess.run(['node', '--test', '--test-reporter=tap', '--test-name-pattern=roster commit|controller keeps vsync|quantized',
                                   'tests/spine-stage.test.mjs'], cwd=root, capture_output=True, text=True, encoding='utf8')
        baseline = run()
        if baseline.returncode: raise RuntimeError(baseline.stdout+baseline.stderr)
        report['metrics'] = [json.loads(line[2:]) for line in baseline.stdout.splitlines() if line.startswith('# {"refreshHz"')]
        if len(report['metrics']) != 8: raise RuntimeError('missing pacing metrics')
        report['quantized_metrics'] = [json.loads(line[2:]) for line in baseline.stdout.splitlines() if line.startswith('# {"quantized"')]
        if len(report['quantized_metrics']) != 64: raise RuntimeError('missing quantized metrics')
        for name, (before, after) in mutations.items():
            if original.count(before) != 1: raise RuntimeError('ambiguous mutation '+name)
            controller.write_text(original.replace(before, after), encoding='utf8', newline='\n')
            result = run()
            report['mutations'].append({'name':name, 'killed':result.returncode != 0,
                'failed_tests':[line for line in result.stdout.splitlines() if line.startswith('not ok ')]})
        controller.write_text(original,encoding='utf8',newline='\n')
        for name,before,after in [
            ('microsecond_tolerance','this.earlyTolerance = Math.min(2, this.interval / 4);','this.earlyTolerance = 0.001;'),
            ('uncapped_tolerance','this.earlyTolerance = Math.min(2, this.interval / 4);','this.earlyTolerance = this.interval;'),
            ('late_frame_double_draw','now + this.earlyTolerance - this.deadline','now - this.deadline'),
        ]:
            if model_original.count(before)!=1:raise RuntimeError('ambiguous mutation '+name)
            model.write_text(model_original.replace(before,after),encoding='utf8',newline='\n')
            result=run();report['mutations'].append({'name':name,'killed':result.returncode!=0,
                'failed_tests':[line for line in result.stdout.splitlines() if line.startswith('not ok ')]})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2)+'\n', encoding='utf8', newline='\n')
    print(json.dumps(report))
    if not all(item['killed'] for item in report['mutations']): raise SystemExit(1)


if __name__ == '__main__': main()
