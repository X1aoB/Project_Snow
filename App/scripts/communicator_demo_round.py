"""Local-only performance of a synthetic round using the product's speaker rules."""
import asyncio
import time

from backend.snow_app.group_delivery import committed_blocks, packet, public_result
from backend.snow_app.group_speaker_round import round_roster, voluntary_speakers


def select_demo_speakers(data, available, required):
    roster, optional, needs_director = round_roster(data, available, required)
    if not optional:
        return roster
    # Simulate a short director choice without contacting a model. Successive
    # rounds vary between zero and two volunteers before the normal fallback.
    count = data["round_seq"] % 3 if needs_director else len(optional)
    return roster + voluntary_speakers(optional[:count], optional, required)


# Written for the simulator. Short greetings and responses for the same quiet
# scene, never used as model evidence, shared history or a voice recording.
MOMENTS = {
    "里芙": ("亲爱的，这边。我给你留了位置。", "嗯。我就在你旁边，亲爱的。"),
    "芬妮": ("达令！一眼就找到我了吧？", "今天破例，肩膀借你。……想靠多久都行。"),
    "肴": ("唔，都来了？给我也挤个地方。", "正好，我也想眯会儿。咱俩谁也别催谁。"),
    "安卡希雅": ("组队成功。队长，就等你了。", "暂停键按好了。等你想动了再继续。"),
    "伊切尔": ("在这里！我看到大家啦！", "那我挨着你坐。嘘，小小声。"),
    "克罗瑞娜": ("各位好。您也到了，真好。", "您安心歇会儿。这段时间，我替您留着。"),
    "凯茜娅": ("哟，今天还挺热闹。", "好啊，连歌都先不放了。听你的。"),
    "卜卜": ("嘿嘿，赶上啦！大家好呀。", "嗯嗯，我把想说的先攒着，等你歇够了。"),
    "奈莉德": ("来得正巧，大家都在。", "好。今天就尝尝什么都不做的滋味。"),
    "妮塔": ("嘿，我来啦！这儿还空着吧？", "成，今天这段空闲咱俩平分。"),
    "恩雅": ("来啦？往这边一点，大家都能坐下。", "来，靠一靠姐姐。累了就不必说话啦。"),
    "晴": ("嗨！我可没迟到啊。", "行，坐吧。我陪你，哪儿也不去。"),
    "猫汐尔": ("人数对上了。大家好。", "嗯。发呆的时间，今天就不计时了。"),
    "琴诺": ("大家好……我坐这儿可以吗？", "我也想……和你安安静静地待一会儿。"),
    "瑟瑞斯": ("我到了。各位，久等。", "好。剩下的事稍后再说，我陪着你。"),
    "米娅": ("终于见面啦，过来一起吧。", "那就再多坐一会儿呀。我也舍不得走。"),
    "胧嫣": ("诸位，见到你们真好。", "依你。这样并肩坐着，倒也舒心。"),
    "芙提雅": ("来啦来啦！刚好有件趣事想说。", "那我的新发现就……嗯，保密到你休息好为止。"),
    "苔丝": ("看这里——哎呀，被发现了。", "好，接下来表演的是……安静陪你。"),
    "茉莉安": ("各位好，您也来得正巧。", "好。您就这样松松肩，陪我坐一会儿吧。"),
    "薇蒂雅": ("哦？都在等我吗？", "我猜，现在连一句多余的话也省了最好。嗯。"),
    "辰星": ("嗯，我到了。今天人很齐。", "嗯，坐这边。别的事可以等。"),
}


