"""Isolated synthetic voice regressions; no transport or production configuration."""
import argparse,json,os,shutil,subprocess,sys,tempfile
from pathlib import Path
APP=Path(__file__).resolve().parents[1]
def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    mutations=[('private_clone_allowed',"require(voice.public_allowed(),'voice_rights_required',403)","require(True,'voice_rights_required',403)"),
      ('arbitrary_text_allowed','claims=self.signer.verify(attestation,subject=subject,character_id=character_id,text=text)',"claims={'style':'neutral','request':'chat-1','utterance':0}"),
      ('unknown_retried','        if not fresh:',"        if row['status']=='unknown':fresh=True\n        if not fresh:"),
      ('cache_crosses_voice','voice.binding(),text_hash(text)','None,text_hash(text)'),
      ('private_logging',"        style=claims['style']","        import logging;logging.warning('%s %s',text,voice.provider_voice)\n        style=claims['style']")]
    parent=APP/'runtime/voice-mutations';parent.mkdir(parents=True,exist_ok=True);rows=[]
    with tempfile.TemporaryDirectory(dir=parent) as temp:
        root=Path(temp);shutil.copytree(APP/'backend',root/'backend',ignore=shutil.ignore_patterns('__pycache__'));(root/'tests').mkdir()
        shutil.copy2(APP/'tests/test_voice_v1.py',root/'tests/test_voice_v1.py')
        env=os.environ.copy();env.pop('TEST_POSTGRES_URL',None);env['PYTHONPATH']=str(root);env['PYTHONUTF8']='1'
        def run():return subprocess.run([sys.executable,'-m','pytest','tests/test_voice_v1.py','-q'],cwd=root,env=env,capture_output=True,text=True,encoding='utf-8',timeout=90)
        baseline=run()
        if baseline.returncode:raise RuntimeError(baseline.stdout)
        mutations.append(('paid_private_clone_allowed', 'if private_loopback and voice.kind == "private_clone":', 'if voice.kind == "private_clone":'))
        for name,before,after in mutations:
            relative='voice_pay/rights.py' if name=='paid_private_clone_allowed' else 'voice_v1/service.py'
            target=root/'backend/snow_app'/relative
            original=target.read_text(encoding='utf-8')
            if original.count(before)!=1:raise ValueError('ambiguous mutation '+name)
            target.write_text(original.replace(before,after),encoding='utf-8',newline='\n')
            try:result=run()
            finally:target.write_text(original,encoding='utf-8',newline='\n')
            rows.append({'name':name,'killed':result.returncode==1 and any(line.startswith('FAILED ') for line in result.stdout.splitlines()),'failures':[line for line in result.stdout.splitlines() if line.startswith('FAILED ')]})
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps({'synthetic':True,'paid_calls':0,'mutations':rows},indent=2)+'\n',encoding='utf-8',newline='\n')
    print(json.dumps(rows))
    if not all(row['killed'] for row in rows):raise SystemExit(1)
if __name__=='__main__':main()
