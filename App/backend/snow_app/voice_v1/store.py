"""Additive, atomic reservation ledger; never stores text or provider identifiers."""
from datetime import datetime,UTC,timedelta
from uuid import uuid4
from .cache import AudioCache
from sqlalchemy import MetaData,Table,Column,String,BigInteger,LargeBinary,select,update,insert,and_,func
from sqlalchemy.exc import IntegrityError
from .security import VoiceError,require

metadata=MetaData()
budgets=Table('public_voice_budget_v1',metadata,Column('scope',String(64),primary_key=True),Column('cap',BigInteger,nullable=False),Column('held',BigInteger,nullable=False),Column('spent',BigInteger,nullable=False))
operations=Table('public_voice_operation_v1',metadata,
    Column('subject',String(64),primary_key=True),Column('request_id',String(64),primary_key=True),
    Column('fingerprint',String(64),nullable=False),Column('cache_key',String(64),nullable=False,index=True),
    Column('voice_binding',String(64),nullable=False),Column('reconciliation_sha256',String(64)),Column('scope',String(64),nullable=False),Column('status',String(16),nullable=False),
    Column('reserved',BigInteger,nullable=False),Column('charged',BigInteger,nullable=False),Column('characters',BigInteger,nullable=False),
    Column('audio',LargeBinary),Column('created',BigInteger,nullable=False),Column('expires',BigInteger,nullable=False))

# Legacy T-1 routes are synthetic-only. Across legacy stores in this process all
# audio shares a single upper bound; the PostgreSQL operation log has no blobs.
_AUDIO = AudioCache()

class VoiceStore:
    def __init__(self,engine,now=lambda:int(datetime.now(UTC).timestamp())):
        self.engine=engine
        self.now=now
        self._namespace=uuid4().hex

    def _cache_key(self,row):
        return self._namespace,row['subject'],row['voice_binding'],row['cache_key']

    def _with_audio(self,row):
        result=dict(row)
        result['audio']=_AUDIO.get(self._cache_key(row)) if row['expires']>self.now() else None
        return result
    def initialize_sandbox(self,scope,cap=0):
        # Explicit test/sandbox bootstrap; product startup never calls create_all.
        require(type(cap)is int and 0<=cap<=300_000_000)
        metadata.create_all(self.engine)
        with self.engine.begin() as c:c.execute(insert(budgets).values(scope=scope,cap=cap,held=0,spent=0))
    def get(self,subject,request_id):
        with self.engine.connect() as c:
            row=c.execute(select(operations).where(operations.c.subject==subject,operations.c.request_id==request_id)).mappings().first()
            return self._with_audio(row) if row else None
    def reserve(self,subject,request_id,fingerprint,cache_key,scope,amount,voice_binding):
        require(type(amount)is int and amount>=0)
        try:
            with self.engine.begin() as c:
                c.execute(select(budgets.c.scope).where(budgets.c.scope==scope).with_for_update()).first()
                existing=c.execute(select(operations).where(operations.c.subject==subject,operations.c.request_id==request_id)).mappings().first()
                if existing:
                    require(existing['fingerprint']==fingerprint,'voice_request_conflict');return self._with_audio(existing),False
                unresolved=c.execute(select(operations.c.request_id).where(operations.c.subject==subject,operations.c.cache_key==cache_key,operations.c.status.in_(['pending','unknown']))).first()
                require(unresolved is None,'voice_reconciliation_required')
                cached=c.execute(select(operations).where(operations.c.subject==subject,operations.c.cache_key==cache_key,operations.c.status=='complete',operations.c.expires>self.now())).mappings().first()
                if cached and self._with_audio(cached)['audio'] is None:
                    cached=None
                reserve=0 if cached else amount
                changed=c.execute(update(budgets).where(budgets.c.scope==scope,budgets.c.held+budgets.c.spent+reserve<=budgets.c.cap).values(held=budgets.c.held+reserve))
                require(changed.rowcount==1,'voice_budget_exhausted',402)
                row=dict(subject=subject,request_id=request_id,fingerprint=fingerprint,cache_key=cache_key,scope=scope,voice_binding=voice_binding,reconciliation_sha256=None,
                    status='complete' if cached else 'pending',reserved=reserve,charged=0,characters=0,
                    audio=None,created=self.now(),expires=cached['expires'] if cached else self.now()+86400)
                c.execute(insert(operations).values(**row));return self._with_audio(row),not bool(cached)
        except IntegrityError:
            row=self.get(subject,request_id);require(row and row['fingerprint']==fingerprint,'voice_request_conflict');return row,False
    def finish(self,subject,request_id,*,status,audio=None,characters=0,charged=0,receipt=None):
        require(status in {'complete','failed','unknown'} and type(charged)is int and charged>=0 and type(characters)is int and characters>=0)
        with self.engine.begin() as c:
            row=c.execute(select(operations).where(operations.c.subject==subject,operations.c.request_id==request_id).with_for_update()).mappings().first()
            require(row is not None,'voice_request_missing',404)
            if row['status'] not in {'pending','unknown'}:return
            require(charged<=row['reserved'],'voice_usage_exceeds_reservation')
            if status=='unknown':
                c.execute(update(operations).where(operations.c.subject==subject,operations.c.request_id==request_id,operations.c.status=='pending').values(status='unknown'));return
            require(status!='complete' or isinstance(audio,bytes) and len(audio)>0,'voice_audio_missing')
            changed=c.execute(update(operations).where(operations.c.subject==subject,operations.c.request_id==request_id,operations.c.status.in_(['pending','unknown'])).values(status=status,audio=None,charged=charged,characters=characters,reconciliation_sha256=receipt))
            if changed.rowcount:
                c.execute(update(budgets).where(budgets.c.scope==row['scope']).values(held=budgets.c.held-row['reserved'],spent=budgets.c.spent+charged))
        if changed.rowcount and status=='complete' and row['expires']>self.now():
            _AUDIO.put(self._cache_key(row),audio)
    def expire_pending(self):
        with self.engine.begin() as c:return c.execute(update(operations).where(operations.c.status=='pending',operations.c.created<=self.now()-300).values(status='unknown')).rowcount
    def purge_audio(self):
        with self.engine.begin() as c:return c.execute(update(operations).where(operations.c.expires<=self.now()).values(audio=None)).rowcount
