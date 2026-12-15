import { h, icon, toast } from "/ui/dom.js";
import { GAMES, topic, roll } from "/modules/activity-deck.js";
import { invoke, finish, previewAllowed } from "/modules/activity-turn.js";
import { saveRound } from "/modules/activity-journal.js";
import { abandon, action, available, back, checkPending, compose, guard, lineNodes, modePicker, nameOf, needsLine, newRound, person, quiet } from "/ui/activity-parts.js";

const choices = kind => ["poll", "match"].includes(kind);
const groupOf = (ctx, id) => ctx.host.groups()?.rows().find(row => row.id === id);
function membersOK(ctx) {
  const members = ctx.round.scope.startsWith("game:") ? ctx.host.state.characters.map(item => item.character_id)
    : groupOf(ctx, ctx.round.scope.slice(6))?.members;
  return ctx.round.people.every(cid => members?.includes(cid));
}
function grid(pick) {
  return h("div.play-grid", {}, Object.entries(GAMES).map(([kind,[label,note,symbol]], index) =>
    h("button.play-game", { dataset: { kind }, onclick: () => pick(kind) },
      h("span", {}, icon(symbol), h("small", {}, "0", index + 1)), h("b", {}, label), h("small", {}, note))));
}

export function gameLobby(ctx) {
  const groups = ctx.host.groups()?.rows() || [];
  const saved = id => ctx.book.value.rounds.find(item => item.scope === "group:" + id);
  const later = groups.filter(g => saved(g.id));
  const tables = ctx.book.value.rounds.filter(item => item.scope.startsWith("game:"));
  const choose = kind => {
    const savedTable = tables.find(item => item.kind === kind);
    if (savedTable) return ctx.go({ resume: savedTable.id });
    const list = groups.map(g => {
      const round = saved(g.id);
      return h("button.play-row", { onclick: () => ctx.go({ groupId:g.id, kind }) },
        person(ctx, g.members[0]), h("span", {}, h("b", {}, g.name), h("small", {},
          round ? "继续上次 · " + nameOf(round.kind) : g.members.map(ctx.name).join("、"))), icon("chev"));
    });
    ctx.group = { members: ctx.host.state.characters.map(item => item.character_id) };
    setup(ctx, kind, h("section.play-block", {},
      list.length > 0 && h("h3", {}, "也可以邀请已有群聊"), list,
      h("button.link", { onclick: () => {
        ctx.box.close();
        ctx.host.groups().composeGroup([], { game: kind });
      } }, icon("plus"), "新建群聊")));
  };
  ctx.show("群聊游戏", [
    ...tables.map(item => h("button.play-row", { onclick: () => ctx.go({ resume: item.id }) },
      icon("users"), h("span", {}, h("b", {}, "继续" + nameOf(item.kind)), h("small", {}, item.people.map(ctx.name).join("、"))), icon("chev"))),
    ...later.map(g => h("button.play-row", { onclick:() => ctx.go({ groupId:g.id }) },
      icon("users"), h("span", {}, h("b", {}, "继续" + nameOf(saved(g.id).kind)), h("small", {}, g.name)), icon("chev"))),
    grid(choose), quiet("选个玩法，直接邀请角色。关掉窗口后可以回来继续。")],
    [back(ctx), action(ctx, "故事集", () => ctx.go({ notebook:"stories" }))]);
}

export function openGames(ctx, groupId, game) {
  const group = groupOf(ctx, groupId);
  if (ctx.round) {
    if (!membersOK(ctx)) return ctx.show("群成员已变化", [quiet("这次的参与者已不在群里。可以结束这一局，重新选人。")], [abandon(ctx)]);
    return render(ctx);
  }
  if (!group) return ctx.go({});
  ctx.group = group;
  if (Object.hasOwn(GAMES, game)) return setup(ctx, game);
  ctx.show("群聊游戏", [h("p.play-caption", {}, icon("users"), group.name),
    grid(kind => setup(ctx, kind)),
    quiet("只邀请本群成员。开始前可以调整参与者和调用次数。")],
    [back(ctx), action(ctx, "活动手账", () => ctx.go({ notebook:"*" }))]);
}

