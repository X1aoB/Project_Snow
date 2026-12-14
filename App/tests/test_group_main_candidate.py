"""Local candidate trees bind exact synthetic inputs, never a delivery commit."""
import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from scripts import prepare_group_main_candidate as builder


STATIC_FILES = {'model.mjs', 'geometry.mjs', 'animation.mjs', 'playback.mjs', 'character-stage.mjs'}
SYNTHETIC_FINGERPRINT = '''import argparse, hashlib, json
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--app-root',type=Path);root=p.parse_args().app_root
source=root/'public_frontend/app.js';value=hashlib.sha256(source.read_bytes()).hexdigest()
(root/'public_frontend/frozen-build.txt').write_text(value,encoding='utf-8')
print(json.dumps({'tool':'frozen-synthetic-builder','app_sha256':value}))
'''


def git(root, *args, data=None):
    return subprocess.check_output(['git', *args], cwd=root, input=data).decode('utf-8').strip()


def write(root, name, value):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value if isinstance(value, bytes) else value.encode('utf-8'))


def synthetic_commit(root, tree, parent=None):
    # Isolated test-object graph only; no signing, hooks, delivery branch or network.
    args = ['-c', 'user.name=Synthetic Candidate Test', '-c', 'user.email=synthetic@example.test',
            '-c', 'commit.gpgsign=false', 'commit-tree', tree]
    if parent:
        args += ['-p', parent]
    return git(root, *args, data=b'synthetic fixture\n')


@pytest.fixture
def source(tmp_path, monkeypatch):
    root = tmp_path / 'isolated'
    root.mkdir()
    git(root, 'init', '--quiet')
    git(root, 'symbolic-ref', 'HEAD', 'refs/heads/codex/group-chat-main')
    git(root, 'config', 'core.autocrlf', 'true')
    write(root, '.gitignore', '/App/runtime/\n')
    write(root, 'baseline.txt', 'preserve this exact baseline\n')
    git(root, 'add', '-A')
    preserved = synthetic_commit(root, git(root, 'write-tree'))
    git(root, 'update-ref', 'HEAD', preserved)
    initial = {
        'App/public_frontend/app.js': 'baseline app\n',
        'App/public_frontend/index.html': '<script src="/app.js"></script>\n',
        'App/public_frontend/robots.txt': 'synthetic unchanged indexing\n',
        'App/public_frontend/announcements.json': '{"synthetic":"baseline announcement"}\n',
        'App/frontend/shared/base.css': 'synthetic{}\n',
        'App/scripts/fingerprint_public_frontend.py': SYNTHETIC_FINGERPRINT,
        'App/migrations/versions/20261108_0011_voice_survey.py': '# synthetic frozen migration\n',
        'App/backend/snow_app/config.py': '# synthetic main config\n',
        'obsolete.txt': 'synthetic removable item\n',
    }
    initial['App/public_frontend/assets-manifest.json'] = json.dumps({'assets': [
        {'source': 'public_frontend/app.js', 'public_url': '/app.js'}]}) + '\n'
    for name, value in initial.items():
        write(root, name, value)
    git(root, 'add', '-A')
    base = synthetic_commit(root, git(root, 'write-tree'), preserved)
    git(root, 'update-ref', 'HEAD', base)
    monkeypatch.setattr(builder, 'BASE', base)
    monkeypatch.setattr(builder, 'PRESERVED', preserved)
    for name in STATIC_FILES:
        write(root, 'App/public_frontend/modules/character-stage/' + name, '// synthetic static\n')
    write(root, 'App/public_frontend/app.js', 'integrated synthetic group entry\n')
    return root, base, preserved


def target(root, name):
    return root / 'App/runtime/candidates' / name


def fake_signature(monkeypatch):
    original = builder.git
    verified = []

    def wrapper(root, *args, **kwargs):
        if args[0] == 'verify-commit':
            verified.append(args[1])
            return ''
        return original(root, *args, **kwargs)
    monkeypatch.setattr(builder, 'git', wrapper)
    return verified


