import base64,json,logging
from dataclasses import replace
from types import SimpleNamespace
import pytest
from fastapi import FastAPI,Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine,select
from sqlalchemy.pool import StaticPool
from backend.snow_app.voice_v1.security import Voice,ReplySigner,VoiceError
from backend.snow_app.voice_v1.providers import FakeProvider,QwenProvider,MiMoProvider,cost_units,ai_wave
from backend.snow_app.voice_v1.store import VoiceStore,operations,budgets
from backend.snow_app.voice_v1.service import VoiceService
from backend.snow_app.voice_v1.routes import install_voice_routes
from backend.snow_app.public_security import subject_hash

SUB=subject_hash('synthetic-anonymous');TEXT='合成的角色回复'
def make_service(tmp_path,kind='fixture_authorized',fail=False):
    engine=create_engine('sqlite:///'+str(tmp_path/'voice.db'));store=VoiceStore(engine);store.initialize_sandbox('synthetic',1000000)
    signer=ReplySigner(b's'*32);voice=Voice('fixture','character','fake','synthetic',kind,'a'*64,'secret-voice')
    if kind=='fixture_authorized':voice=replace(voice,kind='authorized',authorization_sha256=('b'*64,'c'*64))
    provider=FakeProvider(fail=fail);service=VoiceService(store=store,signer=signer,voices=[voice],providers={'fake':provider},budget_scope='synthetic',enabled=True)
    return service,provider,voice

def payload(s,request='request-1',voice='fixture',text=TEXT):
    return dict(subject=SUB,request_id=request,voice_key=voice,character_id='character',text=text,
        attestation=s.signer.issue_server_reply(subject=SUB,character_id='character',request_id='chat-1',utterance_index=0,text=text))

def test_stream_cache_and_same_id_are_once_and_audio_is_labeled(tmp_path):
    s,p,v=make_service(tmp_path);events=list(s.begin(**payload(s)))
    assert [e['type'] for e in events]==['start']+['audio']*4+['complete'];assert p.calls==1
    assert list(s.begin(**payload(s)))[0]['status']=='complete';assert p.calls==1
    assert list(s.begin(**payload(s,'second')))[0]['status']=='complete';assert p.calls==1
    row=s.store.get(SUB,'request-1');assert row['audio'].startswith(b'RIFF');assert b'AI-generated' in row['audio']
    with s.store.engine.connect() as c:assert c.execute(select(budgets.c.held)).scalar()==0

@pytest.mark.parametrize('kind',['private_clone','designed','unknown','authorized'])
def test_public_rights_fail_closed(tmp_path,kind):
    s,p,v=make_service(tmp_path,kind)
    with pytest.raises(VoiceError,match='rights'):s.begin(**payload(s))
    assert p.calls==0

def test_authorized_requires_source_and_both_authorization_hashes(tmp_path):
    s,p,v=make_service(tmp_path,'authorized');s.voices[v.key]=replace(v,authorization_sha256=('b'*64,'c'*64))
    assert list(s.begin(**payload(s)))[-1]['type']=='complete'
    row=s.store.get(SUB,'request-1');s.voices[v.key]=replace(v,kind='private_clone');assert not s.may_play(row)

def test_arbitrary_text_tampering_wrong_subject_or_character_never_calls_provider(tmp_path):
    s,p,v=make_service(tmp_path);base=payload(s)
    for change in [{'text':'未签名任意文本'},{'subject':'b'*64},{'character_id':'other'},{'attestation':base['attestation'][:-1]+'x'}]:
        with pytest.raises(VoiceError):s.begin(**(base|change))
    assert p.calls==0
    with pytest.raises(VoiceError):s.signer.issue_server_reply(subject=SUB,character_id='character',request_id='chat',utterance_index=0,text=TEXT,role='user')

def test_expired_attestation_never_calls(tmp_path):
    s,p,v=make_service(tmp_path);at=[100];s.signer.now=lambda:at[0];request=payload(s);at[0]=1000
    with pytest.raises(VoiceError):s.begin(**request)
    assert p.calls==0