function setup(ctx, kind, alternate = null, previous = null) {
  if (needsLine(ctx)) return;
  const { group, host } = ctx;
  const minimum = kind === "poll" || kind === "truth" ? 2 : 1;
  const invited = previous ? [...previous.people] : group.id ? group.members.slice(0, 3)
    : ctx.invite.filter(cid => group.members.includes(cid)).slice(0, 6);
  const r = ctx.round = newRound(ctx, kind, group.id ? "group:" + group.id : "game:" + kind, invited);
  if (previous && !previous.online && previewAllowed(host)) r.online = false;
  const prompt = h("div.play-question"), people = h("div.play-people");
  const request = action(ctx, "开始游戏", async () => {
    if (!membersOK(ctx)) throw Error("activity_changed");
    if (r.people.length < minimum) return toast("再选一位参与者。");
    if (r.improvise) {
      r.phase = "topic";
      await saveRound(host, ctx.book, r);
      return advance(ctx);
    }
    const text = question?.value.trim();
    if (text) r.question = text;
    if (custom && custom.some(field => field.value.trim())) {
      const values = custom.map(field => field.value.trim()).filter(Boolean);
      if (values.length < 2 || new Set(values).size !== values.length) return toast("请填写至少两个不同的选项。");
      r.options = values;
    }
    r.phase = "play";
    await saveRound(host, ctx.book, r);
    render(ctx);
  });
  const mode = modePicker(ctx, r, () => {
    const max = r.people.length + Number(Boolean(r.improvise));
    request.textContent = r.improvise ? "请模型出题" : "开始游戏";
    return r.online ? "本局最多调用 " + max + " 次 · " + r.model + (r.improvise ? "，含出题 1 次。" : "，每人最多 1 次。") : "本地模拟 · 本局不调用模型";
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
  for (const cid of new Set([...invited, ...group.members])) people.append(h("button", { dataset: { cid }, onclick: () => {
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
  next(start + Number(topic(kind, start).text === previous?.question));
  paint();
  const edit = h("details.play-custom", {}, h("summary", {}, "自己出题"), question, custom || null,
    previewAllowed(host) && kind === "truth" && quiet("本地模拟只回答小吉出的题。自拟题可以自己作答，角色会跳过。"));
  const source = h("div.play-block", {}, prompt, edit);
  const pick = () => { source.hidden = Boolean(r.improvise); };
  mode.node.addEventListener("click", pick);
  ctx.show(nameOf(kind), [h("section.play-block", {}, h("h3", {}, group.id ? "邀请成员" : "选人开局", count),
    !group.id && quiet("这是单独的一局，不会新建通讯器群聊。"), people, order,
    quiet(kind === "poll" ? "至少邀请两位，选票不署名，只统计总数。" : kind === "story" ? "你先写，角色按选中顺序接下去。" :
      kind === "truth" ? "至少邀请两位。小吉来出题，按邀请顺序轮流回答，随时可以跳过。" : "每个人只知道题目，揭晓前看不到别人的答案。")),
    source, mode.node, alternate], [back(ctx, "换个游戏", group.id ? { groupId: group.id } : { games:true }), request]);
}

function reveal(ctx) {
  const { round: r } = ctx;
  const votes = r.kind === "poll";
  const rows = votes ? r.options.map((label, i) => h("div.play-result", { style: { "--filled": 100 * r.counts[i] / (r.people.length + 1) + "%" } },
    h("b", {}, label), h("span", {}, r.counts[i] + " 票"))) : r.lines.map(({ cid, text }, i) =>
      h("div.play-reveal", { style: { "--index": i } }, cid ? person(ctx, cid) : icon("user"),
        h("div", {}, h("small", {}, cid ? ctx.name(cid) : "我"), h("b", {}, text))));
  const subtitle = votes ? r.options.map((label,i) => label + " " + r.counts[i] + " 票").join(" · ") :
    "有 " + r.same + " 位和你选得一样";
  return { node: h("div.play-tally", {}, h("h3", {}, votes ? "匿名计票" : subtitle), rows), subtitle };
}

async function save(ctx) {
  const { round: r } = ctx;
  const attendees = r.kind === "truth" || r.kind === "story" ? r.lines.filter(line => line.cid && !line.skipped).map(line => line.cid) : r.people;
  const entry = await finish(ctx, { title: r.question, subtitle: choices(r.kind) ? reveal(ctx).subtitle : "",
    lines: r.kind === "poll" ? [] : r.lines.filter(line => !line.skipped), people: attendees }, r.kind !== "truth");
  ctx.go({ entry });
}

function render(ctx) {
  const { round: r, host, book } = ctx;
  if (checkPending(ctx, recovering => advance(ctx, recovering))) return;
  const kind = r.kind, story = kind === "story", poll = kind === "poll", voting = choices(kind);
  const question = h("div.play-question", {}, h("small", {}, story ? "故事开头" : kind === "truth" ? "小吉 · 真心话" : "本轮题目"), h("b", {}, r.question));
  const info = [question];
  if (kind === "truth") {
    const status = r.phase === "done" ? (r.lines.some(line => !line.skipped)
      ? "这一圈答完啦。要把大家的回答留下来吗？" : "这题大家都跳过啦。换一题试试？")
      : r.phase === "play" ? "你先来，或者把题目传给" + ctx.name(r.people[0]) + "。"
      : r.phase === "next" ? "轮到" + ctx.name(r.people[r.step]) + "啦。" : "正在准备题目。";
    info.push(h("div.play-host", {}, h("b", {}, "小吉"), h("span", {}, status)),
      h("div.play-seats", { "aria-label":"回答顺序" }, r.people.map((cid, index) =>
        h("span", { "aria-current": String(r.phase === "next" && index === r.step) }, person(ctx, cid),
          ctx.name(cid), index < r.step && icon("check")))));
  }
  const foot = [abandon(ctx)];
  if (r.phase === "topic") {
    info.push(quiet("还未出题。"));
    foot.push(action(ctx, "继续出题", () => advance(ctx)));
  } else if (r.phase === "play") {
    if (voting) {
      info.push(quiet(poll ? "选完一起开票，任何人都看不到署名选票。" : "先选一项，她们会独立写下自己的答案。"),
        h("div.play-options", {}, r.options.map((text, index) => action(ctx, text, async () => {
          // The user's anonymous vote never leaves this closure or sits in durable progress.
          if (!poll) r.pick = index;
          if (r.counts) {
            r.counts[index]++;
            r.phase = "sealed";
            await saveRound(host, book, r);
            return render(ctx);
          }
          await advance(ctx, false, index);
        }, "soft"))));
    } else {
      const begin = async text => {
        if (text) r.lines.push({ cid: "", text });
        r.phase = "next";
        await saveRound(host, book, r);
        return advance(ctx);
      };
      info.push(compose(ctx, story ? "写下故事的下一句" : "写下你的回答（其他人也能看到）", begin, { button: story ? "交给她" : "回答" }));
      if (!story) foot.push(action(ctx, "跳过我的回答", () => begin("")));
    }
  } else if (r.phase === "sealed") {
    info.push(h("div.play-sealed", {}, r.people.map(cid => h("div", {}, person(ctx, cid), h("small", {}, ctx.name(cid)), icon("hide")))),
      quiet(poll ? "已封票，公布时只显示合计。" : "答案都写好了。"));
    foot.push(action(ctx, poll ? "公布票数" : "一起翻牌", async () => {
      r.phase = "done";
      await saveRound(host, book, r);
      render(ctx);
    }));
  } else {
    const done = r.phase === "done", name = r.people[r.step];
    if (done && voting) info.push(reveal(ctx).node);
    else info.push(lineNodes(ctx, r.lines));
    if (!done) {
      foot.push(action(ctx, story ? "继续接龙" : "问" + ctx.name(name), () => advance(ctx)));
      if (!story) info.push(action(ctx, "跳过这一位", async () => {
        r.lines.push({ cid: name, text: "跳过", skipped: true });
        r.step++;
        if (r.step === r.people.length) r.phase = "done";
        await saveRound(host, book, r);
        render(ctx);
      }, "soft"));
    }
    if (host.canRecordNotebook() && !done && kind === "truth" && r.lines.some(line => !line.skipped)) {
      info.push(action(ctx, "到这里，记入手账", () => save(ctx), "soft"));
    }
    if (done && kind === "truth" && !r.lines.some(line => !line.skipped)) {
      foot.push(action(ctx, "重新选题", async () => {
        await saveRound(host, book, r, { remove: true });
        ctx.group = r.scope.startsWith("group:") ? groupOf(ctx, r.scope.slice(6))
          : { members: host.state.characters.map(item => item.character_id) };
        if (!ctx.group || !membersOK(ctx)) return ctx.go({});
        setup(ctx, kind, null, r);
      }));
    } else if (done || story && r.lines.length > 1) {
      if (host.canRecordNotebook()) {
        foot.push(action(ctx, story ? "收入故事集" : "记入手账", () => save(ctx), done ? "primary" : "soft"));
      } else {
        foot.push(action(ctx, "结束本轮", async () => {
          await saveRound(host, book, r, { remove: true });
          ctx.go({});
        }, done ? "primary" : "soft"));
      }
    }
  }
  if (!host.canRecordNotebook()) info.push(quiet("登录或接通 API 后才能保存。本轮只在当前页面保留。"));
  if (r.warning) info.push(h("p.play-warn", {}, r.warning));
  info.push(quiet(r.online ? "已调用 " + r.calls + " 次" + (r.unknown ? " · 部分结果待核对" : "") : "本地模拟 · 无模型调用"));
  ctx.show(nameOf(kind), info, foot);
}

async function advance(ctx, recover = false, pick) {
  const { round:r, host, book } = ctx;
  const story = r.kind === "story", voting = choices(r.kind);
  let stopped = false;
  do {
    guard(ctx);
    if (!membersOK(ctx)) throw Error("activity_changed");
    const task = r.pending?.phase || (r.phase === "topic" ? "topic" : "react");
    const topic = task === "topic", members = voting || topic ? r.people : [r.people[r.step]];
    ctx.wait(topic ? "正在出题" : voting ? "大家正在独立作答" : ctx.name(members[0]) + "正在想下一句",
      story && !topic ? () => { stopped = true; } : null);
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
        r.lines = [{ cid: "", text: r.options[r.pick] }, ...r.people.map((cid,i) => ({ cid,
          text: rows[i] ? r.options[rows[i].choice] + " · " + rows[i].text : "未收到答案" }))];
        r.same = rows.filter(row => row?.choice === r.pick).length;
        r.phase = "sealed";
      }
    } else {
      const text = rows[0]?.text;
      if (!text) r.warning = "有回答未能取回，已跳过，没有再次请求。";
      r.lines.push({ cid: members[0], text: text || "这轮跳过", skipped: !text || text === "跳过" });
      r.step++;
      r.phase = r.step === r.people.length ? "done" : "next";
    }
    await saveRound(host, book, r);
    if (!available(ctx)) return;
    if (!story || topic || r.phase === "done" || r.unknown || stopped) break;
    ctx.show(nameOf(r.kind), [quiet(r.question), lineNodes(ctx, r.lines), quiet(ctx.name(r.people[r.step]) + "准备接下一句")],
      [h("button.btn.soft", { onclick: () => { stopped = true; } }, "停在这句")]);
    await new Promise(resolve => setTimeout(resolve, 760));
  } while (available(ctx) && !stopped);
  render(ctx);
}
