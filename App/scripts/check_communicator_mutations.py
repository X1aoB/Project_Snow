"""Run synthetic communicator regressions against one mutation per isolated source copy."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

APP = Path(__file__).resolve().parents[1]
TESTS = ['public_frontend_src/tests/' + name for name in (
    'group-communicator.test.mjs','group-speaker-delivery.test.mjs','communicator_controls.test.mjs','group-day-continuity.test.mjs')]
FILES = ['group-store.mjs','group-history.mjs','group-protocol.mjs','group-backup.mjs','group-pages.mjs','group-client.mjs',
         'snow-pager.js','character-stage/model.mjs','communicator-tools.mjs']
MUTATIONS = [
    ('unread_cursor', 'group-history.mjs', 'message.seq>(group.lastReadSeq||0)', 'message.seq>=0', 'only character messages'),
    ('muted_unread', 'group-history.mjs', 'if(group.muted) return [];', 'if(false) return [];', 'only character messages'),
    ('mention_caret', 'group-history.mjs', 'text.slice(0,caret).match', 'text.match', 'mention popup'),
    ('ordered_mentions', 'group-protocol.mjs', 'if(expected.some((id,index)', 'if(false && expected.some((id,index)', 'v2 prioritizes'),
    ('search_needle', 'group-history.mjs', '.filter(hit => !needle ||', '.filter(hit => true ||', 'full local search'),
    ('favorite_anchor', 'group-store.mjs', 'message.groupId !== groupId', 'false', 'favorites bind'),
    ('export_favorite', 'group-backup.mjs', "messageExtras=['favorite','trigger','quote']", "messageExtras=['trigger','quote']", 'favorites bind'),
    ('import_id_remap', 'group-backup.mjs', "return {...message,id,requestId,groupId:groupIds.get(message.groupId)",
     "return {...message,id:message.id,requestId,groupId:groupIds.get(message.groupId)", 'favorites bind'),
    ('clear_draft', 'group-store.mjs', "lastReadSeq:0,drafts:{},nextSeq:1", "lastReadSeq:0,nextSeq:1", 'favorites bind'),
    ('continue_history', 'group-protocol.mjs', "{trigger:user.trigger}", "{}", 'continue round'),
    ('duplicate_sticker', 'group-protocol.mjs', "filter(b=>b.type==='sticker').length>1",
     "filter(b=>b.type==='sticker').length>3", 'catalog stickers'),
    ('confirmed_receipt', 'group-store.mjs', "if(r.phase==='committed')return {applied:false,record:r,group:g};",
     "if(false)return {applied:false,record:r,group:g};", 'a failing UI listener'),
    ('rollback_context', 'group-protocol.mjs', 'if(v2)return rounds;', 'return rounds;', 'a historical sticker'),
    ('full_text_group', 'group-protocol.mjs', 'Math.min(22,chat.members.length)', 'Math.min(3,chat.members.length)', '22 explicit text speakers'),
    ('publish_each_speaker', 'group-protocol.mjs', 'perSpeaker?u.content_blocks.length===value.block_count:', 'perSpeaker?false:', '22 explicit text speakers'),
    ('deduplicate_replay', 'group-store.mjs', 'if(prior){', 'if(false&&prior){', '22 explicit text speakers'),
    ('large_owner_receipts', 'group-protocol.mjs', 'Math.min(22,(d.participants||d.members).length)+2', '3', 'partial delivery skips'),
    ('smaller_live_budget', 'group-protocol.mjs', '? 3 : Math.min(22,chat.members.length)', '? 22 : Math.min(22,chat.members.length)', 'gathering and proactive'),
    ('retain_processing', 'group-store.mjs', "r.phase=terminal.in_progress?'recovering':'committed'", "r.phase='committed'", 'an in-progress prefix'),
    ('proactive_site_cap', 'communicator-tools.mjs', 'if (today.length >= 2)', 'if (today.length >= 3)', 'default on reserves'),
    ('carry_old_day', 'group-protocol.mjs', 'siteDay(r.user.created_at) >= floor', 'true', 'midnight projects'),
    ('lose_day_binding', 'group-protocol.mjs', 'fields.continuity_decision, fields.previous_segment_id',
     '"", fields.previous_segment_id', 'frozen snapshot has rc.05'),
    ('stop_endpoint', 'group-client.mjs', "'/public/v2/group/chat/stop'", "'/public/v2/group/chat/stream'", 'stop addresses the original'),
    ('durable_stop', 'group-store.mjs', "if(terminal.disposition==='stopped')r.stopped=true;", "if(false)r.stopped=true;", 'stop addresses the original'),
    ('large_memory_order', 'group-protocol.mjs', 'removed=list.pop()', 'removed=list.shift()', 'oversize owner memory payload'),
]


def run(output):
    output.mkdir(parents=True,exist_ok=False)
    base = output / 'baseline'
    for path in ['public_frontend/modules/' + name for name in FILES] + TESTS:
        target = base / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(APP / path, target)
    def check(root, pattern=None):
        args=['node','--test','--test-reporter=tap']
        if pattern: args += ['--test-name-pattern',pattern]
        return subprocess.run([*args,*TESTS],cwd=root,capture_output=True,encoding='utf-8',timeout=60)
    original=check(base)
    (output/'baseline.tap').write_text(original.stdout,encoding='utf-8')
    if original.returncode:
        raise RuntimeError('Unmutated baseline failed; inspect baseline.tap')
    rows=[]
    for label,module,needle,replacement,pattern in MUTATIONS:
        copy=output/label
        shutil.copytree(base,copy)
        target=copy/'public_frontend/modules'/module
        source=target.read_text(encoding='utf-8')
        if source.count(needle)!=1: raise ValueError('Mutation anchor changed: '+label)
        target.write_text(source.replace(needle,replacement),encoding='utf-8',newline='\n')
        result=check(copy,pattern)
        log=output/(label+'.tap')
        log.write_text(result.stdout+result.stderr,encoding='utf-8')
        killed=result.returncode!=0 and any(line.startswith('not ok ') and pattern in line for line in result.stdout.splitlines())
        rows.append({'mutation':label,'target':module,'expected_test':pattern,'killed':killed,
                     'transcript_sha256':hashlib.sha256(log.read_bytes()).hexdigest()})
    report={'baseline':True,'mutations':rows,'killed':sum(r['killed'] for r in rows),'total':len(rows),'human_approval':False,'paid_calls':0}
    (output/'report.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(output,report['killed'], '/',len(rows))
    return all(r['killed'] for r in rows)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    path=args.output or APP/'runtime/communicator-mutations'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    if not path.resolve().is_relative_to((APP/'runtime').resolve()):raise ValueError('Use a fresh runtime directory')
    raise SystemExit(0 if run(path) else 1)
