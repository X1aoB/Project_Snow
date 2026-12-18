"""Count only synthetic system and user messages, using a local DeepSeek V4 tokenizer."""
import argparse
import asyncio
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
from uuid import UUID

APP = Path(__file__).resolve().parents[1]
BASE = "d0be15b983b42a941668013e3222357a52b9e050"
HASH = "89085f12ef79460ac5f66d1119325ddfc694b4ab209d80bbd81d35f081dc9614"


def common_prefix(a, b):
    return next((i for i,(x,y) in enumerate(zip(a,b)) if x != y), min(len(a),len(b)))


def counts(tokenizer, calls, expected):
    def encode(text):
        return tokenizer.encode(text, add_special_tokens=False).ids
    pieces = [[token for value in call for token in encode(value)] for call in calls]
    flat = "".join(value for call in calls for value in call)
    return {"calls":len(calls), "tokens":sum(map(len, pieces)), "bytes":len(flat.encode()),
            "prefix_pairs":[common_prefix(a,b) for a,b in zip(pieces, pieces[1:])],
            "retained":{key:value in flat for key,value in expected.items()}}


def single(count, source, variant):
    from tests import test_dialogue_v2_service as fixture
    from backend.snow_app.mvp_service import MVPService
    stack = fixture.DialogueV2RealGenerationStackTests(methodName="runTest")
    stack.setUp()
    stack.mvp.repository = SimpleNamespace(documents_by_id=lambda: {})
    stack.mvp.retrieve.side_effect = lambda *a, **kw: {
        **stack.mvp.retrieve.return_value, "session_context": kw["session_context"]}
    stack.mvp._character_expression_reference = lambda *a, **k: {}
    stack.mvp._dialogue_profile_prompt_context = lambda *a, **k: None
    stack.mvp._prompt = MVPService._prompt.__get__(stack.mvp)
    channel = "in_person" if source == "encounter" else "text"
    expected = {"last_reply":f"我记得第{count}座雪塔。", "question":"后来怎么样了？"}
    rows = []
    if source:
        expected["event"] = "刚看见一线星光。" if source == "letter" else "这个小盒的卡扣松不开。"
        rows.append({"role":"assistant","content":expected["event"],"communication_channel":channel,
                     "created_at":"2026-12-16T07:00:00Z", **({"origin":source} if variant!="baseline" else {})})
    for i in range(1, count+1):
        for j, (role,text) in enumerate((("user",f"还记得第{i}座雪塔吗？"),("assistant",f"我记得第{i}座雪塔。"))):
            rows.append({"role":role, "content":text, "communication_channel":channel,
                         "created_at":f"2026-12-16T08:{i:02}:{j:02}Z"})
    stack.run_chat(expected["question"], channel=channel, recent_history=rows)
    return [list(call.args[:2]) for call in stack.mvp._call_model.call_args_list], expected


