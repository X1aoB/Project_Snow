"""Additive v1 routes installed only by the host; voice defaults off."""
import hashlib,hmac,json,time
from datetime import timedelta
from typing import Literal
from fastapi import Request,HTTPException
from fastapi.responses import StreamingResponse,Response
from pydantic import BaseModel,ConfigDict,Field,SecretStr
from ..public_security import issue_byok_credential,open_byok_credential,PublicSecurityError
from .security import VoiceError

class SynthesisRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    request_id:str=Field(min_length=1,max_length=64,pattern=r'^[A-Za-z0-9_-]+$')
    voice_key:str=Field(min_length=1,max_length=64)
    character_id:str=Field(min_length=1,max_length=64)
    text:str=Field(min_length=1,max_length=4000)
    attestation:str=Field(min_length=1,max_length=4096)
    credential:SecretStr|None=None
class CredentialRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    provider:Literal['qwen','mimo']
    api_key:SecretStr=Field(min_length=1,max_length=4096)

def install_voice_routes(app,settings,service,async_store):
    def enabled():
        # These imported T-1 development routes have no prepaid wallet. Even an
        # operator flag or allow_real=True may not dispatch a real provider here.
        if (not getattr(settings,'voice_v1',False) or not service.enabled
                or any(not provider.synthetic for provider in service.providers.values())):
            raise HTTPException(404,detail={'code':'voice_disabled'})
    async def limit(request):
        enabled()
        await async_store.call('consume_limits',request.state.subject_hash,[('voice_hour','hour',60),('voice_day','day',300)])
    @app.post('/public/v1/voice/credential')
    async def credential(request:Request,payload:CredentialRequest):
        await limit(request)
        try:
            token,expires=issue_byok_credential(settings,anonymous_id=request.state.anonymous_id,
                provider=payload.provider,api_key=payload.api_key.get_secret_value(),lifetime=timedelta(hours=12),retention='tab')
            return {'credential':token,'expires_at':expires.isoformat(),'persistent_storage_allowed':False}
        except PublicSecurityError:raise HTTPException(403,detail={'code':'voice_credential_invalid'}) from None
    @app.post('/public/v1/voice/synthesize')
    async def synthesize(request:Request,payload:SynthesisRequest):
        await limit(request)
        try:
            key=None;scope='sandbox'
            if payload.credential:
                voice=service.voices.get(payload.voice_key)
                if voice is None:raise VoiceError('voice_unavailable',404)
                claims=open_byok_credential(settings,anonymous_id=request.state.anonymous_id,token=payload.credential.get_secret_value(),expected_provider=voice.provider)
                if claims['exp']>time.time()+43200:raise VoiceError('voice_credential_invalid',403)
                key=claims['api_key'];scope=hmac.new(service.signer.key,key.encode(),hashlib.sha256).hexdigest()
            events=service.begin(subject=request.state.subject_hash,request_id=payload.request_id,voice_key=payload.voice_key,
                character_id=payload.character_id,text=payload.text,attestation=payload.attestation,credential=key,account_scope=scope)
        except (VoiceError,PublicSecurityError) as error:
            raise HTTPException(getattr(error,'status',403),detail={'code':getattr(error,'code','voice_credential_invalid'),'retryable':False}) from None
        def stream():
            try:
                for event in events:yield 'data: '+json.dumps(event,separators=(',',':'))+'\n\n'
            finally:events.close()
        return StreamingResponse(stream(),media_type='text/event-stream',headers={'Cache-Control':'no-store','X-AI-Generated':'true'})
    @app.get('/public/v1/voice/requests/{request_id}')
    async def status(request:Request,request_id:str):
        await limit(request)
        try:return service.status(request.state.subject_hash,request_id)
        except VoiceError as error:raise HTTPException(error.status,detail={'code':error.code}) from None
    @app.get('/public/v1/voice/requests/{request_id}/audio')
    async def audio(request:Request,request_id:str):
        await limit(request);row=service.store.get(request.state.subject_hash,request_id)
        if not row or not service.may_play(row) or row['status']!='complete' or row['audio'] is None or row['expires']<=service.store.now():raise HTTPException(404,detail={'code':'voice_audio_unavailable'})
        return Response(row['audio'],media_type='audio/wav',headers={'Cache-Control':'no-store','X-AI-Generated':'true','Content-Disposition':'attachment; filename="ai-voice.wav"'})
