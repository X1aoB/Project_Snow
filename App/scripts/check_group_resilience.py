"""Synthetic transport/ownership regressions and isolated mutations; no network."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

APP=Path(__file__).resolve().parents[1]
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True,type=Path);args=parser.parse_args()
    source=APP/'public_frontend/modules';tests=APP/'public_frontend_src/tests'
    mutations=[
        ('wait_for_EOF','group-client.mjs',"if(event==='state')return data;","if(event==='state')continue;"),
        ('HTTP_unknown_is_failed','group-protocol.mjs',"'network_error','request_failed','request_in_progress'","'network_error','request_in_progress'"),
        ('recover_with_credential','group-protocol.mjs','if(!recovery)inner.credential=credential;','inner.credential=credential;'),
        ('released_claim_advances_fence','group-store.mjs',"      if(!this.isWriter()||generation!==this.claimGeneration)throw Error('history_busy');\n",''),
        ('ignore_membership_change','group-store.mjs','const current=g.membershipRevision===token.membershipRevision;','const current=true;'),
        ('allow_duplicate_request','group-store.mjs',"      if(await t.get('group_records',d.request_id))throw Error('request_id_conflict');\n",''),
        ('ignore_visual_height','group-viewport.mjs','height:positive(height)','height:positive(layoutHeight)'),
    ]
    report={'package':'C-L1','synthetic':True,'paidCalls':0,'humanApproval':False,'mutations':[]}
    parent=APP/'runtime/group-resilience-tests';parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent) as directory:
        root=Path(directory);(root/'public_frontend/modules').mkdir(parents=True);(root/'public_frontend_src/tests').mkdir(parents=True)
        for file in source.glob('group-*.mjs'):shutil.copy2(file,root/'public_frontend/modules'/file.name)
        for name in ['group-chat.test.mjs','group-viewport.test.mjs']:shutil.copy2(tests/name,root/'public_frontend_src/tests'/name)
        def run():return subprocess.run(['node','--test','--test-reporter=tap','public_frontend_src/tests/group-chat.test.mjs','public_frontend_src/tests/group-viewport.test.mjs'],cwd=root,capture_output=True,text=True,encoding='utf8',timeout=30)
        baseline=run()
        if baseline.returncode:raise RuntimeError(baseline.stdout+baseline.stderr)
        for name,file,before,after in mutations:
            target=root/'public_frontend/modules'/file;original=target.read_text(encoding='utf8')
            if original.count(before)!=1:raise RuntimeError('ambiguous '+name)
            target.write_text(original.replace(before,after),encoding='utf8',newline='\n')
            try:r=run()
            finally:target.write_text(original,encoding='utf8',newline='\n')
            report['mutations'].append({'name':name,'killed':r.returncode!=0,'failedTests':[line for line in r.stdout.splitlines()if line.startswith('not ok')]})
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8',newline='\n');print(json.dumps(report))
    if not all(r['killed']for r in report['mutations']):raise SystemExit(1)
if __name__=='__main__':main()