async def group(meeting, variant):
    from tests.group_fixtures import Harness, IDS
    from tests.test_group_called_speakers import ask, line
    from tests.test_group_extended_protocol import extended
    channel, kind = ("in_person", "speech") if meeting else ("text", "message")
    h = Harness([line(cid,gathering=meeting) for cid in IDS[:3]])
    try:
        req = ask(h, IDS[:3], gathering=meeting)
        extended(h,"shared_memory","mentions","gathering_tools","continue_chat","topic")
        chat = req["chat"]
        size = 6 if meeting else 12
        chat.update(round_seq=size+1, content_blocks=[{"type":kind,"text":"现在轮到谁了？"}], recent_history=[])
        if not meeting:
            chat["members"] = IDS[:6]
        expected = {"first":"雪塔观察第1轮", "last":f"雪塔观察第{size}轮", "question":"现在轮到谁了？",
                    "speaker":"合成角色发言", "personal_cue":"器乐练习"}
        if not meeting:
            expected["title"] = "冬季值班组"
        if variant != "baseline":
            from backend.snow_app.dialogue_history import sign_link
            request = SimpleNamespace(character_id=IDS[0], segment_id=UUID(int=98), communication_channel="in_person")
            chat["speaker_links"] = {IDS[0]:[sign_link(h.settings,"synthetic-subject",request,
                [{"type":"speech","text":"我准备练乐器。"}])]}
            if not meeting:
                chat["group_name"] = expected["title"]
        for i in range(1,size+1):
            chat["recent_history"].append({"round_seq":i,"round_id":str(UUID(int=i)), "status":"complete",
                "communication_channel":channel,"user":{"created_at":f"2026-12-16T08:{i:02}:00Z",
                    "content_blocks":[{"type":kind,"text":f"雪塔观察第{i}轮"}]},
                "utterances":[{"speaker":cid, "created_at":f"2026-12-16T08:{i:02}:0{j+1}Z",
                               "content_blocks":[{"type":kind,"text":f"第{i}轮第{j}处，有新的雪花了。"}]}
                              for j,cid in enumerate(IDS[:3])]})
        result = await h.post(req)
        if result.status_code != 200 or len(h.provider.calls) != 3:
            raise RuntimeError(f"synthetic group failure {result.status_code} / {len(h.provider.calls)}")
        return [[m["content"] for m in call["messages"]] for call in h.provider.calls], expected
    finally:
        await h.close()


def sample(variant, tokenizer):
    from backend.snow_app import prompt_layout
    if variant == "equivalent":
        # The same new continuity inputs, prompts and instructions, bypassing
        # just the two new structural serializers. Keep all #142 optimizations.
        prompt_layout._group_history = lambda history: history
        prompt_layout._shared_turn_fields = lambda history, rows: history
    data = {}
    for name, rounds, source in [("letter",5,"letter"), ("encounter",10,"encounter"), ("solo",12,"")]:
        calls, expected = single(rounds, source, variant)
        if len(calls) != 1:
            raise RuntimeError("unexpected single-turn retries")
        data[name] = counts(tokenizer,calls,expected)
    for meeting in [True, False]:
        data["meeting" if meeting else "group"] = counts(tokenizer,*asyncio.run(group(meeting,variant)))
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--worker", choices=["baseline","equivalent","candidate"])
    args = parser.parse_args()
    if hashlib.sha256(args.tokenizer.read_bytes()).hexdigest() != HASH:
        raise SystemExit("Expected the published DeepSeek V4 tokenizer JSON")
    sys.path.insert(0, str(APP))
    if args.worker:
        from tokenizers import Tokenizer
        tokenizer = Tokenizer.from_file(str(args.tokenizer))
        with tempfile.TemporaryDirectory() as stage:
            if args.worker == "baseline":
                # Import the actual fixed backend, without modifying a checked-out branch.
                import backend
                archive = subprocess.check_output(["git","--no-optional-locks","archive","--format=tar",BASE,
                                                   "App/backend/snow_app","App/config/public_knowledge",
                                                   "App/config/public_media","App/config/content_denylist.json"], cwd=APP.parent)
                with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                    tar.extractall(path=stage,filter="data")
                backend.__path__ = [str(Path(stage)/"App/backend")]
            print(json.dumps(sample(args.worker,tokenizer)))
        return
    result = {"base":BASE, "tokenizer_sha256":HASH}
    for variant in ("baseline","equivalent","candidate"):
        run = subprocess.run([sys.executable,"-B",__file__,"--tokenizer",str(args.tokenizer.resolve()),
                              "--worker",variant], check=True,cwd=APP,stdout=subprocess.PIPE)
        result[variant] = json.loads(run.stdout)
    for name, row in result["candidate"].items():
        before, raw = result["baseline"][name], result["equivalent"][name]
        assert before["calls"] == raw["calls"] == row["calls"]
        assert raw["retained"] == row["retained"] and all(row["retained"].values())
        assert row["tokens"] <= raw["tokens"]
    print(json.dumps(result,indent=2))


if __name__ == "__main__":
    main()
