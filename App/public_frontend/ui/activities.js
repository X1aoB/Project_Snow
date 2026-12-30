import { h, icon, sheet, loadStyles, toast, ask, dayLabel, clock } from "/ui/dom.js";
import { empty, saveFile } from "/ui/parts.js";
import { active, ensureBook, session, writeBook } from "/modules/activity-journal.js";
import { action, back, landscape, lineNodes, nameOf, nearby, person, quiet, slot } from "/ui/activity-parts.js";
import { gameMessage } from "/ui/activity-chat.js";
import { openGames } from "/ui/activity-games.js";
import { openOuting } from "/ui/activity-outing.js";

const problem = {
  notebook_locked: "登录或接通 API 后才能记入手账。",
  history_busy: "当前标签页不能保存，回到使用中的标签页继续。",
  activity_changed: "进度已更新，请重新打开活动。", activity_busy: "等上一轮结束后再试。",
  activity_line: "请恢复本局开始时的线路、型号和推理强度，再继续。",
  subscription_busy: "电脑连接器还在处理上一条，请稍后再试。",
  subscription_not_connected: "请重新接通原来的 Codex 订阅线路，再继续这一局。",
  subscription_model_unavailable: "当前连接器没有本局使用的型号。请恢复原来的连接。",
  subscription_effort_unavailable: "当前连接器不支持本局使用的推理强度。请恢复原来的连接。",
  request_result_unavailable: "暂时没查到结果。稍后可以再查一次。",
  activity_private: "内容可能含个人信息，没有发送给模型。", history_storage_required: "没有保存成功，请检查浏览器存储空间。"
};

import { openEncounter } from "/ui/encounter.js";

export async function openActivities(host, options = {}) {
  if (!host.hasActivities()) return;
  if (!host.state.writerOwned || !host.state.storageAvailable) return toast("请在能保存聊天的标签页打开活动。");
  await Promise.all([loadStyles("/ui/activities.css"), loadStyles("/ui/panels.css")]);
  try { await ensureBook(host); }
  catch { return toast("暂时读不到活动手账，已保留原记录。请稍后重试。"); }
  const book = session(host);
  const off = [], onclose = () => { for (const dispose of off.splice(0)) dispose(); };
  const box = sheet({ title: "基地日常", className: "activity-sheet", onclose });
  const title = box.dialog.querySelector("h2");
  const isOpen = () => box.dialog.open;
  const ctx = {
    book, host, box, isOpen, problem, round: null, busy: false, name: id => host.characterById(id)?.display_name || "她",
    show(label, content, controls = []) {
      if (!isOpen() || !active(host, book)) return;
      window.projectSnowVoice?.stopReplay(box.body);
      title.textContent = label;
      box.body.replaceChildren(h("div.play-page", {}, content));
      box.body.scrollTop = 0;
      box.foot.replaceChildren(...controls.filter(Boolean));
      box.foot.hidden = !box.foot.childElementCount;
      host.bindAvatarImages(box.dialog);
    },
    wait(message, stop) {
      ctx.show(nameOf(ctx.round?.kind), [h("div.play-pending", { role: "status" }, h("div", {}, ctx.round.people.map(cid => person(ctx, cid))),
        h("b", {}, message), h("span", {}, h("i"), h("i"), h("i"))),
        quiet("可以关闭窗口。进度会保留，重新打开时可查看本轮结果。")],
        [stop ? h("button.btn.soft", { onclick: stop }, "停在这句") : h("button.btn.soft", { onclick: box.close }, "稍后查看")]);
    },
    go(params = {}) {
      if (!active(host, book) || !isOpen()) return;
      ctx.round = null;
      const scope = params.groupId ? "group:" + params.groupId : params.stage ? "face:" + host.state.selected
        : params.date ? "date:" + params.date : params.event ? "encounter" : "";
      const saved = book.value.rounds.find(r => r.id === params.resume || r.scope === scope ||
        (params.groupId && r.room?.id === params.groupId));
      if (saved) ctx.round = structuredClone(saved);
      if (params.entry) return card(ctx, params.entry);
      if (params.notebook) return notebook(ctx, params.notebook);
      if (params.games || params.groupId || /^(group|game|face):/.test(ctx.round?.scope)) {
        return openGames(ctx, params.groupId, params.kind, params.stage);
      }
      if (params.event || ctx.round?.kind === "encounter") return openEncounter(ctx, params.event);
      if (params.date || ctx.round) return openOuting(ctx, params);
      home(ctx);
    },
    async act(run) {
      if (ctx.busy || !isOpen()) return;
      if (!active(host, book) || !host.state.writerOwned) return box.close();
      ctx.busy = true;
      try { await run(); }
      catch (error) {
        if (!active(host, book) || !isOpen()) return;
        const id = ctx.round?.id;
        const found = book.value.rounds.some(item => item.id === id);
        ctx.go(found ? { resume: id } : {});
        toast(problem[error.message] || "这一步没有完成，已经保留可恢复的进度。");
      } finally { ctx.busy = false; }
    }
  };
  const check = () => { if (!active(host, book)) box.close(); };
  off.push(() => window.projectSnowVoice?.stopReplay(box.body));
  off.push(host.on("history-changed", check), host.on("account-changed", check), host.on("history-cleared", box.close));
  ctx.go(options);
}

