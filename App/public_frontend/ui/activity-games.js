import { h, icon, toast, segmented } from "/ui/dom.js";
import { GAMES, topic, roll } from "/modules/activity-deck.js";
import { invoke, finish, previewAllowed } from "/modules/activity-turn.js";
import { saveRound } from "/modules/activity-journal.js";
import { abandon, action, available, back, guard, modePicker, nameOf, needsLine, newRound, person, quiet } from "/ui/activity-parts.js";
import { activeRoom, enterRoom, gameMessage, gameResult, mountPlay } from "/ui/activity-chat.js";

const choices = kind => ["poll", "match"].includes(kind);
const groupOf = (ctx, id) => ctx.host.groups()?.rows().find(row => row.id === id);
function grid(pick) {
  return h("div.play-grid", {}, Object.entries(GAMES).map(([kind,[label,note,symbol]], index) =>
    h("button.play-game", { dataset: { kind }, onclick: () => pick(kind) },
      h("span", {}, icon(symbol), h("small", {}, String(index + 1).padStart(2, "0"))), h("b", {}, label), h("small", {}, note))));
}

async function enter(ctx, destination, start = false) {
  const place = await enterRoom(ctx, destination);
  if (!place || !available(ctx)) return;
  const playing = mountPlay(ctx, place, render);
  if (start && playing.round.improvise) await playing.act(() => advance(playing));
}

function resume(ctx) {
  const { round:r, host } = ctx;
  const groupId = r.scope.startsWith("group:") ? r.scope.slice(6) : "";
  const group = groupId && host.groups()?.group(groupId);
  const closed = r.room?.type === "meeting" && !activeRoom(host, r);
  const changed = !!groupId && (!group || !r.people.every(id => group.members.includes(id)) ||
    r.room && r.room.revision !== group.membershipRevision);
  const legacy = !r.room && !groupId;
  const face = r.room?.type === "face" && host.state.threads.get(r.room.id);
  const moved = face && (face.conversationSegmentId !== r.room.segment || face.channel !== "in_person");
  const unavailable = closed || changed || moved || legacy && r.people.length < 2;
  const info = moved ? "之前的面对面已经结束。你可以保存这局，或结束后重新邀请。" :
    closed ? "小聚已经结束，不能再发言。" : changed ? "成员已变化，为保护原参与者的回答，这局不能转给新的成员。" :
    legacy ? r.people.length > 1 ? "这是旧版单独保存的一局。继续时会按原名单新建群聊。" : "旧版单人局可以保留到手账。" :
    (r.room?.type === "face" ? "回到原来的面对面继续。" : "只在原来的聊天中继续。");
  const proceed = () => enter(ctx, { type:"group", id:groupId });
  const controls = [abandon(ctx)];
  if (!unavailable) controls.push(action(ctx, "继续这局", proceed));
  if (unavailable && r.pending) {
    controls.push(action(ctx, "查询原结果", async () => {
      if (r.pending.phase !== "follow") return advance({ ...ctx, receiptOnly:true }, true);
      // The original face-to-face ended. Reconcile its charge, without sending
      // an old reply into a different conversation or treating it as a game turn.
      await invoke(ctx, "follow", r.pending.members, true);
      r.afterFailed = true;
      await saveRound(host, ctx.book, r);
      if (available(ctx)) resume(ctx);
    }));
  } else if (unavailable && host.canRecordNotebook() && (r.lines.length || r.counts)) {
    controls.push(action(ctx, r.kind === "story" ? "收入故事集" : "记入手账", () => save(ctx)));
  }
  if (!unavailable && activeRoom(host, r)?.ready && !ctx.busy) return void ctx.act(proceed);
  ctx.show(nameOf(r.kind), [h("h3", {}, r.people.map(ctx.name).join("、")), quiet(info),
    r.pending && quiet("上一条结果待查询，查询不会再次调用模型。")], controls);
}