# Surprise, sunset, farewell. The simulator must not change the actual scene.
GUIDE_LINES = {
    "里芙": ("那我先把眼睛闭上。好了，亲爱的。", "嗯。想和你看完最后一点光。", "晚安，亲爱的。明天见。"),
    "芬妮": ("等一下！本小姐先猜一次，猜中了也归我。", "走，达令！今天的头等座可得归我们俩。", "晚安。明早看谁先说早安，敢不敢……算了，明早再比。"),
    "肴": ("唔，要坐起来收吗？那我稍微期待一下。", "成，挑个能靠着的地方啊。", "嗯，明天……哈啊，晚安。"),
    "安卡希雅": ("先别剧透。我猜是隐藏奖励。", "限时景色。现在出发应该赶得上。", "存档完毕。明天继续，晚安。"),
    "伊切尔": ("真的给我？我把手伸出来啦！", "好！我想看太阳一点点变扁！", "晚安！明天也要见到你。"),
    "克罗瑞娜": ("是给我的？那我就不客气地收下了。", "好呀。今天的最后几分钟，想同您一起过。", "您也早些休息。晚安。"),
    "凯茜娅": ("哦，你倒会挑时候。我刚好心情不错。", "行啊。回来的路上，歌由我挑。", "好梦。再聊下去，天都要亮了。"),
    "卜卜": ("嘿嘿，我猜……哎呀，还是你揭晓吧！", "去呀！听说第一颗星星就藏在晚霞后面。", "好梦好梦，今晚这句算我送你的。"),
    "奈莉德": ("先让我闻闻。唔，好像猜不出来。", "好。今天的晚霞会是什么颜色呢？", "嗯，今晚就聊到这里。好梦。"),
    "妮塔": ("还有我的份？嘿，那我可赚到啦！", "不用花钱的好景色，当然要去！", "明天见。今天这觉咱可得睡够本。"),
    "恩雅": ("呀，这回轮到姐姐收礼物了？", "好呀。要是起风了，就往姐姐这边靠一靠。", "把被角掖好。晚安啦。"),
    "晴": ("来，尽管放马过来！……是要我闭眼吗？", "走啊！趁天还亮，咱们挑个视野好的地方。", "行，明天见。说好啦，可别熬夜！"),
    "猫汐尔": ("我注意到你藏起来的那只手了。", "好。想看看影子最长的时候有多长。", "收到。今晚的记录，就停在这声晚安。"),
    "琴诺": ("是、是给我的吗？那我……可以现在看吗？", "嗯……我想和你一起看。", "明天见。今天能和你说上话，真好。"),
    "瑟瑞斯": ("我没料到。谢谢，我很期待。", "来得及。我和你一起去。", "好。剩下的事留到明天，晚安。"),
    "米娅": ("你刚才一直在藏的，就是这个呀？", "去呀。等天暗下来，我们再慢慢走回来。", "那明天也留一点时间给我呀。晚安。"),
    "胧嫣": ("如此郑重，倒教我有些好奇了。", "正合我意。日落后那一抹余晖，也别错过。", "好，明日再叙。愿你今夜安眠。"),
    "芙提雅": ("我先提三个猜想！不对，一次只能猜一个？", "走！我想看看哪片云会最先变红。", "好，今天就到这儿！新点子我明天再讲。"),
    "苔丝": ("哎呀，今天我是台下的观众啦。请开始吧！", "去看天空变个颜色？乐意奉陪。", "帷幕落下啦。晚安，明天见。"),
    "茉莉安": ("那我该用哪副表情迎接……算了，让您看真的吧。", "乐意之至。今天我想放下相机，陪您看。", "祝您有个好梦。明天见。"),
    "薇蒂雅": ("有意思。刚才那句话也是线索之一吗？", "好。你忽然约我，大概还有别的话想说。", "嗯，今晚就不猜你的心思了。好梦。"),
    "辰星": ("等一下，给我一点时间猜。", "好。最好的那段光很短，现在走。", "明天见。晚安。"),
}