function home(ctx) {
  const { host, book } = ctx, events = nearby(host, book.value), groups = host.groups()?.rows?.() || [];
  const pick = (label, array, on) => {
    const select = h("select", { "aria-label": label }, array.map(([id,name]) => h("option", { value:id }, name)));
    return h("div.play-pick", {}, select, action(ctx, label, () => on(select.value), "soft"));
  };
  const people = host.state.characters.map(c => [c.character_id, c.display_name]);
  people.sort(([a],[b]) => Number(b === host.state.selected) - Number(a === host.state.selected));
  ctx.show("基地日常", [
    book.value.rounds.length > 0 && h("section.play-block", {}, h("h3", {}, "继续上次"),
      book.value.rounds.map(item => h("button.play-row", { onclick: () => ctx.go({ resume: item.id }) },
        person(ctx, item.people[0]), h("span", {}, h("b", {}, nameOf(item.kind)), h("small", {}, item.place || item.people.map(ctx.name).join("、"))),
        item.pending && h("small", {}, "待查询"), icon("chev")))),
    h("section.play-block", {}, h("h3", {}, "此刻的偶遇", h("small", {}, host.periodNames[host.currentPeriod()])),
      events.length ? h("div.play-spots", {}, events.map(item => slot(ctx, item))) : quiet("暂时没有新的偶遇，等日程更新再来。")),
    h("section.play-block", {}, h("h3", {}, "约她出门"), pick("双人约会", people, date => ctx.go({ date }))),
    host.groups()?.memories && h("button.play-row", { onclick:()=>{ ctx.box.close(); host.groups().memories(); } }, icon("hist"), h("b",{},"小聚回忆"), icon("chev")),
    h("section.play-block", {}, h("h3", {}, "叫上大家"),
      action(ctx, "找人一起玩", () => ctx.go({games:true}), "soft"),
      groups.length > 0 && pick("在群里玩", groups.map(g => [g.id, g.name]), groupId => ctx.go({ groupId }))) ],
    [action(ctx, "活动手账", () => ctx.go({ notebook: "*" }), "soft"), action(ctx, "故事集", () => ctx.go({ notebook: "stories" }))]);
}

function notebook(ctx, filter) {
  const stories = filter === "stories", cid = stories || filter === "*" ? "" : filter;
  const rows = ctx.book.value.entries.filter(item => stories === (item.kind === "story") && (!cid || item.people.includes(cid)));
  const expanded = ctx.openShelf === filter;
  const visible = expanded ? rows : rows.slice(0, 3);
  ctx.show(stories ? "故事集" : cid ? "和" + ctx.name(cid) + "一起经历的事" : "活动手账",
    [quiet(stories ? "只在本机收录故事，不进入角色记忆。" : "仅存本机，最多保留最近 150 份手账和故事。角色只能回忆自己参加过的活动。"),
      rows.length ? h("div.play-shelf", {}, visible.map(item => h("button.play-row", { onclick: () => card(ctx, item, filter) },
        icon(stories ? "book" : item.place ? "pin" : "users"), h("span", {}, h("b", {}, item.title),
          h("small", {}, dayLabel(item.at) + " · " + item.people.map(ctx.name).join("、"))), icon("chev")))) :
        stories ? empty("book", "还没有故事", "一起接完故事，就可以在这里翻阅。") : empty("book", "这里还没有记录", "一起逛过、玩过的事会收在这里。"),
      rows.length > 3 && h("button.btn.soft", { "aria-expanded": String(expanded), onclick: () => {
        ctx.openShelf = expanded ? "" : filter;
        notebook(ctx, filter);
      } }, expanded ? "收起，只看最近 3 份" : "展开更早的" + (stories ? "故事" : "手账") + "（" + (rows.length - 3) + "）")], [back(ctx)]);
}

function card(ctx, item, filter) {
  const story = item.kind === "story";
  const forget = async () => {
    if (!await ask({ title: "移除这份" + (story ? "故事" : "手账") + "？", note: "会从所有参与者的活动记录中移除。原聊天与赴约记录会保留。", action: "移除", danger: true })) return;
    await writeBook(ctx.host, ctx.book, value => { value.entries = value.entries.filter(other => other.id !== item.id); });
    notebook(ctx, filter || (story ? "stories" : "*"));
  };
  ctx.show(story ? "故事集" : "活动手账", [h("article.play-page-card", {},
    h("small", {}, dayLabel(item.at), " · ", clock(item.at), " · ", nameOf(item.kind), item.simulated ? " · 本地模拟" : ""),
    item.place ? landscape(ctx, item.place, item.title, item.place) : h("h3", {}, item.title),
    h("p", {}, item.people.length ? item.people.map(ctx.name).join("、") + " 和我" : "我"),
    item.subtitle && quiet(item.subtitle),
    item.stops?.map(stop => h("section.play-leg", {},
      h("div.play-stop", {}, h("b", {}, stop.place), h("small", {}, clock(stop.at), " · ", stop.look),
        h("p", {}, stop.title), stop.question && quiet(stop.question)),
      stop.lines?.length > 0 && lineNodes(ctx, stop.lines))),
    item.lines.length ? lineNodes(ctx, item.lines) : null,
    !story && quiet(Object.keys(item.memories || {}).length ? "她能回忆这次见面或游戏。具体选项和私人回答留在本机。" : "仅供你在本机回看。")),
    h("button.link", { onclick: () => ctx.act(forget) }, icon("trash"), "移除记录")],
    [back(ctx, filter ? "返回列表" : "返回日常", filter ? { notebook: filter } : {}),
      story && action(ctx, "导出故事", () => saveFile(new Blob([[item.title, ...item.lines.map(line => line.text)].join("\n\n")],
        { type: "text/plain;charset=utf-8" }), "故事接龙.txt"))]);
  if (item.lines.length) window.projectSnowVoice?.replayButtons(ctx.box.body, item.lines.map(gameMessage).filter(Boolean));
}