// This surface only chooses a room, people and rules. No answers are ever
// entered, generated or revealed in it.
export function openGames(ctx, groupId, game, stage = false) {
  if (ctx.round) return resume(ctx);
  const { host } = ctx, live = host.groups()?.activityRoom();
  const meeting = stage && live?.meeting, face = stage && !meeting && host.state.selected;
  const group = meeting ? { id:live.id, name:"这场小聚", members:meeting.participants }
    : groupId ? groupOf(ctx, groupId) : { members:host.state.characters.map(c => c.character_id) };
  if (!group || stage && !meeting && !face) return ctx.go({});
  const choose = kind => setup(ctx, kind, { group, face, meeting, stage });
  if (Object.hasOwn(GAMES, game)) return choose(game);
  ctx.show(stage ? "面对面活动" : groupId ? "在群里一起玩" : "找人一起玩", [
    group.name && h("p.play-caption", {}, icon("users"), group.name),
    grid(choose), quiet(stage ? "在当前对话里玩，结束后接着聊。" : groupId ? "可以只邀请部分成员。全员参加时，结束后可让她们接着聊本局结果。" : "先选玩法，再去群聊或小聚里开始。")],
    [back(ctx, "基地日常"), action(ctx, "活动手账", () => ctx.go({ notebook:"*" }), "soft"),
      action(ctx, "故事集", () => ctx.go({ notebook:"stories" }))]);
}

function setup(ctx, kind, { group, face, meeting, stage }) {
  if (needsLine(ctx, kind)) return;
  const { host } = ctx;
  const minimum = kind === "poll" || (!face && !group.id) ? 2 : 1;
  const invited = group.id ? group.members.slice(0, 3) : face ? [face] : [];
  const r = ctx.round = newRound(ctx, kind, "", invited);
  let destination = group.id ? (meeting ? "meeting" : "group") : stage || !host.groups()?.canCreate() ? "meeting" : "group";
  const prompt = h("div.play-question"), people = h("div.play-people");
  const request = action(ctx, "开始", async () => {
    if (host.busy() || !r.people.every(cid => group.members.includes(cid))) throw Error("activity_busy");
    if (r.people.length < minimum) return toast("再选一位参与者。");
    if (!r.improvise) {
      const text = question.value.trim();
      if (text) r.question = text;
      if (custom && custom.some(field => field.value.trim())) {
        const values = custom.map(field => field.value.trim()).filter(Boolean);
        if (values.length < 2 || new Set(values).size !== values.length) return toast("请填写至少两个不同的选项。");
        r.options = values;
      }
    }
    r.phase = r.improvise ? "topic" : "play";
    await enter(ctx, { type:face && r.people.length === 1 ? "face" : destination, id:group.id || (face && r.people.length === 1 ? face : ""), from:face || "" }, true);
  });
  const mode = modePicker(ctx, r, () => {
    const max = r.people.length + Number(Boolean(r.improvise));
    request.textContent = group.id || face && r.people.length === 1 ? "在这里开始" : destination === "meeting" ? "进入小聚并开始" : "建群并开始";
    if (!r.online) return "本地模拟 · 本局不调用模型";
    const line = r.effort ? "Codex 订阅 · " + r.model + " · " + (host.constants.SUBSCRIPTION_EFFORT_LABELS[r.effort] || r.effort) : r.model;
    return line + " · 本局最多调用 " + max + " 次" + (r.improvise ? "，含出题 1 次。" : "，每人最多 1 次。") +
      (r.effort ? "依次使用订阅额度，请保持电脑连接。" : "") +
      (kind === "poll" ? "" : "开启自动合成且已配音的角色会读出回答，语音单独计费。");
  });
  function paint() {
    for (const button of people.children) button.setAttribute("aria-pressed", String(r.people.includes(button.dataset.cid)));
    request.disabled = r.people.length < minimum;
    count.textContent = "已选 " + r.people.length + " / " + Math.min(group.members.length, 6);
    order.hidden = !r.people.length;
    order.textContent = r.people.map(ctx.name).join(kind === "poll" ? "、" : " → ");
    mode.pay();
  }
  const count = h("small"), order = h("p.play-order", { role:"status", "aria-label":"已邀请" });
  // Keep preselected guests in sight above the fold. Tapping a guest never moves their button.
  for (const cid of new Set([...invited, ...group.members])) people.append(h("button", { dataset: { cid }, disabled: cid === face, onclick: () => {
    if (ctx.busy || cid === face) return;
    if (r.people.includes(cid)) r.people.splice(r.people.indexOf(cid), 1);
    else if (r.people.length < 6) r.people.push(cid);
    else toast("一局最多邀请六位。");
    paint();
  } }, person(ctx, cid), ctx.name(cid), icon("check")));
  const question = h("textarea", { rows: 2, maxLength: 150, "aria-label": "自己出题", placeholder: "留空使用上面的题目" });
  const custom = choices(kind) && Array.from({ length: kind === "poll" ? 4 : 2 }, (_,n) => h("input", {
    "aria-label": "选项" + (n + 1), placeholder: "选项 " + (n + 1) + (n >= 2 ? "（选填）" : ""), maxLength: 30 }));
  function next(i) {
    const cue = topic(kind, i);
    r.question = cue.text;
    r.options = cue.options;
    prompt.replaceChildren(h("small", {}, kind === "story" ? "故事开头" : "本局题目"), h("b", {}, cue.text),
      h("button.link", { onclick: () => next(i + 1) }, icon("swap"), "换一题"));
  }
  const start = roll(r.id, 120);
  next(start);
  paint();
  const edit = h("details.play-custom", {}, h("summary", {}, "自己出题"), question, custom || null,
    previewAllowed(host) && kind === "truth" && quiet("本地模拟只回答小吉出的题。自拟题可以自己作答，角色会跳过。"));
  const source = h("div.play-block", {}, prompt, edit);
  const pick = () => { source.hidden = Boolean(r.improvise); };
  mode.node.addEventListener("click", pick);
  const rooms = !stage && !group.id && host.groups()?.rows() || [];
  const route = !stage && !group.id && host.groups()?.canGather() && host.groups()?.canCreate() &&
    segmented("在哪里玩", [["group","新建群聊"], ["meeting","面对面小聚"]], destination, type => { destination = type; paint(); });
  const safe = kind === "poll" ? "至少两位角色，选票不署名，只统计总数。" : kind === "story" ? "你先写，再按邀请顺序接下去。" :
    kind === "truth" ? "小吉主持，按邀请顺序轮流回答，随时可以跳过。" : "大家独立作答，翻牌前互相看不到选择。";
  ctx.show(nameOf(kind), [h("section.play-block", {}, h("h3", {}, group.id ? "邀请成员" : "选人开局", count), route,
      face && quiet("只选她就在当前对话开始。邀请更多人会进入一场小聚。"),
      people, order, quiet(safe)), source, mode.node,
    rooms.length > 0 && h("section.play-block", {}, h("h3", {}, "或在已有群聊中玩"), rooms.map(room =>
      h("button.play-row", { onclick: () => ctx.go({ groupId:room.id, kind }) }, person(ctx, room.members[0]),
        h("span", {}, h("b", {}, room.name), h("small", {}, room.members.map(ctx.name).join("、"))), icon("chev"))))],
    [back(ctx, "换个玩法", { games:true, groupId:group.id, stage }), request]);
}