def test_unsigned_lf_freeze_preserves_primary_index_and_mainline_files(source):
    root, base, preserved = source
    protected = 'App/public_frontend/robots.txt'
    write(root, protected, 'synthetic unchanged indexing\r\n')
    before = (root / '.git/index').read_bytes()
    first = builder.build(root, target(root, 'one'))
    second = builder.build(root, target(root, 'two'))
    assert first == second
    assert (root / '.git/index').read_bytes() == before
    assert git(root, 'rev-parse', 'HEAD') == base
    assert first['base'] == first['legacy_base'] == base
    assert first['preserved_baseline'] == preserved
    assert not first['human_approval'] and not first['publishable']
    assert first['source_commit'] is None and not first['input_signatures_verified']
    assert (target(root, 'one') / 'source' / protected).read_bytes() == b'synthetic unchanged indexing\n'
    assert (target(root, 'one') / 'legacy/public_frontend/app.js').read_bytes() == b'baseline app\n'
    assert not (target(root, 'one') / 'legacy/public_frontend/modules/character-stage').exists()
    assert b'\r' not in (target(root, 'one') / 'SHA256SUMS').read_bytes()
    assert [r['path'] for r in first['files']] == sorted(r['path'] for r in first['files'])


def test_existing_candidate_directory_is_never_overwritten(source):
    root, _, _ = source
    output = target(root, 'reserved')
    output.mkdir(parents=True)
    write(output, 'decision.json', '{"human_decision":"preserved"}')
    with pytest.raises(FileExistsError):
        builder.build(root, output)
    assert list(output.iterdir()) == [output / 'decision.json']
    assert json.loads((output / 'decision.json').read_text(encoding="utf-8"))['human_decision'] == 'preserved'


def test_signed_inputs_ignore_dirty_source_and_dirty_fingerprint_helper(source, monkeypatch):
    root, base, _ = source
    tree = builder.freeze_tree(root)
    commit = synthetic_commit(root, tree, base)
    verified = fake_signature(monkeypatch)
    write(root, 'App/public_frontend/app.js', 'unreviewed dirty app\n')
    write(root, 'App/scripts/fingerprint_public_frontend.py', "raise RuntimeError('dirty tool must not run')\n")
    write(root, 'App/public_frontend/vendor/spine-webgl.js', 'dirty forbidden artifact\n')
    monkeypatch.setattr(builder, 'freeze_tree', lambda _: pytest.fail('signed mode read working tree'))
    first = builder.build(root, target(root, 'signed-one'), signed_ref=commit)
    second = builder.build(root, target(root, 'signed-two'), signed_ref=commit)
    assert first == second and verified == [commit, commit]
    assert first['source_commit'] == commit and first['source_tree'] == tree
    assert first['input_signatures_verified'] and not first['publishable']
    assert (target(root, 'signed-one') / 'source/App/public_frontend/app.js').read_bytes() == b'integrated synthetic group entry\n'
    report = json.loads((target(root, 'signed-one') / 'frontend-fingerprint.json').read_text(encoding="utf-8"))
    assert report['tool'] == 'frozen-synthetic-builder'
    assert not (target(root, 'signed-one') / 'source/App/public_frontend/vendor/spine-webgl.js').exists()


@pytest.mark.parametrize('ref', ['HEAD', 'codex/group-chat-main', 'abcd1234'])
def test_signed_mode_requires_exact_commit_id(source, ref):
    root, _, _ = source
    with pytest.raises(ValueError, match='exact 40-character'):
        builder.build(root, target(root, 'invalid-ref'), signed_ref=ref)
    assert not target(root, 'invalid-ref').exists()


def test_bad_signature_is_rejected_before_output(source, monkeypatch):
    root, base, _ = source
    original = builder.git

    def reject(root, *args, **kwargs):
        if args[0] == 'verify-commit':
            raise subprocess.CalledProcessError(1, ['git', *args])
        return original(root, *args, **kwargs)
    monkeypatch.setattr(builder, 'git', reject)
    with pytest.raises(subprocess.CalledProcessError):
        builder.build(root, target(root, 'bad-signature'), signed_ref=base)
    assert not target(root, 'bad-signature').exists()


def test_unrelated_signed_commit_cannot_replace_mainline(source, monkeypatch):
    root, _, _ = source
    orphan = synthetic_commit(root, builder.freeze_tree(root))
    fake_signature(monkeypatch)
    with pytest.raises(subprocess.CalledProcessError):
        builder.build(root, target(root, 'wrong-base'), signed_ref=orphan)
    assert not target(root, 'wrong-base').exists()


def test_missing_preserved_baseline_is_rejected(source, monkeypatch):
    root, _, _ = source
    monkeypatch.setattr(builder, 'PRESERVED', 'f' * 40)
    with pytest.raises(subprocess.CalledProcessError):
        builder.build(root, target(root, 'missing-baseline'))
    assert not target(root, 'missing-baseline').exists()


