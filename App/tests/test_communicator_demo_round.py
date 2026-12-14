import asyncio
import json

from backend.snow_app.group_generation import addressed_speakers
from scripts.communicator_demo_round import DemoRound, select_demo_speakers
from tests.group_fixtures import IDS, utterance


def test_demo_director_uses_required_then_at_most_two_volunteers():
    members=IDS[:6]
    registry={cid:{"name":f"合成角色{i}","aliases":[]} for i,cid in enumerate(members)}
    data={"communication_channel":"text","recent_history":[],"mention":"","mentions":[members[3]],
          "quote":{"character_id":members[0]},"content_blocks":[{"type":"message","text":"请合成角色2也说说"}]}
    required=addressed_speakers(data,registry)
    assert required==[members[3],members[0],members[2]]
    for seq in (1,2,3):
        data["round_seq"]=seq
        selected=select_demo_speakers(data,members,required)
        assert selected[:3]==required and len(selected)==3+seq%3 and len(set(selected))==len(selected)
        assert 1<=len(select_demo_speakers(data,members,[]))<=2
    history=[{"round_seq":1,"utterances":[{"speaker":cid} for cid in members[:3]]}]
    data.update(communication_channel="in_person",recent_history=history,round_seq=2)
    assert select_demo_speakers(data,members,[])==members[3:]


def test_demo_stop_replays_only_committed_prefix_and_early_stop_costs_nothing():
    now=[0.0]
    base={"protocol":"public-group-chat-v2","request_id":"demo","group_id":"group",
          "communication_channel":"text","disposition":"complete","delivery_version":2,"usage":{"provider_calls":0,"calls":[]},
          "utterances":[{"character_id":cid,"utterance_index":i,"content_blocks":utterance(cid)["content_blocks"]}
                        for i,cid in enumerate(IDS[:6])]}
    sim=DemoRound(base,lambda _:None,interval=1,clock=lambda:now[0])
    assert len(sim.state()["utterances"])==1
    now[0]=1.5
    stopped=sim.state(stop=True)
    assert stopped["disposition"]=="stopped" and len(stopped["utterances"])==2
    now[0]=500.0
    assert sim.state()==stopped and sim.state(stop=True)==stopped and stopped["usage"]["calls"]==[]
    async def replay():
        events=[s async for s in sim.packets(True)]
        assert len(events)==3
        assert json.loads(events[-1].split("data: ")[1])["disposition"]=="stopped"
    asyncio.run(replay())
    early=DemoRound({**base,"utterances":[]},lambda _:None,pre_stopped=True)
    assert early.state()["disposition"]=="stopped" and early.state()["utterances"]==[]
