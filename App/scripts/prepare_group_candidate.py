"""Reconstruct a local composite from working files or verified signed inputs."""
import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
LEGACY_REF = '748940a94fdca42cdfc4c4afe9c507c245f8be8e'
COORD_FILES = ['AGENTS.md', 'App/docs/release-2.0.0-preparation.md',
    'App/backend/snow_app/config.py', 'App/backend/snow_app/public_main.py',
    'App/public_frontend/app.js', 'App/public_frontend/assets-manifest.json',
    'App/scripts/fingerprint_public_frontend.py', 'App/tests/test_group_coordination.py']

def git(root, *args):
    return subprocess.check_output(['git', *args], cwd=root)

def changes(root):
    return sorted(set(git(root,'diff','HEAD','--name-only','-z').decode().split('\0')
        +git(root,'ls-files','--others','--exclude-standard','-z').decode().split('\0'))-{''})

def extract_archive(root, ref, destination, *paths):
    # git archive applies core.autocrlf too; pin it so signed blobs have stable bytes.
    with zipfile.ZipFile(io.BytesIO(git(root,'-c','core.autocrlf=false','archive','--format=zip',ref,*paths))) as archive:
        for item in archive.infolist():
            path=destination/item.filename
            if not path.resolve().is_relative_to(destination.resolve()):raise ValueError('archive traversal')
            if item.is_dir():path.mkdir(parents=True,exist_ok=True)
            else:path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(archive.read(item))

def build_source(root, coord, target, *, committed=False, source_ref='HEAD', coordination_ref='HEAD', legacy_ref=LEGACY_REF):
    base=git(root,'rev-parse','--verify',source_ref+'^{commit}').decode().strip()
    coord_base=git(coord,'rev-parse','--verify',coordination_ref+'^{commit}').decode().strip()
    legacy=git(root,'rev-parse','--verify',legacy_ref+'^{commit}').decode().strip()
    if committed:
        # Verify the exact inputs, not a moving branch or a dirty working copy.
        git(root,'verify-commit',base);git(coord,'verify-commit',coord_base)
    elif source_ref!='HEAD' or coordination_ref!='HEAD':
        raise ValueError('explicit input revisions require --committed')
    target.mkdir(parents=True,exist_ok=False)
    source=target/'source';source.mkdir()
    extract_archive(root,base,source)
    # The rollback frontend stays pinned even after C commits its new modules.
    extract_archive(root,legacy,target/'legacy-archive','App/public_frontend','App/frontend')
    for directory in ('public_frontend','frontend'):
        shutil.copytree(target/'legacy-archive/App'/directory,target/'legacy'/directory)
    overlays=[]
    if committed:
        stage_paths=git(coord,'ls-tree','-r','--name-only',coord_base,'--','App/public_frontend/modules/character-stage').decode().splitlines()
    else:
        stage_paths=[p.relative_to(coord).as_posix() for p in (coord/'App/public_frontend/modules/character-stage').glob('*.mjs')]
    paths=COORD_FILES+sorted(p for p in stage_paths if p.endswith('.mjs'))
    boot_test='App/tests/group_boot.test.mjs'
    if (git(coord,'ls-tree','--name-only',coord_base,'--',boot_test).strip() if committed else (coord/boot_test).is_file()):
        paths.append(boot_test)
    if not stage_paths:raise ValueError('missing static stage modules')
    for owner,input_root,names in [('C',root,[] if committed else changes(root)),('coordination',coord,paths)]:
        for name in names:
            p=input_root/name
            if not committed and not p.is_file():raise ValueError('missing source: '+name)
            out=source/name;out.parent.mkdir(parents=True,exist_ok=True)
            raw=git(input_root,'show',coord_base+':'+name) if committed else p.read_bytes()
            content=raw if committed or b'\0' in raw else raw.replace(b'\r\n',b'\n')
            out.write_bytes(content)
            overlays.append({'owner':owner,'path':name,'sha256':hashlib.sha256(content).hexdigest()})
    inventory=[{'path':p.relative_to(source).as_posix(),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
        for p in sorted(source.rglob('*')) if p.is_file()]
    digest=hashlib.sha256(json.dumps(inventory,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    manifest={'schema':'unsigned-group-candidate-1','base':base,'coordination_base':coord_base,
        'legacy_base':legacy,'input_mode':'signed-commits' if committed else 'working-copy',
        'input_signatures_verified':committed,
        'source_sha256':digest,'files':inventory,'overlays':overlays,'git_commit':None,'signed':False,
        'publishable':False,'flags':{'PUBLIC_GROUP_CHAT_V1':False,'PUBLIC_GATHERING_V1':False}}
    (target/'candidate.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    (target/'SHA256SUMS').write_text(''.join(f"{r['sha256']}  source/{r['path']}\n" for r in inventory),encoding='utf-8',newline='\n')
    return manifest

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--coordination',type=Path,required=True)
    parser.add_argument('--committed',action='store_true',help='Read only verified signed Git commits; ignore working copies')
    parser.add_argument('--source-ref',default='HEAD');parser.add_argument('--coordination-ref',default='HEAD')
    parser.add_argument('--legacy-ref',default=LEGACY_REF)
    args=parser.parse_args();coord=args.coordination.resolve()
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    target=ROOT/'App/runtime/group-chat-candidates'/stamp
    manifest=build_source(ROOT,coord,target,committed=args.committed,source_ref=args.source_ref,
        coordination_ref=args.coordination_ref,legacy_ref=args.legacy_ref)
    source=target/'source'
    frontend=target/'frontend'
    for directory in ('public_frontend','frontend'):
        shutil.copytree(source/'App'/directory,frontend/directory)
    report=subprocess.check_output([sys.executable,str(source/'App/scripts/fingerprint_public_frontend.py'),
        '--app-root',str(frontend)])
    (target/'frontend-fingerprint.json').write_bytes(report.replace(b'\r\n',b'\n'))
    print(json.dumps({'directory':str(target),'source_sha256':manifest['source_sha256'],
        'files':len(manifest['files']),'signed':False,'input_signatures_verified':args.committed}))

if __name__=='__main__':main()