function tally(r) {
  return r.kind === "poll" ? r.options.map((label,i) => label + " " + r.counts[i] + " 票").join(" · ") :
    r.kind === "match" ? "有 " + r.same + " 位和你选得一样" : "";
}
async function save(ctx) {
  const { round:r } = ctx;
  const attendees = choices(r.kind) ? r.people : r.lines.filter(line => line.cid && !line.skipped).map(line => line.cid);
  const entry = await finish(ctx, { title:r.question, subtitle:tally(r), room:r.room,
    lines:r.kind === "poll" ? [] : r.lines.filter(line => !line.skipped), people:attendees }, r.kind !== "truth");
  if (!ctx.finish) return ctx.go({ entry });
  ctx.finish();
  toast(r.kind === "story" ? "已收入故事集。" : "已记入活动手账。");
}

function performanceOf(result, cid, index, text, recovered = false) {
  const value = result.answers?.[index];
  if (!value?.text || value.text === "跳过") return {cid,text,skipped:true};
  return { cid, text, at:Date.now(), recovered, requestId:result.request_id, utteranceIndex:index,
    performance:value.performance, voiceProof:value.voice_proof,
    ...(text !== value.text ? {spoken:value.text} : {}) };
}

async function continueGame(ctx, recover = false) {
  const { host, book, round:r } = ctx, place = activeRoom(host, r);
  const outcome = gameResult(r);
  if (!outcome || !place?.ready || host.busy()) throw Error("activity_changed");
  if (!r.follow && !recover && (!host.configured() || host.state.provider !== r.provider || host.state.model !== r.model ||
      (r.effort && r.effort !== host.state.reasoningEffort))) throw Error("activity_line");
  if (r.room.type !== "face") {
    if (!place.continueGame) throw Error("activity_changed");
    const focus = r.lines.findLast(line => line.cid && !line.skipped)?.cid;
    await saveRound(host, book, r, {remove:true});
    if (!available(ctx)) return;
    ctx.finish();
    const same = activeRoom(host, r);
    if (same?.ready && same.form === place.form) await same.continueGame(outcome, focus);
    return;
  }
  const fromCache = recover || Boolean(r.follow);
  if (!r.follow) {
    r.outcome = outcome;
    ctx.wait(ctx.name(r.room.id) + "想再说一句");
    const result = await invoke(ctx, "follow", [r.room.id], recover);
    const line = performanceOf(result, r.room.id, 0, result.answers?.[0]?.text, recover);
    if (line.skipped) {
      r.warning = "她没接上这句，没有再次请求。";
      r.afterFailed = true;
    } else r.follow = line;
    await saveRound(host, book, r);
  }
  if (!available(ctx)) return;
  if (!r.follow) return render(ctx);
  const row = gameMessage(r.follow);
  await host.receiveGameReply(r.room, row, async () => {
    await saveRound(host, book, r, {remove:true});
    if (ctx.isOpen()) ctx.finish({presenting:true});
  }, !fromCache);
}

