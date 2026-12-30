"""Lease-backed publication and replay of validated group utterances."""
import asyncio
from copy import deepcopy
import json

from .dialogue_core import GenerationBudget
from .cache_usage import cache_counts, combined_cache
from .public_usage import group_usage


def durable_document(result):
    document = deepcopy(result)
    events, proofs = [], result.get("voice_proofs") or ()
    for utterance in result.get("utterances", []):
        for index, block in enumerate(utterance["content_blocks"]):
            record = {key: result[key] for key in ("request_id", "group_id", "communication_channel")}
            record.update(utterance_index=utterance["utterance_index"], character_id=utterance["character_id"],
                          sequence=len(events), block_index=index, block=deepcopy(block))
            if result.get("delivery_version") == 2:
                record["block_count"] = len(utterance["content_blocks"])
            if index == 0 and result["communication_channel"] == "in_person":
                record["performance"] = deepcopy(utterance["performance"])
            # With the end of her line comes the mark that lets it be read out, so nobody waits for the whole round.
            if index + 1 == len(utterance["content_blocks"]) and utterance["utterance_index"] < len(proofs):
                record["voice_proof"] = proofs[utterance["utterance_index"]]
            events.append(record)
    document["_group_blocks"] = events
    return document


def public_result(document, replay=False):
    if (document.get("disposition") == "partial" and not document.get("utterances")
            and not document.get("in_progress") and document.get("delivery_version") == 2
            and any(call.get("image_input") for call in document.get("usage", {}).get("calls", ()))):
        # A worker can die after a paid image reservation and before the first
        # utterance. Expose the saved receipt as a stopped, continuable round.
        document = {**document, "disposition": "stopped"}
    keys = ("protocol", "request_id", "group_id", "communication_channel", "disposition", "utterances",
            "site_day", "segment_id", "usage", "delivery_version", "in_progress", "unavailable_members", "summary", "summary_through_seq", "member_memories", "remember_sources", "voice_proofs")
    return {**{k: deepcopy(document[k]) for k in keys if k in document and
               (k not in {"member_memories", "remember_sources"} or not document.get("in_progress"))}, "idempotent_replay": replay}


def packet(event, value):
    return "event: " + event + "\ndata: " + json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n\n"


class GroupDeliveryJournal:
    def __init__(self, committed_document, replay=False):
        # Callers construct a journal only after a successful transaction ACK,
        # or after lookup has confirmed an uncertain ACK really committed.
        self.document, self.replay = committed_document, replay

    def packets(self):
        for record in committed_blocks(self.document):
            yield packet("committed_block", record)
        yield packet("state", public_result(self.document, self.replay))

def committed_blocks(document):
    if "_group_blocks" in document:
        return document["_group_blocks"]
    return durable_document(document)["_group_blocks"]


class GroupGenerationBudget(GenerationBudget):
    def __post_init__(self):
        if not 1 <= self.max_provider_calls <= 24:
            raise ValueError("group budget must cover at most 22 speakers, director and repair")


class GroupRoundStopped(Exception):
    def __init__(self, document):
        super().__init__("group_round_stopped")
        self.document = document


def receipt(calls):
    unknown=any(row["accounting_status"] == "unknown" for row in calls)
    result={"provider_calls":len(calls),"accounting_status":"unknown" if unknown else "confirmed" if calls else "no_call",
            "calls":calls}
    for field in ("input_tokens","output_tokens","total_tokens"):
        values=[row[field] for row in calls]
        result[field]=sum(values) if values and all(type(value) is int and value>=0 for value in values) else None
    result.update(combined_cache(calls))
    return result


def empty_group_document(data, unavailable=()):
    return {"protocol":"public-group-chat-v2","request_id":data["request_id"],"group_id":data["group_id"],
            "communication_channel":data["communication_channel"],"disposition":"partial","delivery_version":2,
            "unavailable_members":list(unavailable),"utterances":[],"usage":group_usage(receipt([]), data, "chat"),"_group_revision":0}