def test_unknown_is_durable_replay_is_not_retry_even_with_new_id(tmp_path,caplog):
    s,p,v=make_service(tmp_path,fail=True)
    with caplog.at_level(logging.DEBUG):assert list(s.begin(**payload(s)))[-1]['code']=='voice_result_unknown'
    assert list(s.begin(**payload(s)))[0]['status']=='unknown';assert p.calls==1
    with pytest.raises(VoiceError,match='reconciliation'):list(s.begin(**payload(s,'new-id')))
    reopened=VoiceStore(create_engine('sqlite:///'+str(tmp_path/'voice.db')));assert reopened.get(SUB,'request-1')['status']=='unknown'
    assert TEXT not in caplog.text and 'secret-voice' not in caplog.text
    s.reconcile(SUB,'request-1',verified_receipt='d'*64,charged_units=0)
    assert s.store.get(SUB,'request-1')['reconciliation_sha256']=='d'*64

def test_cancelled_stream_retains_reservation_for_reconciliation(tmp_path):
    s,p,v=make_service(tmp_path);events=s.begin(**payload(s));next(events);next(events);events.close()
    assert s.store.get(SUB,'request-1')['status']=='unknown'

def test_cache_never_crosses_voice_style_or_account(tmp_path):
    s,p,v=make_service(tmp_path);list(s.begin(**payload(s)))
    s.voices['other']=replace(v,key='other',provider_voice='other-private-voice')
    list(s.begin(**payload(s,'r2','other')));assert p.calls==2
    args=payload(s,'r3');args['attestation']=s.signer.issue_server_reply(subject=SUB,character_id='character',request_id='chat-1',utterance_index=0,text=TEXT,style='happy')
    list(s.begin(**args));assert p.calls==3
    list(s.begin(**payload(s,'r4'),account_scope='different'));assert p.calls==4

def test_conflicting_request_id_cannot_spend_twice(tmp_path):
    s,p,v=make_service(tmp_path);list(s.begin(**payload(s)))
    with pytest.raises(VoiceError,match='conflict'):list(s.begin(**payload(s,text='另一回复')))
    assert p.calls==1

def test_default_disabled_and_real_transport_remain_closed(tmp_path):
    s,p,v=make_service(tmp_path);s.enabled=False
    with pytest.raises(VoiceError,match='disabled'):s.begin(**payload(s))
    s.enabled=True;p.synthetic=False
    with pytest.raises(VoiceError,match='real_provider_disabled'):s.begin(**payload(s))
    assert p.calls==0

def test_decimal_reservation_settlement_and_budget_ceiling(tmp_path):
    assert cost_units(100,'1.4')==14000;assert cost_units(100,'0')==0
    s,p,v=make_service(tmp_path);p.rate='100000'
    with pytest.raises(VoiceError,match='budget'):s.begin(**payload(s))
    assert p.calls==0

def test_qwen_and_mimo_use_injected_sse_and_do_not_echo_private_data():
    calls=[]
    def qtransport(body,key):
        calls.append(body)
        yield {'output':{'audio':{'data':base64.b64encode(b'\x00\x00').decode()}}}
        yield {'output':{'finish_reason':'stop'},'usage':{'characters':2}}
    v=Voice('f','c','qwen','qwen-audio-3.1-tts-plus','designed','a'*64,'secret-id')
    out=list(QwenProvider(qtransport,'1.4').events(v,'字','neutral'))
    assert out[-1]['characters']==2 and calls[0]['input']['enable_ssml'] is False
    def mtransport(body,key):
        calls.append(body);yield {'choices':[{'delta':{'audio':{'data':'AAA='}},'finish_reason':None}]}
        yield {'choices':[{'delta':{},'finish_reason':'stop'}]}
    v=replace(v,provider='mimo',model='mimo-v2.5-tts-voicedesign',design_prompt='原创合成音色')
    assert list(MiMoProvider(mtransport).events(v,'字','neutral'))[-1]['characters']==0
    assert calls[-1]['messages'][-1]=={'role':'assistant','content':'字'}
    with pytest.raises(VoiceError):list(MiMoProvider(mtransport,'1').events(v,'字','neutral'))