function render(ctx) {
  const { round:r, host, book } = ctx, kind = r.kind, story = kind === "story", poll = kind === "poll", voting = choices(kind);
  const done = r.phase === "done", lines = !voting || done && !poll ? r.lines : [];
  const controls = [], add = (label, run, style = "primary") => controls.push(action(ctx, label, run, "sm." + style));
  let status = "", input = null;
  if (r.pending) {
    status = "上一条结果还没取到，" + (r.effort ? "可能已使用订阅额度。" : "可能已计费。") + "只查询，不会重复发送。";
    add("查询原结果", () => r.pending.phase === "follow" ? continueGame(ctx, true) : advance(ctx, true));
  } else if (r.problem) {
    status = r.problem === "activity_private" ? "输入可能含隐私，未发送给模型。请结束本局再换题。" : "线路不可用，进度保留在本机。";
  } else if (r.phase === "topic") {
    status = "还没有出题。";
    add("继续出题", () => advance(ctx));
  } else if (r.phase === "play" && voting) {
    status = poll ? "投一票，揭晓时只公布合计。" : "你先选，她们会独立作答。";
    r.options.forEach((text, index) => add(text, async () => {
      if (!poll) r.pick = index;
      if (r.counts) {
        // Receipt-only poll recovery returns the aggregate without the user's
        // anonymous ballot. Add it locally and never publish it to a speaker.
        r.counts[index]++;
        r.phase = "sealed";
        await saveRound(host, book, r);
        return render(ctx);
      }
      await advance(ctx, false, index);
    }, "soft"));
  } else if (r.phase === "play") {
    const begin = async text => {
      if (text) r.lines.push({ cid:"", text });
      r.phase = "next";
      await saveRound(host, book, r);
      await advance(ctx);
    };
    status = story ? "你先写一句，再由她们接下去。" : "你先来，或把题目传给" + ctx.name(r.people[0]) + "。";
    input = ctx.input(story ? "写下故事的下一句" : "写下你的回答（本局可见）", story ? "交给她" : "回答", begin);
    if (!story) add("跳过我的回答", () => begin(""), "soft");
  } else if (r.phase === "sealed") {
    status = poll ? "已封票，只公布合计。" : "答案都写好了。";
    add(poll ? "公布票数" : "一起翻牌", async () => {
      r.phase = "done";
      await saveRound(host, book, r);
      if (!poll) {
        for (const line of r.lines.filter(line => line.cid && !line.skipped)) {
          if (!available(ctx)) return;
          await ctx.typing(line, null, !line.recovered);
        }
      }
      render(ctx);
    });
  } else {
    const cid = r.people[r.step], answered = r.lines.some(line => !line.skipped);
    if (done) {
      status = voting ? tally(r) : story ? "故事接完了。" : answered ? "这一圈答完啦。" : "这题大家都跳过啦。";
    } else {
      status = "轮到" + ctx.name(cid) + "，第 " + (r.step + 1) + " / " + r.people.length + " 位。";
      add(story ? "继续接龙" : "问" + ctx.name(cid), () => advance(ctx));
      if (!story) add("跳过这一位", async () => {
        r.lines.push({ cid, text:"跳过", skipped:true });
        r.step++;
        if (r.step === r.people.length) r.phase = "done";
        await saveRound(host, book, r);
        render(ctx);
      }, "soft");
    }
    if (done && !r.afterFailed && gameResult(r) && (r.room.type === "face" || activeRoom(host, r)?.continueGame)) {
      const cost = r.room.type === "face" ? "1 次" : "最多 4 次";
      status += r.follow ? " 她还留了一句话。" : " 接着聊会结束本局，由她先开口，另用聊天线路 " + cost + "。";
      add(r.follow ? "看她的回应" : "接着聊", () => continueGame(ctx));
    }
    if (host.canRecordNotebook() && (voting && done || !voting && answered && r.lines.length)) {
      add(story ? "收入故事集" : done ? "记入手账" : "到这里，记入手账", () => save(ctx), done ? "primary" : "soft");
    }
    if (done) add("再来一局", async () => {
      await saveRound(host, book, r, {remove:true});
      if (!ctx.isOpen()) return;
      ctx.finish(false);
      host.openActivities({ games:true, groupId:r.room.type === "face" ? "" : r.room.id, stage:r.room.type !== "group", kind });
    }, "soft");
  }
  ctx.paint({ status, lines, controls, input });
}