class GroupProgress:
    """Hold the last database-acknowledged document for this request only."""
    def __init__(self,data,unavailable,write,decorate):
        self.data = data
        self.document=empty_group_document(data, unavailable)
        self.changed=asyncio.Event()
        self.decorate=decorate
        self.write=write
        self.members=set(data.get("participants",data["members"]))

    async def save(self,next_document,charge=False):
        next_document["_group_revision"]=self.document["_group_revision"]+1
        saved = await self.write(next_document,charge)
        self.document = saved if saved is not None else next_document
        self.changed.set()
        if self.document["disposition"] == "stopped":
            raise GroupRoundStopped(self.document)

    async def reserve(self,purpose=None,character_id=None, *, image_input=False):
        next_document=deepcopy(self.document)
        calls=next_document["usage"]["calls"]
        if image_input and (purpose != "speaker" or character_id not in self.members
                            or any(call.get("image_input") for call in calls)):
            raise ValueError("invalid image call owner")
        calls.append({"call_index":len(calls),"purpose":purpose,"character_id":character_id,"accounting_status":"unknown",
                      **({"image_input": True} if image_input else {}),
                      "input_tokens":None,"output_tokens":None,"total_tokens":None})
        next_document["usage"]=group_usage(receipt(calls), self.data, "chat")
        await self.save(next_document,True)

    async def settle(self,event):
        next_document=deepcopy(self.document)
        calls=next_document["usage"]["calls"]
        index=event["call_index"]
        if type(index) is not int or not 0<=index<len(calls) or event["accounting_status"] not in {"confirmed","unknown"}:
            raise ValueError("invalid group call receipt")
        row=calls[index]
        if (row.get("image_input") != event.get("image_input") or row.get("image_input") and (
                row["character_id"] != event.get("character_id") or row["purpose"] != event.get("purpose"))):
            raise ValueError("image receipt changed")
        if event["purpose"] not in {"director","speaker","repair"} or event.get("character_id") not in self.members|{None}:
            raise ValueError("invalid group call owner")
        for key in ("input_tokens","output_tokens","total_tokens"):
            value=event.get(key)
            if value is not None and (type(value) is not int or value<0):
                raise ValueError("invalid group token count")
        updated={key:event.get(key) for key in row}
        updated.update(cache_counts(event))
        if row==updated:
            return
        if row["accounting_status"]=="confirmed":
            raise ValueError("group call already settled")
        calls[index]=updated
        next_document["usage"]=group_usage(receipt(calls), self.data, "chat")
        await self.save(next_document)

    async def mark_unavailable(self,row):
        if row.get("character_id") not in self.members or row.get("reason") not in {"generation_validation","character_data_unavailable"}:
            raise ValueError("invalid unavailable group member")
        if row in self.document["unavailable_members"]:
            return
        next_document=deepcopy(self.document)
        next_document["unavailable_members"].append(dict(row))
        await self.save(next_document)

    async def append(self,row):
        next_document=deepcopy(self.document)
        rows=next_document["utterances"]
        from .group_conversation import natural
        short = natural(self.data)
        previous = [r["character_id"] for r in rows]
        invalid_repeat = (len(rows) >= 3 or previous[-1:] == [row["character_id"]]) if short else row["character_id"] in previous
        if (type(row["utterance_index"]) is not int or row["utterance_index"]!=len(rows)
                or row["character_id"] not in self.members or invalid_repeat):
            raise ValueError("invalid group utterance order")
        rows.append(deepcopy(row))
        self.decorate(next_document)
        await self.save(next_document)

    def finish(self,generated):
        if self.document["utterances"]!=generated.get("utterances",[]):
            raise ValueError("generated result changed the confirmed group utterances")
        return {**generated,**{k:self.document[k] for k in ("member_memories","remember_sources","voice_proofs","usage","delivery_version") if k in self.document}}

    async def packets(self,job):
        sent=0
        while True:
            self.changed.clear()
            blocks=committed_blocks(self.document)
            for block in blocks[sent:]:
                sent+=1
                yield packet("committed_block",block)
            if job.done():
                break
            await self.changed.wait()
        document=job.result()
        if document.get("terminal_error"):
            yield packet("error",{**document["error"],"usage":document.get("usage",self.document["usage"])})
            return
        for block in committed_blocks(document)[sent:]:
            yield packet("committed_block",block)
        yield packet("state",public_result(document))
