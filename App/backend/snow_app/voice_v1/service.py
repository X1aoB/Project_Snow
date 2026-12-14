"""Signed-reply synthesis, rights gates, durable no-retry semantics and scoped cache."""
import base64,hmac,hashlib,re,threading
from .security import VoiceError,require,canonical,text_hash
from .providers import ai_wave,cost_units,billing_characters,MAX_AUDIO

class VoiceService:
    def __init__(self,*,store,signer,voices,providers,budget_scope,enabled=False,allow_real=False):
        self.store=store;self.signer=signer;self.voices={v.key:v for v in voices};self.providers=providers
        self.budget_scope=budget_scope;self.enabled=enabled;self.allow_real=allow_real;self.inflight=threading.BoundedSemaphore(4)
    def begin(self,*,subject,request_id,voice_key,character_id,text,attestation,credential=None,account_scope='sandbox'):
        require(self.enabled,'voice_disabled',404)
        require(isinstance(subject,str) and re.fullmatch('[a-f0-9]{64}',subject),'voice_subject_invalid',403)
        require(isinstance(request_id,str) and re.fullmatch('[A-Za-z0-9_-]{1,64}',request_id))
        voice=self.voices.get(voice_key)
        require(voice is not None and voice.character_id==character_id,'voice_unavailable',404)
        require(voice.public_allowed(),'voice_rights_required',403)
        claims=self.signer.verify(attestation,subject=subject,character_id=character_id,text=text)
        provider=self.providers.get(voice.provider);require(provider is not None,'voice_unavailable',503)
        require(provider.synthetic or self.allow_real,'voice_real_provider_disabled',503)
        style=claims['style']
        cache_key=hmac.new(self.signer.key,canonical([subject,account_scope,voice.binding(),text_hash(text),style,provider.sample_rate]),hashlib.sha256).hexdigest()
        fingerprint=hmac.new(self.signer.key,canonical([cache_key,claims['request'],claims['utterance']]),hashlib.sha256).hexdigest()
        reserve=cost_units(billing_characters(text)*2,provider.rate)
        self.store.purge_audio()
        self.store.expire_pending()
        row,fresh=self.store.reserve(subject,request_id,fingerprint,cache_key,self.budget_scope,reserve,voice.binding())
        return self._events(row,fresh,provider,voice,text,style,credential)
    def _events(self,row,fresh,provider,voice,text,style,credential):
        subject,request_id=row['subject'],row['request_id'];terminal=False
        if not fresh:
            yield {'type':'status','status':row['status'],'retryable':False,'ai_generated':True}
            if row['status']=='complete' and row['audio'] is not None and row['expires']>self.store.now():yield {'type':'audio','format':'wav','data':base64.b64encode(row['audio']).decode(),'ai_generated':True}
            return
        if not self.inflight.acquire(blocking=False):
            self.store.finish(subject,request_id,status='failed');yield {'type':'error','code':'voice_busy','retryable':False};return
        pcm=bytearray();usage=None
        try:
            yield {'type':'start','format':'pcm16','sample_rate':provider.sample_rate,'channels':1,'ai_generated':True}
            for event in provider.events(voice,text,style,credential):
                if 'pcm' in event:
                    chunk=event['pcm'];require(isinstance(chunk,bytes) and len(chunk)%2==0 and len(pcm)+len(chunk)<=MAX_AUDIO,'voice_audio_invalid',502)
                    pcm.extend(chunk);yield {'type':'audio','format':'pcm16','data':base64.b64encode(chunk).decode(),'ai_generated':True}
                if event.get('done') is True:
                    require(usage is None and type(event.get('characters'))is int and event['characters']>=0,'voice_usage_invalid',502);usage=event['characters']
            require(usage is not None,'voice_result_unknown',502)
            audio=ai_wave(bytes(pcm),provider.sample_rate);charged=cost_units(usage,provider.rate)
            self.store.finish(subject,request_id,status='complete',audio=audio,characters=usage,charged=charged);terminal=True
            yield {'type':'complete','characters':usage,'charged_units':charged,'currency_scale':1000000,'ai_generated':True}
        except GeneratorExit:raise
        except Exception:
            # Never expose supplier exception messages, text, keys or voice IDs.
            yield {'type':'error','code':'voice_result_unknown','retryable':False}
        finally:
            try:
                if not terminal:self.store.finish(subject,request_id,status='unknown')
            finally:self.inflight.release()
    def may_play(self,row):
        return any(v.binding()==row['voice_binding'] and v.public_allowed() for v in self.voices.values())
    def status(self,subject,request_id):
        require(self.enabled,'voice_disabled',404);self.store.expire_pending();row=self.store.get(subject,request_id);require(row is not None,'voice_request_missing',404)
        return {'status':row['status'],'characters':row['characters'],'charged_units':row['charged'],'retryable':False}
    def reconcile(self,subject,request_id,*,verified_receipt,charged_units,audio=None,characters=0):
        # Operator-only injected reconciliation; no public endpoint accepts receipts.
        require(re.fullmatch('[a-f0-9]{64}',verified_receipt or ''),'voice_reconciliation_evidence_required')
        row=self.store.get(subject,request_id);require(row and row['status']=='unknown','voice_not_unknown')
        self.store.finish(subject,request_id,status='complete' if audio else 'failed',audio=audio,characters=characters,charged=charged_units,receipt=verified_receipt)