def test_http_fake_flow_and_disabled_no_provider_call(tmp_path):
    s,p,v=make_service(tmp_path);app=FastAPI();settings=SimpleNamespace(voice_v1=False,credential_key=b'c'*32,byok_lifetime_hours=12)
    class Limits:
        async def call(self,*args):return None
    @app.middleware('http')
    async def identity(request:Request,call_next):request.state.subject_hash=SUB;request.state.anonymous_id='synthetic-anonymous';return await call_next(request)
    install_voice_routes(app,settings,s,Limits());client=TestClient(app);body=payload(s);body.pop('subject')
    assert client.post('/public/v1/voice/synthesize',json=body).status_code==404;assert p.calls==0
    settings.voice_v1=True
    p.synthetic=False;s.allow_real=True
    assert client.post('/public/v1/voice/synthesize',json=body).status_code==404
    assert p.calls==0
    p.synthetic=True
    response=client.post('/public/v1/voice/synthesize',json=body);assert response.status_code==200
    assert '"type":"complete"' in response.text and 'secret-voice' not in response.text
    assert client.get('/public/v1/voice/requests/request-1/audio').content.startswith(b'RIFF')
    credential=client.post('/public/v1/voice/credential',json={'provider':'qwen','api_key':'synthetic-secret'})
    assert credential.status_code==200 and 'synthetic-secret' not in credential.text


def test_restart_pending_is_unknown_and_expired_audio_is_purged(tmp_path):
    s,p,v=make_service(tmp_path);at=[1000];s.store.now=lambda:at[0]
    events=s.begin(**payload(s));at[0]+=301
    assert s.status(SUB,'request-1')['status']=='unknown';assert p.calls==0
    with pytest.raises(VoiceError,match='reconciliation'):s.begin(**payload(s,'new'))
    s.reconcile(SUB,'request-1',verified_receipt='a'*64,charged_units=0)
    list(s.begin(**payload(s,'after')));at[0]+=86401;s.store.purge_audio()
    assert s.store.get(SUB,'after')['audio'] is None

def test_registry_verifies_operator_authorization_files(tmp_path):
    from backend.snow_app.voice_v1.registry import load_registry
    from backend.snow_app.voice_v1.security import digest
    (tmp_path/'performer.txt').write_text('synthetic performer approval');(tmp_path/'game.txt').write_text('synthetic game approval')
    item={'key':'v','character_id':'c','provider':'fake','model':'fake','kind':'authorized','source_sha256':'a'*64,'provider_voice':'synthetic-private',
        'authorizations':{party:{'path':name,'sha256':digest((tmp_path/name).read_bytes())} for party,name in [('performer','performer.txt'),('game_owner','game.txt')]}}
    path=tmp_path/'registry.json';path.write_text(json.dumps({'schema':'project-snow-voice-registry-1','voices':[item]}))
    assert load_registry(path)[0].public_allowed()
    (tmp_path/'game.txt').write_text('modified')
    with pytest.raises(VoiceError,match='changed'):load_registry(path)


def test_paid_rights_gate_rejects_private_clone_even_if_t1_has_a_sandbox():
    from backend.snow_app.voice_pay.rights import authorize_voice

    private = Voice("synthetic", "character", "local", "synthetic", "private_clone", "a"*64, "")
    with pytest.raises(VoiceError, match="voice_rights_required"):
        authorize_voice(private)
    authorize_voice(private, private_loopback=True)


def test_expired_audio_is_not_replayed_or_kept_alive_by_a_second_id(tmp_path):
    service, provider, _ = make_service(tmp_path)
    clock = [500]
    service.store.now = lambda: clock[0]
    list(service.begin(**payload(service)))
    clock[0] += 86399
    assert list(service.begin(**payload(service, "alias")))[0]["status"] == "complete"
    clock[0] += 2
    for request_id in ("request-1", "alias"):
        result = list(service.begin(**payload(service, request_id)))
        assert [event["type"] for event in result] == ["status"]
    assert provider.calls == 1
    with service.store.engine.connect() as connection:
        assert list(connection.execute(select(operations.c.audio)).scalars()) == [None, None]
