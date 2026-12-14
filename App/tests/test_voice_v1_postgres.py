"""Real isolated PostgreSQL old/new/old plus concurrent reservation checks."""
import os,subprocess
from pathlib import Path
import importlib
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect,select,insert
from tests.test_postgres_integration import database
from backend.snow_app.voice_v1.store import VoiceStore,budgets,operations
from backend.snow_app.voice_v1.security import VoiceError
pytestmark=pytest.mark.skipif(not os.getenv('TEST_POSTGRES_URL'),reason='real PostgreSQL required')
# Public 1.4.1 is the actual rollback reader available in clean clones.
BASE='a75b14340637808919795238b31ea90030521929'
def migrate(engine,revision):
    cfg=Config();cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    with engine.begin() as c:cfg.attributes['connection']=c;command.upgrade(cfg,revision)
def old_store(engine,tmp_path,monkeypatch):
    package='voice_old_'+uuid4().hex
    folder=tmp_path/package
    folder.mkdir()
    (folder/'__init__.py').write_bytes(b'')
    for name in ['public_store','proactive_store','voice_survey_store']:
        raw=subprocess.check_output(['git','show',BASE+':App/backend/snow_app/'+name+'.py'])
        (folder/(name+'.py')).write_bytes(raw)
    monkeypatch.syspath_prepend(str(tmp_path))
    return importlib.import_module(package+'.public_store').PublicStore('',engine=engine)
def columns(engine):
    i=inspect(engine);return {t:[(c['name'],str(c['type']),c['nullable']) for c in i.get_columns(t)] for t in i.get_table_names()}

def test_real_postgres_old_new_old_preserves_public_v1_and_survey(database,tmp_path,monkeypatch):
    migrate(database,'20261108_0011');before=columns(database);old=old_store(database,tmp_path,monkeypatch)
    assert old.claim_request('old-chat','synthetic','hash')[0]=='claimed';old.complete_request('old-chat',{'answer':'合成旧回复'})
    old.save_voice_survey('synthetic','voice-survey-1',{'use':'yes'},'')
    migrate(database,'20261109_0012');store=VoiceStore(database)
    with database.begin() as c:c.execute(insert(budgets).values(scope='synthetic',cap=100,held=0,spent=0))
    row,fresh=store.reserve('a'*64,'voice-1','f'*64,'c'*64,'synthetic',60,'b'*64);assert fresh
    store.finish('a'*64,'voice-1',status='complete',audio=b'RIFF-synthetic',characters=1,charged=30)
    after=columns(database);assert {k:after[k] for k in before}==before
    old=old_store(database,tmp_path,monkeypatch);assert old.request_result('old-chat','synthetic')['answer']=='合成旧回复';assert old.voice_survey_answered('synthetic')
    assert old.claim_request('old-after','synthetic','hash2')[0]=='claimed';old.complete_request('old-after',{'answer':'合成回退回复'})
    assert store.get('a'*64,'voice-1')['charged']==30

def test_postgres_concurrent_reservations_cannot_overspend_or_duplicate(database):
    store=VoiceStore(database);store.initialize_sandbox('synthetic',100)
    def reserve(i):
        try:return store.reserve('a'*64,'r'+str(i),'f'*64,hex(i)[2:].zfill(64),'synthetic',60,'b'*64)[1]
        except VoiceError as e:return e.code
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(reserve,[1,2]))
    assert results.count(True)==1 and results.count('voice_budget_exhausted')==1
    with database.connect() as c:assert c.execute(select(budgets.c.held)).scalar()==60

def test_postgres_same_request_id_has_one_reservation(database):
    store=VoiceStore(database);store.initialize_sandbox('synthetic',1000)
    def reserve(_):return store.reserve('a'*64,'same','f'*64,'c'*64,'synthetic',60,'b'*64)[1]
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(reserve,[1,2]))
    assert sorted(results)==[False,True]
    with database.connect() as c:assert c.execute(select(budgets.c.held)).scalar()==60