def local_conversation(data, available, registry, samples):
    """Author offline turns in order with no private history or provider."""
    from backend.snow_app import group_conversation as turns
    from backend.snow_app.group_speaker_round import rotation
    from backend.snow_app.relationship_address import spoken_block

    queue = turns.order(data, registry, rotation(data, available))
    if not queue:
        return []
    topic = turns.message(data["content_blocks"])
    drinks = any(x in topic for x in ("茶", "咖啡", "喝", "奶", "水", "饮料"))
    choices = ("红茶", "热牛奶", "柠檬水", "冰美式", "热可可", "茉莉花茶")
    rows = []
    cid = queue[0]
    while cid:
        name = registry[cid]["name"]
        if turns.greeting(data) and name in MOMENTS:
            text = MOMENTS[name][0]
        elif topic.rstrip("。？！!?") == "今天有点累，陪我坐一会儿吧" and name in MOMENTS:
            text = MOMENTS[name][1]
        elif drinks:
            cup = choices[(available.index(cid) + data["round_seq"]) % len(choices)]
            if not rows:
                text = f"分析员，我想喝{cup}。你们呢？"
            else:
                last = rows[-1]
                who = registry[last["character_id"]]["name"]
                previous = turns.message(last["content_blocks"])
                picked = next((word for word in choices if word in previous), "")
                text = f"{who}要的{picked}我记下了，我选{cup}！" if len(rows)==1 else f"那我跟{who}一样。"
        elif not rows:
            text = samples[name]
            if name == "里芙":
                text = "亲爱的，我在。你说吧。"
            elif name == "芬妮":
                text = "达令，第一票可得留给我！你们呢？"
        else:
            last = rows[-1]
            who = registry[last["character_id"]]["name"]
            previous = turns.message(last["content_blocks"])
            if previous.endswith("？"):
                text = f"{who}，我来接。" + samples[name].split("。")[0] + "。"
            elif len(rows) == 1:
                text = f"{who}说得对，我也想听。" if name != "安卡希雅" else f"收到，跟随队友{who}。"
            else:
                text = f"那就按{who}刚才说的来？"
        text = spoken_block(cid, text)
        rows.append({"character_id": cid, "content_blocks":[{"type":"message","text":text}]})
        cid = turns.next_turn(data, registry, queue, rows, None, set())
    return rows


class DemoRound:
    def __init__(self, result, decorate, *, pre_stopped=False, interval=0.65, clock=time.monotonic):
        self.result = result
        self.decorate = decorate
        self.clock = clock
        self.started = clock()
        self.interval = interval
        self.stopped_count = 0 if pre_stopped else None
        self.changed = asyncio.Event()
        self.memories = {}

    def ready(self):
        return min(len(self.result["utterances"]), 1 + int((self.clock() - self.started) / self.interval))

    def state(self, *, stop=False):
        count = self.ready()
        total = len(self.result["utterances"])
        if stop and count < total and self.stopped_count is None:
            self.stopped_count = count
            self.changed.set()
        stopped = self.stopped_count is not None
        said = self.stopped_count if stopped else count
        result = {**self.result, "utterances": self.result["utterances"][:said]}
        if "voice_proofs" in result:
            result["voice_proofs"] = result["voice_proofs"][:said]
        if stopped:
            result["disposition"] = "stopped"
        elif count < total:
            result.update(disposition="partial", in_progress=True)
        if (stopped or count == total) and self.decorate is not None:
            self.decorate(result)
            self.memories = result.get("member_memories", {})
            self.decorate = None
        if self.memories:
            result["member_memories"] = self.memories
        return result

    async def packets(self, replay):
        sent = 0
        while True:
            result = self.state()
            blocks = committed_blocks(result)
            for block in blocks[sent:]:
                yield packet("committed_block", block)
            sent = len(blocks)
            if replay or not result.get("in_progress"):
                yield packet("state", public_result(result, replay))
                return
            due = self.started + len(result["utterances"]) * self.interval
            try:
                await asyncio.wait_for(self.changed.wait(), max(0, due - self.clock()))
            except TimeoutError:
                pass
