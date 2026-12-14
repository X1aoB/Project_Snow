"""Reply attestations and immutable server-side voice rights metadata."""
import base64,hashlib,hmac,json,re,time
from dataclasses import dataclass,field

class VoiceError(ValueError):
    def __init__(self,code,status=409):self.code=code;self.status=status;super().__init__(code)
def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
def digest(value):return hashlib.sha256(value).hexdigest()
def require(value,code='invalid_voice_request',status=422):
    if not value:raise VoiceError(code,status)
def text_hash(text):
    require(isinstance(text,str) and 0<len(text)<=4000 and '\x00' not in text)
    return digest(text.encode())
@dataclass(frozen=True)
class Voice:
    key:str
    character_id:str
    provider:str
    model:str
    kind:str
    source_sha256:str
    provider_voice:str=field(repr=False)
    authorization_sha256:tuple[str,...]=()
    design_prompt:str=field(default='',repr=False)
    def public_allowed(self):
        valid=lambda value:isinstance(value,str) and bool(re.fullmatch('[a-f0-9]{64}',value))
        return (self.kind=='authorized' and valid(self.source_sha256)
                and len(set(self.authorization_sha256))==len(self.authorization_sha256)==2
                and all(map(valid,self.authorization_sha256)))
    def binding(self):
        return digest(canonical([self.key,self.character_id,self.provider,self.model,self.kind,self.source_sha256,
            self.provider_voice,self.authorization_sha256,self.design_prompt]))

class ReplySigner:
    def __init__(self,key,now=time.time):
        require(isinstance(key,bytes) and len(key)>=32,'voice_signing_unconfigured',503);self.key=key;self.now=now
    def issue_server_reply(self,*,subject,character_id,request_id,utterance_index,text,style='neutral',role='assistant'):
        # Internal completion hook ONLY: there is deliberately no public issuing route.
        require(role=='assistant' and type(utterance_index)is int and utterance_index>=0)
        require(style in {'neutral','happy','sad','angry','gentle','serious'})
        claims={'v':1,'sub':subject,'character':character_id,'request':request_id,'utterance':utterance_index,
            'text':text_hash(text),'style':style,'iat':int(self.now()),'exp':int(self.now())+900}
        body=base64.urlsafe_b64encode(canonical(claims)).decode().rstrip('=')
        sig=hmac.new(self.key,b'voice-reply-v1:'+body.encode(),hashlib.sha256).hexdigest()
        return body+'.'+sig
    def verify(self,token,*,subject,character_id,text):
        try:
            require(isinstance(token,str) and len(token)<=4096)
            body,sig=token.split('.')
            expected=hmac.new(self.key,b'voice-reply-v1:'+body.encode(),hashlib.sha256).hexdigest()
            require(hmac.compare_digest(expected,sig),'reply_attestation_invalid',403)
            value=json.loads(base64.urlsafe_b64decode(body+'='*(-len(body)%4)))
            require(value['v']==1 and value['sub']==subject and value['character']==character_id and value['text']==text_hash(text),'reply_attestation_invalid',403)
            require(value['iat']<=self.now()<value['exp'] and value['exp']-value['iat']==900,'reply_attestation_expired',403)
            require(value['style'] in {'neutral','happy','sad','angry','gentle','serious'})
            return value
        except (KeyError,TypeError,ValueError):raise VoiceError('reply_attestation_invalid',403) from None
