"""Freeze the integrated 1.2.1 group tree for LOCAL review, never promotion.

No coordination overlay, commit, signing, network or production state discovery.
An alternate Git index normalizes tracked text exactly as a future commit would.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.prepare_group_candidate import extract_archive

ROOT = Path(__file__).resolve().parents[2]
BASE = '2cbf9f1fc225614d0a953c37d49a6cd39151522b'
PRESERVED = '502ec99412bef843c37e4b31a53df8fa9faeb33c'
BRANCH = 'codex/group-chat-main'


def git(root, *args, env=None):
    return subprocess.check_output(['git', *args], cwd=root, env=env).decode().strip()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def inventory(root):
    return [{'path': p.relative_to(root).as_posix(),
             'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in sorted(root.rglob('*'), key=lambda p: p.relative_to(root).as_posix()) if p.is_file()]


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')


def verify_source_tree(root, tree, source):
    """Reject archive attributes or links that would change the named Git tree."""
    expected = {}
    for row in git(root, 'ls-tree', '-r', '-z', tree).split('\0'):
        if not row:
            continue
        metadata, name = row.split('\t', 1)
        mode, kind, oid = metadata.split()
        if kind != 'blob' or mode not in {'100644', '100755'}:
            raise ValueError('unsupported non-file input in candidate tree')
        expected[name] = oid
    actual = {row['path'] for row in inventory(source)}
    if actual != set(expected):
        raise ValueError('archive file inventory differs from candidate tree')
    for name, oid in expected.items():
        raw = (source / name).read_bytes()
        if hashlib.sha1(b'blob ' + str(len(raw)).encode('ascii') + b'\0' + raw).hexdigest() != oid:
            raise ValueError('archive bytes differ from candidate tree: ' + name)


def freeze_tree(root):
    parent = root / 'App/runtime/group-main-index'
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent) as directory:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(directory) / 'index'))
        git(root, 'read-tree', 'HEAD', env=env)
        # Windows checkouts can contain CRLF even when the committed blob is LF.
        # Normalize on add just as the reviewed signing step must, rather than
        # making all untouched baseline files appear changed in the frozen tree.
        git(root, '-c', 'core.autocrlf=input', 'add', '-A', '--', '.', env=env)
        return git(root, 'write-tree', env=env)


def build(root, target, *, signed_ref=None, commit_message=None):
    root = root.resolve()
    base = git(root, 'rev-parse', '--verify', BASE + '^{commit}')
    preserved = git(root, 'rev-parse', '--verify', PRESERVED + '^{commit}')
    git(root, 'merge-base', '--is-ancestor', preserved, base)
    commit = None
    expected_head = None
    if signed_ref:
        if commit_message is not None:
            raise ValueError('signed input preserves its actual commit message')
        if not re.fullmatch(r'[0-9a-fA-F]{40}', signed_ref):
            raise ValueError('signed input requires an exact 40-character commit ID')
        commit = git(root, 'rev-parse', '--verify', signed_ref + '^{commit}')
        git(root, 'verify-commit', commit)
        git(root, 'merge-base', '--is-ancestor', base, commit)
        tree = git(root, 'rev-parse', commit + '^{tree}')
        parents = git(root, 'show', '-s', '--format=%P', commit).split()
        message = git(root, 'show', '-s', '--format=%B', commit)
    else:
        if git(root, 'symbolic-ref', '--quiet', '--short', 'HEAD') != BRANCH:
            raise ValueError('working candidate must come from ' + BRANCH)
        expected_head = git(root, 'rev-parse', '--verify', 'HEAD^{commit}')
        git(root, 'merge-base', '--is-ancestor', base, 'HEAD')
        tree = freeze_tree(root)
        merge_file = Path(git(root, 'rev-parse', '--git-path', 'MERGE_HEAD'))
        if not merge_file.is_absolute():
            merge_file = root / merge_file
        merging = merge_file.read_text(encoding='ascii').split() if merge_file.exists() else []
        if len(merging) > 1 or any(not re.fullmatch(r'[0-9a-f]{40}', ref) for ref in merging):
            raise ValueError('unsupported merge parent list')
        parents = [expected_head, *[git(root, 'rev-parse', '--verify', ref + '^{commit}') for ref in merging]]
        message = commit_message or ('feat(groups): align static group chat with production 1.2.1' if merging
                                     else 'feat(groups): improve local group workflows')
        if not isinstance(message, str) or not message.strip() or '\n' in message or '\0' in message or len(message) > 200:
            raise ValueError('commit message must be a nonempty short subject')
    target.mkdir(parents=True, exist_ok=False)
    source = target / 'source'
    extract_archive(root, tree, source)
    verify_source_tree(root, tree, source)
    # Static controller only. A/B artwork and dynamic runtime are not inputs.
    stage = source / 'App/public_frontend/modules/character-stage'
    allowed = {'model.mjs', 'geometry.mjs', 'animation.mjs', 'playback.mjs', 'character-stage.mjs'}
    if {p.name for p in stage.glob('*')} != allowed:
        raise ValueError('unexpected dynamic stage input')
    manifest = json.loads((source / 'App/public_frontend/assets-manifest.json').read_text())
    if any('spine' in item['source'] or '/vendor/' in item['source'] for item in manifest['assets']):
        raise ValueError('dynamic stage registered in static candidate')
    for folder in ('public_frontend', 'frontend'):
        for path in (source / 'App' / folder).rglob('*'):
            if path.is_file() and ('spine' in path.relative_to(source).as_posix().lower()
                                   or path.suffix.lower() in {'.atlas', '.skel'}):
                raise ValueError('dynamic stage artifact included in static candidate')
    for folder in ('public_frontend', 'frontend'):
        shutil.copytree(source / 'App' / folder, target / 'frontend' / folder)
    extract_archive(root, base, target / 'legacy-archive', 'App/public_frontend', 'App/frontend')
    for folder in ('public_frontend', 'frontend'):
        shutil.copytree(target / 'legacy-archive/App' / folder, target / 'legacy' / folder)
    # Use the frozen builder too: a dirty working-copy helper must not influence
    # output from an otherwise verified signed commit.
    report = subprocess.check_output([sys.executable, '-B',
        str(source / 'App/scripts/fingerprint_public_frontend.py'),
        '--app-root', str(target / 'frontend')], cwd=source)
    dump(target / 'frontend-fingerprint.json', json.loads(report))
    files = inventory(source)
    flags = {'PUBLIC_GROUP_CHAT_V1': False, 'PUBLIC_GATHERING_V1': False}
    candidate = {'schema': 'group-main-local-candidate-1', 'base': base,
                 'preserved_baseline': preserved, 'legacy_base': base,
                 'source_tree': tree, 'source_commit': commit,
                 'input_mode': 'signed-commit' if commit else 'unsigned-working-tree',
                 'input_signatures_verified': bool(commit),
                 'source_sha256': digest(files), 'files': files,
                 'frontend_sha256': digest(inventory(target / 'frontend')),
                 'flags': flags, 'human_approval': False, 'publishable': False}
    dump(target / 'candidate.json', candidate)
    receipt = {key: candidate[key] for key in ('schema', 'base', 'source_tree', 'source_commit',
               'source_sha256', 'frontend_sha256', 'flags', 'human_approval', 'publishable')}
    receipt['scope'] = 'local-synthetic-review-only'
    receipt['receipt_id'] = digest(receipt)
    dump(target / 'candidate-receipt.json', receipt)
    (target / 'SHA256SUMS').write_text(''.join(f"{r['sha256']}  source/{r['path']}\n" for r in files),
                                      encoding='utf-8', newline='\n')
    files_base = parents[0]
    changed = [name for name in git(root, 'diff', '--name-only', '-z', files_base, tree).split('\0') if name]
    hashes = {r['path']: r['sha256'] for r in files}
    plan = {'schema': 'group-main-signing-plan-1', 'branch': BRANCH,
            'base': base, 'files_base': files_base, 'parents': parents,
            'merge_parent': parents[1] if len(parents) == 2 else None,
            'expected_head': expected_head, 'already_signed': bool(commit),
            'text_normalization': 'git -c core.autocrlf=input add',
            'human_approval': False, 'publishable': False,
            'requires_user_phrase': '我在电脑前',
            'batches': [{'label': 'C-main', 'tree': tree,
                'message': message,
                'files': [{'path': name, 'sha256': hashes.get(name),
                           'status': 'present' if name in hashes else 'deleted'} for name in changed]}]}
    dump(target / 'signing-plan.json', plan)
    return candidate


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path)
    p.add_argument('--signed-ref', help='Exact signed commit; ignore the working tree')
    p.add_argument('--commit-message', help='Subject for a new unsigned signing plan')
    a = p.parse_args()
    target = a.output or ROOT / 'App/runtime/group-main-candidates' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    c = build(ROOT, target.resolve(), signed_ref=a.signed_ref, commit_message=a.commit_message)
    print(json.dumps({'directory': str(target.resolve()), 'source_sha256': c['source_sha256'],
                      'source_tree': c['source_tree'], 'human_approval': False, 'publishable': False}))


if __name__ == '__main__':
    # Also support direct invocation from the repository root.
    main()