async function advance(ctx, recover = false, pick) {
  const { round:r, host, book } = ctx;
  const story = r.kind === "story", voting = choices(r.kind);
  let stopped = false;
  const stop = () => { stopped = true; };
  do {
    guard(ctx);
    if (!ctx.receiptOnly && !activeRoom(host, r)) throw Error("activity_changed");
    const task = r.pending?.phase || (r.phase === "topic" ? "topic" : "react");
    const topic = task === "topic", members = voting || topic ? r.people : [r.people[r.step]];
    ctx.wait(topic ? "正在出题" : voting ? "大家正在独立作答" : ctx.name(members[0]) + "正在想下一句",
      story && !topic ? stop : null);
    const recovered = recover;
    const result = await invoke(ctx, task, members, recover);
    recover = false;
    const rows = result.answers || [];
    if (topic) {
      if (rows[0]) {
        r.question = rows[0].text;
        r.options = rows[0].options || [];
      } else r.warning = "即兴题目没有生成，已换用本地题目。";
      r.phase = "play";
    } else if (voting) {
      if (r.kind === "poll") {
        r.counts = result.counts || r.options.map(() => 0);
        const valid = r.counts.reduce((value,n) => value + n, 0);
        if (valid < r.people.length) r.warning = "有 " + (r.people.length - valid) + " 张票未收到，不计入结果。";
        if (pick !== undefined) r.counts[pick]++;
        r.phase = pick === undefined ? "play" : "sealed";
      } else {
        r.lines = [{ cid: "", text: r.options[r.pick] }, ...r.people.map((cid,i) => performanceOf(result, cid, i,
          rows[i] ? r.options[rows[i].choice] + " · " + rows[i].text : "未收到答案", recovered))];
        r.same = rows.filter(row => row?.choice === r.pick).length;
        r.phase = "sealed";
      }
    } else {
      const text = rows[0]?.text;
      if (!text) r.warning = "有回答未能取回，已跳过，没有再次请求。";
      r.lines.push(performanceOf(result, members[0], 0, text || "这轮跳过", recovered));
      r.step++;
      r.phase = r.step === r.people.length ? "done" : "next";
    }
    await saveRound(host, book, r);
    if (!available(ctx)) return;
    if (ctx.receiptOnly) return resume(ctx);
    if (!voting && !topic) await ctx.typing(r.lines.at(-1), story && !stopped && r.phase !== "done" ? stop : null, !recovered);
    if (!available(ctx)) return;
    if (!story || topic || r.phase === "done" || r.unknown || stopped) break;
    ctx.wait(ctx.name(r.people[r.step]) + "准备接下一句", stop);
    await new Promise(resolve => setTimeout(resolve, 460));
  } while (available(ctx) && !stopped);
  render(ctx);
}