def test_unsigned_plan_rejects_another_tasks_branch(source):
    root, base, _ = source
    git(root, 'update-ref', 'refs/heads/synthetic-other-owner', base)
    git(root, 'symbolic-ref', 'HEAD', 'refs/heads/synthetic-other-owner')
    with pytest.raises(ValueError, match='working candidate must come from'):
        builder.build(root, target(root, 'wrong-branch'))
    assert not target(root, 'wrong-branch').exists()


def test_export_ignore_cannot_silently_omit_a_planned_tree_file(source):
    root, _, _ = source
    write(root, '.gitattributes', 'baseline.txt export-ignore\n')
    with pytest.raises(ValueError, match='archive file inventory differs'):
        builder.build(root, target(root, 'missing-tree-file'))
    assert not (target(root, 'missing-tree-file') / 'candidate-receipt.json').exists()


@pytest.mark.parametrize('name', [
    'App/public_frontend/modules/character-stage/renderer.mjs',
    'App/public_frontend/vendor/spine-webgl.js',
    'App/frontend/assets/synthetic.atlas',
])
def test_static_candidate_rejects_dynamic_artifacts_even_when_unregistered(source, name):
    root, _, _ = source
    write(root, name, 'synthetic forbidden input\n')
    with pytest.raises(ValueError, match='dynamic stage'):
        builder.build(root, target(root, 'dynamic'))
    assert not (target(root, 'dynamic') / 'candidate-receipt.json').exists()


def test_signing_plan_matches_tree_files_deletions_and_receipt(source):
    root, base, _ = source
    write(root, 'App/docs/合成 群聊.txt', 'synthetic unicode path\n')
    (root / 'obsolete.txt').unlink()
    output = target(root, 'plan')
    candidate = builder.build(root, output)
    plan = json.loads((output / 'signing-plan.json').read_text(encoding='utf-8'))
    batch = plan['batches'][0]
    assert plan['expected_head'] == base and not plan['already_signed']
    assert batch['tree'] == candidate['source_tree']
    changed = set(git(root, 'diff', '--name-only', '-z', base, batch['tree']).split('\0')) - {''}
    assert {r['path'] for r in batch['files']} == changed
    assert any(r == {'path': 'obsolete.txt', 'sha256': None, 'status': 'deleted'} for r in batch['files'])
    for row in batch['files']:
        if row['status'] == 'present':
            assert row['sha256'] == hashlib.sha256((output / 'source' / row['path']).read_bytes()).hexdigest()
    assert any(r['path'] == 'App/docs/合成 群聊.txt' for r in batch['files'])
    receipt = json.loads((output / 'candidate-receipt.json').read_text(encoding="utf-8"))
    receipt_id = receipt.pop('receipt_id')
    assert receipt_id == builder.digest(receipt)
    assert candidate['source_sha256'] == builder.digest(builder.inventory(output / 'source'))
    assert candidate['frontend_sha256'] == builder.digest(builder.inventory(output / 'frontend'))


def test_followup_plan_uses_current_parent_and_only_new_changes(source):
    root, base, _ = source
    write(root, 'already-reviewed.txt', 'signed in preceding synthetic step\n')
    git(root, '-c', 'core.autocrlf=input', 'add', '-A')
    prior = synthetic_commit(root, git(root, 'write-tree'), base)
    git(root, 'update-ref', 'HEAD', prior)
    write(root, 'new-followup.txt', 'new synthetic followup\n')
    output = target(root, 'followup')
    builder.build(root, output, commit_message='feat(groups): synthetic followup')
    plan = json.loads((output / 'signing-plan.json').read_text(encoding="utf-8"))
    assert plan['expected_head'] == plan['files_base'] == prior
    assert plan['parents'] == [prior] and plan['merge_parent'] is None
    assert plan['batches'][0]['message'] == 'feat(groups): synthetic followup'
    assert [row['path'] for row in plan['batches'][0]['files']] == ['new-followup.txt']


def test_merge_plan_records_actual_pending_parent(source):
    root, base, preserved = source
    merge_file = Path(git(root, 'rev-parse', '--git-path', 'MERGE_HEAD'))
    if not merge_file.is_absolute():
        merge_file = root / merge_file
    merge_file.write_text(preserved + '\n', encoding='ascii')
    output = target(root, 'merge-plan')
    builder.build(root, output)
    plan = json.loads((output / 'signing-plan.json').read_text(encoding="utf-8"))
    assert plan['parents'] == [base, preserved] and plan['merge_parent'] == preserved
    assert plan['files_base'] == base


def test_signed_plan_cannot_relabel_its_commit(source):
    root, base, _ = source
    with pytest.raises(ValueError, match='actual commit message'):
        builder.build(root, target(root, 'relabelled'), signed_ref=base, commit_message='misleading subject')
