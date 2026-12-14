"""Run on the C + coordination composite, using the real public application."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from backend.snow_app.config import Settings
from backend.snow_app.public_main import create_app
from backend.snow_app.public_security import issue_byok_credential, subject_hash, new_anonymous_id
from backend.snow_app.public_store import PublicStore
from tests.test_public_api import _settings
from tests.group_fixtures import Sources, Provider, envelope, output, utterance, EXAMPLES


def application(tmp_path, text=False, gathering=False, responses=None, store=None):
    settings=replace(_settings(),group_chat_v1=text,gathering_v1=gathering)
    internal=Settings(data_root=tmp_path/'data',runtime_root=tmp_path/'runtime',chat_enabled=False,
        embedding_model='synthetic',allowed_origins=['http://testserver'])
    store=store or PublicStore(settings.database_url)
    store.create_schema()
    app=create_app(settings,internal,store)
    provider=Provider(responses)
    app.state.chat_service.provider_client=provider
    app.state.group_service.sources=Sources()
    return app,provider,settings


def request_for(client, settings, gathering=False):
    if not client.cookies.get('snow_anon_dev'):
        client.cookies.set('snow_anon_dev',new_anonymous_id())
    token,_=issue_byok_credential(settings,anonymous_id=client.cookies.get('snow_anon_dev'),
        provider='openai',api_key='synthetic-only-never-on-network')
    request=envelope(gathering);request['chat']['request_id']=str(uuid4());request['chat']['credential']=token
    return request


def result(response):
    return [json.loads(p.split('data: ',1)[1]) for p in response.text.split('\n\n') if p.startswith('event: state')][0]


@pytest.mark.parametrize('text,gathering',[(False,False),(True,False),(False,True),(True,True)])
def test_actual_config_and_both_registered_channels(tmp_path,text,gathering):
    app,provider,settings=application(tmp_path,text,gathering)
    with TestClient(app) as client:
        config=client.get('/public/v1/config').json()
        assert config['group_chat']['enabled'] is text
        assert config['group_chat']['gathering_enabled'] is gathering
        assert client.get('/public/v1/build-info').json()['api_schema']=='public-v1'
        assert client.get('/public/v1/build-info').json()['state_schema']=='public-state-2'
        for in_person,enabled in [(False,text),(True,gathering)]:
            request=request_for(client,settings,in_person)
            provider.responses=[output(utterance(gathering=in_person))]
            before=len(provider.calls)
            response=client.post('/public/v2/group/chat/stream',json=request,headers={'Origin':'http://testserver'})
            if enabled:
                assert response.status_code==200,response.text
                assert result(response)['communication_channel']==('in_person' if in_person else 'text')
                assert len(provider.calls)==before+1
            else:
                assert response.status_code==503,response.text
                assert response.json()['detail']['code']==('group_gathering_disabled' if in_person else 'group_chat_disabled')
                assert len(provider.calls)==before


def test_actual_namespace_ownership_recovery_disabled_and_expired(tmp_path):
    app,provider,settings=application(tmp_path,True,True)
    store=app.state.public_store
    with TestClient(app) as client:
        request=request_for(client,settings)
        response=client.post('/public/v2/group/chat/stream',json=request,headers={'Origin':'http://testserver'})
        first=result(response);cookies=dict(client.cookies)
        assert len(provider.calls)==1
        assert not app.state.active_subject_requests and not app.state.active_request_leases
    # New worker with both flags off, same store and subject: no credential open.
    second,second_provider,_=application(tmp_path,False,False,store=store)
    with TestClient(second) as client:
        client.cookies.update(cookies)
        replay=deepcopy(request);replay['chat'].pop('credential')
        with patch('backend.snow_app.public_main.open_byok_credential',side_effect=AssertionError('recovery opened credential')):
            response=client.post('/public/v2/group/chat/stream',json=replay,headers={'Origin':'http://testserver','X-Snow-Recovery-Only':'1'})
        assert response.status_code==200,response.text
        receipt=result(response);assert receipt['utterances']==first['utterances'] and receipt['idempotent_replay']
        assert not second_provider.calls
        replay['chat']['request_id']=str(uuid4())
        response=client.post('/public/v2/group/chat/stream',json=replay,headers={'Origin':'http://testserver','X-Snow-Recovery-Only':'1'})
        assert response.status_code==410
        assert not second_provider.calls


def test_actual_summary_one_call_and_original_contract_unchanged(tmp_path):
    app,provider,settings=application(tmp_path,True,False,responses=['{"summary":"合成摘要"}'])
    with TestClient(app) as client:
        chat=request_for(client,settings)['chat']
        request=deepcopy(EXAMPLES['summary_request']);request['summary']['provider']='openai';request['summary']['credential']=chat['credential']
        response=client.post('/public/v2/group/chat/summarize',json=request,headers={'Origin':'http://testserver'})
        assert response.status_code==200,response.text
        assert response.json()['summary']=='合成摘要'
        assert len(provider.calls)==1
        assert not app.state.active_subject_requests
        # Old endpoint is still registered with its original request model.
        old=client.post('/public/v1/chat/stream',json={},headers={'Origin':'http://testserver'})
        assert old.status_code==422
