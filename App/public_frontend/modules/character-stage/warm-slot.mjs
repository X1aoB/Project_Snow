// One speculative actor. Ownership, budget and cancellation are independent of draw.
export class WarmSlot {
  constructor({prepare,release,canFit,enabled=true}){Object.assign(this,{prepare,release,canFit,enabled});this.row=null;this.disposed=false;this.revision=0;}
  async offer(asset){
    if(!this.enabled||this.disposed)return false;
    if(this.row?.id===asset.characterId)return this.row.promise;
    const owner=++this.revision;await this.clear(false);
    if(owner!==this.revision||this.disposed||!this.canFit(asset,null))return false;
    const row={id:asset.characterId,abort:new AbortController(),actor:null};this.row=row;
    row.promise=(async()=>{
      let actor;
      try{
        actor=await this.prepare(asset,row.abort.signal);
        if(this.disposed||this.row!==row||row.abort.signal.aborted||!this.canFit(asset,actor)){
          this.release(actor);if(this.row===row)this.row=null;return false;
        }
        row.actor=actor;return true;
      }catch{if(this.row===row)this.row=null;return false;}
    })();return row.promise;
  }
  async take(id){
    const row=this.row;if(!row||row.id!==id)return null;
    await row.promise;
    if(this.row!==row||!row.actor)return null;
    this.row=null;const actor=row.actor;row.actor=null;return actor;
  }
  async clear(invalidate=true){
    if(invalidate)this.revision++;
    const row=this.row;this.row=null;if(!row)return;
    row.abort.abort();
    if(row.actor){this.release(row.actor);row.actor=null;}
    await row.promise;
  }
  dispose(){this.disposed=true;return this.clear();}
  get actor(){return this.row?.actor||null;}
}
