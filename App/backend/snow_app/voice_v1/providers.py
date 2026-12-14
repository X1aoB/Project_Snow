"""Bounded provider event adapters; network transport is injected, never auto-created."""
import base64,io,struct,wave
from decimal import Decimal,ROUND_CEILING
from .security import VoiceError,require

MAX_AUDIO=8*1024*1024
STYLES={'neutral':'','happy':'开心','sad':'悲伤','angry':'生气','gentle':'温柔','serious':'严肃'}
def billing_characters(text):return sum(2 if '\u4e00'<=c<='\u9fff' else 1 for c in text)
def cost_units(characters,rate):
    value=Decimal(str(rate));require(value.is_finite() and value>=0)
    require(type(characters)is int and characters>=0)
    return int((Decimal(characters)*value*100).to_integral_value(rounding=ROUND_CEILING))
def ai_wave(pcm,sample_rate=24000):
    # Extracted PCM-to-WAV pattern from the read-only voice runtime; add an
    # application AIGC marker without supplier/account identifiers.
    require(pcm and len(pcm)%2==0 and len(pcm)<=MAX_AUDIO)
    out=io.BytesIO()
    with wave.open(out,'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(sample_rate);w.writeframes(pcm)
    raw=out.getvalue();marker=b'AI-generated audio; Project Snow voice-v1\x00'
    if len(marker)%2:marker+=b'\x00'
    payload=b'INFO'+b'ICMT'+struct.pack('<I',len(marker))+marker
    raw+=b'LIST'+struct.pack('<I',len(payload))+payload
    return raw[:4]+struct.pack('<I',len(raw)-8)+raw[8:]

class FakeProvider:
    synthetic=True;rate=Decimal('0');sample_rate=24000
    def __init__(self,fail=False):self.calls=0;self.fail=fail
    def events(self,voice,text,style,credential=None):
        self.calls+=1
        for _ in range(4):yield {'pcm':b'\x00\x00'*240}
        if self.fail:raise TimeoutError('synthetic failure')
        yield {'done':True,'characters':billing_characters(text)}

class SSEProvider:
    synthetic=False;sample_rate=24000
    def __init__(self,transport,rate='0'):
        self.transport=transport;self.rate=Decimal(rate)
    def decode(self,value):
        try:
            require(isinstance(value,str) and len(value)<=MAX_AUDIO*2)
            return base64.b64decode(value,validate=True)
        except Exception:raise VoiceError('voice_provider_invalid',502) from None

class QwenProvider(SSEProvider):
    def events(self,voice,text,style,credential=None):
        require(voice.model=='qwen-audio-3.1-tts-plus')
        body={'model':voice.model,'input':{'text':text,'voice':voice.provider_voice,'format':'pcm','sample_rate':24000,'instruction':STYLES[style],'enable_ssml':False}}
        finished=False;usage=None;size=0
        # Transport owns pinned workspace endpoint and secret headers. It must
        # yield decoded SSE dictionaries, have a deadline, and never retry.
        for event in self.transport(body,credential):
            output=event.get('output',{});data=output.get('audio',{}).get('data')
            if data:
                chunk=self.decode(data);size+=len(chunk);require(size<=MAX_AUDIO);yield {'pcm':chunk}
            if type(event.get('usage',{}).get('characters'))is int:usage=event['usage']['characters']
            if output.get('finish_reason')=='stop':finished=True
        require(finished and usage is not None and size>0,'voice_provider_incomplete',502)
        yield {'done':True,'characters':usage}

class MiMoProvider(SSEProvider):
    def events(self,voice,text,style,credential=None):
        require(voice.model in {'mimo-v2.5-tts','mimo-v2.5-tts-voicedesign'})
        messages=[];audio={'format':'pcm16'}
        if voice.model.endswith('voicedesign'):
            require(bool(voice.design_prompt));messages.append({'role':'user','content':voice.design_prompt})
        else:audio['voice']=voice.provider_voice
        messages.append({'role':'assistant','content':text})
        body={'model':voice.model,'messages':messages,'audio':audio,'stream':True}
        finished=False;size=0
        for event in self.transport(body,credential):
            for choice in event.get('choices',[]):
                data=choice.get('delta',{}).get('audio',{}).get('data')
                if data:
                    chunk=self.decode(data);size+=len(chunk);require(size<=MAX_AUDIO);yield {'pcm':chunk}
                if choice.get('finish_reason')=='stop':finished=True
        require(finished and size>0,'voice_provider_incomplete',502)
        # No character-priced billing evidence in the MiMo stream. Free-only
        # adapter cannot turn token counts into a made-up per-character charge.
        require(self.rate==0,'voice_mimo_pricing_unverified',503)
        yield {'done':True,'characters':0}
