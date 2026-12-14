"""Candidate provenance must survive committing or dirtying either worktree."""
import io
import json
from pathlib import Path
import subprocess
from unittest.mock import patch
import zipfile

import pytest

from scripts.prepare_group_candidate import COORD_FILES, LEGACY_REF, build_source


def archive(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as result:
        for name, data in files.items():
            result.writestr(name, data)
    return stream.getvalue()


@pytest.fixture
def inputs(tmp_path):
    root, coord = tmp_path/'c', tmp_path/'coord'
    root.mkdir(); coord.mkdir()
    stage = 'App/public_frontend/modules/character-stage/model.mjs'
    coord_files = {name: ('signed ' + name + '\n').encode() for name in COORD_FILES + [stage]}
    source_files = {'App/public_frontend/app.js': b'old entry\n',
        'App/frontend/shared/base.css': b'old styles\n',
        'App/public_frontend/modules/group-client.mjs': b'new group code\n'}
    legacy_files = {'App/public_frontend/app.js': b'old entry\n',
        'App/frontend/shared/base.css': b'old styles\n'}
    for name, data in coord_files.items():
        p = coord/name; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)
    calls = []

    def git(directory, *args):
        calls.append((directory, args))
        if args[:2] == ('-c', 'core.autocrlf=false'): args = args[2:]
        if args[0] == 'rev-parse':
            ref = args[-1].removesuffix('^{commit}')
            return ((LEGACY_REF if ref == LEGACY_REF else 'c'*40 if directory == root else 'd'*40)+'\n').encode()
        if args[0] == 'verify-commit': return b''
        if args[0] == 'archive': return archive(legacy_files if args[2] == LEGACY_REF else source_files)
        if args[0] == 'ls-tree': return b'' if args[-1]=='App/tests/group_boot.test.mjs' else (stage+'\n').encode()
        if args[0] == 'show': return coord_files[args[1].split(':', 1)[1]]
        if args[0] in ('diff', 'ls-files'): return b''
        raise AssertionError(args)

    return root, coord, coord_files, git, calls


def test_signed_inputs_ignore_working_changes_include_coordination_tests_and_pin_rollback(tmp_path, inputs):
    root, coord, files, git, calls = inputs
    (coord/'App/tests/test_group_coordination.py').write_text('unreviewed dirty test')
    (root/'unreviewed.txt').write_text('not a committed input')
    with patch('scripts.prepare_group_candidate.git', side_effect=git):
        first = build_source(root, coord, tmp_path/'one', committed=True)
        second = build_source(root, coord, tmp_path/'two', committed=True)
    assert first == second
    assert first['input_signatures_verified'] and not first['publishable'] and not first['signed']
    assert first['legacy_base'] == LEGACY_REF
    assert (tmp_path/'one/source/App/tests/test_group_coordination.py').read_bytes() == files['App/tests/test_group_coordination.py']
    assert not (tmp_path/'one/source/unreviewed.txt').exists()
    assert not (tmp_path/'one/legacy/public_frontend/modules/group-client.mjs').exists()
    assert (tmp_path/'one/legacy/public_frontend/app.js').read_bytes() == b'old entry\n'
    assert len([args for _, args in calls if args[0] == 'verify-commit']) == 4
    assert len([args for _, args in calls if args[:3] == ('-c', 'core.autocrlf=false', 'archive')]) == 4
    assert b'\r' not in (tmp_path/'one/SHA256SUMS').read_bytes()


def test_working_mode_keeps_already_committed_coordination_test(tmp_path, inputs):
    root, coord, files, git, _ = inputs
    with patch('scripts.prepare_group_candidate.git', side_effect=git):
        result = build_source(root, coord, tmp_path/'working')
    assert not result['input_signatures_verified']
    assert (tmp_path/'working/source/App/tests/test_group_coordination.py').read_bytes() == files['App/tests/test_group_coordination.py']
    assert json.loads((tmp_path/'working/candidate.json').read_text(encoding="utf-8"))['input_mode'] == 'working-copy'


def test_new_optional_boot_regressions_are_overlaid_without_breaking_old_commits(tmp_path, inputs):
    root, coord, files, git, _ = inputs
    name='App/tests/group_boot.test.mjs';files[name]=b'new signed boot tests\n'
    def updated(directory,*args):
        if args[0]=='ls-tree' and args[-1]==name:return (name+'\n').encode()
        return git(directory,*args)
    with patch('scripts.prepare_group_candidate.git',side_effect=updated):
        build_source(root,coord,tmp_path/'newer',committed=True)
    assert (tmp_path/'newer/source'/name).read_bytes()==files[name]


def test_unverified_commit_is_rejected_before_creating_candidate(tmp_path, inputs):
    root, coord, _, git, _ = inputs
    def reject(directory, *args):
        if args[0] == 'verify-commit': raise subprocess.CalledProcessError(1, ['git', *args])
        return git(directory, *args)
    with patch('scripts.prepare_group_candidate.git', side_effect=reject), pytest.raises(subprocess.CalledProcessError):
        build_source(root, coord, tmp_path/'rejected', committed=True)
    assert not (tmp_path/'rejected').exists()


def test_explicit_revisions_cannot_be_mixed_with_dirty_working_files(tmp_path, inputs):
    root, coord, _, git, _ = inputs
    with patch('scripts.prepare_group_candidate.git', side_effect=git), pytest.raises(ValueError, match='--committed'):
        build_source(root, coord, tmp_path/'mixed', source_ref='reviewed')
    assert not (tmp_path/'mixed').exists()
