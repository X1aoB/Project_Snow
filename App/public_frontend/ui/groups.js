// 群聊：和单聊同一套气泡、头部和输入栏。请求、存储和协议在 modules/group-*.mjs，这里只管界面。
import { imageAttr } from "/modules/native-ios.mjs";
import { h, icon, iconMarkup, toast, menu, ask, sheet, loadStyles, fullTime, clock, dateLabel, dayLabel, ownDay, dayKey } from "/ui/dom.js";
import { reconcileMarkup } from "/modules/runtime.js";
import { typingDelay } from "/modules/reply-pace.mjs";
import { speechChoice, saveSpeechChoice } from "/modules/group-proactive.mjs";
import { GroupClient, witnessed } from "/modules/group-client.mjs";
import { capability, pending, uuid, newGroup } from "/modules/group-protocol.mjs";
import { drawGroupCard, inlineMentions, groupTags, expandEveryone, EVERYONE, messageText, searchGroups, transcript, unreadMessages } from "/modules/group-history.mjs";
import { mountGroupComposer } from "/ui/group-composer.js";

const $ = id => document.getElementById(id);
const PROBLEMS = {
  invalid_look: "有成员的装甲暂时不可用。请换回原装或刷新衣橱后再发。",
  gathering_closed: "小聚已结束，只能回看。", subject_generation_busy: "还有一轮没有说完，等一下再发。", history_busy: "另一个标签页正在使用，请在那边继续。", group_missing: "这个群已经不在了。",
  invalid_group_members: "至少要选两位。", invalid_group_mention: "她不在这次的人里面，换一位再 @。", invalid_request: "写点什么再发，最多 2,000 字。",
  group_day_changed: "刚刚过了零点，请再发一次。", proactive_messages_disabled: "主动说话已经关掉了。", credential_invalid: "线路断了，请重新接通。",
  request_too_large: "这一轮内容太长了，没有发出去。", group_chat_disabled: "群聊暂时没有开放，以前的记录还能看。", group_gathering_disabled: "小聚暂时没有开放。",
  membership_changed: "群成员变了，这一轮没有接上。", request_result_unavailable: "这一轮的结果已经找不回来了，没有重新生成。想继续就再发一条。",
  generation_validation: "这一轮没有人说上话，可能已经产生费用。", group_mention_unavailable: "点名的角色暂时无法发言，本轮没有产生费用。",
  group_speech_conflict: "另一台设备改过群聊设置，请核对后再选。",
  group_speech_full: "这个账号保存的群设置已达上限。", proactive_quiet: "现在是免打扰时段。",
  group_call_limit: "本轮最多点名 3 位，请分开问。这一轮没有产生费用。",
  group_members_unavailable: "她们暂时无法发言，这一轮没有产生费用。", history_storage_required: "浏览器没有存下来，请检查剩余空间。",
  summary_changed: "", summary_validation: "", request_id_conflict: "这一轮对不上了，已经停下。" };
const LINE_PROBLEMS = new Set(["credential_invalid", "provider_credential_rejected", "subscription_not_connected", "subscription_disconnected", "subscription_login_required"]);

export async function installGroups(host) {
  const client = new GroupClient(host), ui = host.ui(), { escapeHtml } = ui, cleanups = [];
  try { await client.ready; await loadStyles("/ui/groups.css"); } catch (error) { client.close(); throw error; }
  const feature = key => host.feature(key) === true, caps = () => capability(host.capability());
  const userName = () => ui.state.account?.account?.username || "分析员";
  const nameOf = id => ui.characterById(id)?.display_name || "她";
  const offline = () => ui.state.config?.offline_preview === true;
  function meetingPlaces(current = host.here()) {
    // A signed solo location can be somebody's private quarters. Only offer
    // public venues the server lists for movement, including in activity rooms.
    const venues = new Set(ui.movementCatalog().map(p => p.display_name)
      .filter(place => place && !/房间|宿舍|卧室|寝室|私宅/.test(place)));
    return [...new Set([...(venues.has(current) ? [current] : []), ...venues])];
  }
  // A roster acknowledgement lasts at most one local day in this writer's tab.
  // Background rounds may reuse it but must never pop a dialog or buy it themselves.
  const approvals = new Map();
  let asking = false;
  const simulatedReview = () => ui.state.config?.simulated_review === true && ui.state.config.local_connected === true &&
    ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  function chargeNotice(ids) {
    const simulated = offline() || ui.state.credential === ui.constants.LOCAL_DEMO_SESSION || simulatedReview();
    // Match the composer's available voices. Playback itself is paused while a dialog is open.
    const player = window.projectSnowVoice;
    const voice = !simulated && [...ids].some(id => player?.offered(id))
      ? (player.automatic() ? "已启用自动朗读，" : "启用自动朗读后，") + "合成语音还可能产生费用。" : "";
    return { simulated, voice };
  }
  function roster(group, participants) {
    const ids = participants || group.members;
    if (ids.length <= (participants ? 3 : 5)) return "";
    const review = simulatedReview();
    if (!review && (offline() || ui.state.credential === ui.constants.LOCAL_DEMO_SESSION)) return "";
    return JSON.stringify([ui.state.historyEpoch, ui.state.account?.session_id, host.day(), group.groupId,
      group.membershipRevision, Boolean(participants), review, [...ids].sort()]);
  }
  host.approvedRoster = (group, participants) => {
    const key = roster(group, participants);
    return !key || approvals.get(key) > Date.now();
  };
  async function confirmRoster(group, participants) {
    if (host.approvedRoster(group, participants)) return true;
    if (asking) return false;
    const key = roster(group, participants), count = (participants || group.members).length;
    asking = true;
    try {
      const { simulated, voice } = chargeNotice(participants || group.members);
      const ok = await ask({ title: (participants ? "多人小聚" : "大群聊天") + (simulated ? "额度提示" : "会消耗更多额度"),
        note: `已选 ${count} 位角色，超过 ${participants ? 3 : 5} 位。` +
          (simulated ? "当前为模拟线路，本次不计费。使用真实线路时，" : "") +
          (participants ? "小聚开场和后续对话" : "群聊、继续聊和已开启的主动发言") +
          "每轮都可能调用模型多次。" + voice + "今天在本页使用相同阵容不再提醒。",
        action:"继续", danger:true });
      if (!ok || !host.isWriter() || roster(group, participants) !== key) return false;
      for (const [old, until] of approvals) if (until <= Date.now()) approvals.delete(old);
      approvals.set(key, Date.now() + 86400000);
      return true;
    } finally { asking = false; }
  }
  const problem = code => offline() && code === "generation_validation" ? "这一轮模拟回复没有生成。" :
    PROBLEMS[code] ?? (host.errorText(code) || "这一轮没有完成，记录都还在。");
  let data = { groups: [], messages: [], records: [] }, byGroup = new Map(), selected = "", visible = false, gathering = null, stage = null, firstUnread = "", origin = "", focusBack = null, stopping = "";

  // ---------- 数据 ----------
  function accept(next) {
    data = next;
    byGroup = new Map(data.groups.map(group => [group.groupId, { group, messages: [], records: [] }]));
    for (const message of data.messages) byGroup.get(message.groupId)?.messages.push(message);
    for (const record of data.records) {
      const owner = byGroup.get(record.groupId);
      if (!owner) continue;
      owner.records.push(record);
      (owner.requests ||= new Map()).set(record.requestId, record);
    }
    for (const item of byGroup.values()) item.records.sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  }
  const local = () => ui.hasActivities?.() === true;
  const dedicated = group => local() && group?.createdFromGathering === true;
  const inChat = row => !local() || row.channel !== "in_person";
  const current = () => byGroup.get(selected) || null;
  const recordOf = message => byGroup.get(message.groupId)?.requests?.get(message.requestId);
  const chatOf = record => record?.snapshot?.envelope?.chat || null;
  const spoken = messages => messages.filter(message => message.contentBlocks.length);
  const attempt = async action => {
    try { return await action(); }
    catch (error) { toast(problem(error.message) || "没有成功，请再试一次。"); return undefined; }
  };
  const updateLocal = change => attempt(async () => { await client.store.updateLocal(selected, change); await client.refresh(); return true; });
  const plan = group => speechChoice(ui.state.account, group);
  const changeSpeech = async (group, changes) => Boolean(await attempt(async () => {
    const account = ui.state.account, epoch = ui.state.historyEpoch;
    const next = { ...plan(group), ...changes };
    if (next.enabled && !next.muted && !await confirmRoster(group)) return false;
    const setting = feature("proactive") ? await saveSpeechChoice(ui, group.groupId, next) : next;
    if (ui.state.account !== account || epoch !== ui.state.historyEpoch) throw Error("record_session_changed");
    await client.store.updateLocal(group.groupId, target => {
      target.muted = setting.muted;
      target.quiet = !setting.enabled;
      if (!account?.signed_in) {
        target.speechMinutes = setting.minutes;
        target.speechChanged = setting.changed_ms;
      }
    });
    await client.refresh();
    return true;
  }));
  // A pending receipt only owns the original conversation, not every
  // composer. An actual transfer still holds the shared network lock.
  const pendingChat = () => client.pendingChat(selected, gathering?.id);
  const working = () => Boolean(client.active || pendingChat());
  /** Only the first round of a new day can still choose how the day begins. */
  const dayOpen = item => Boolean(host.capability()?.day_continuity && item?.messages.length && item.group.siteDay !== host.day());
  const chooseDay = (groupId, decision) => client.store.updateLocal(groupId, group => { group.dayChoice = { day: host.day(), decision }; });

  // ---------- 骨架 ----------
  const title = h("button.active-character", { onclick: () => toggleInfo() });
  const games = () => {
    const group = current()?.group;
    if (group && !working()) void ui.openActivities({ groupId: group.groupId });
    else toast("等这一轮说完再开始游戏。");
  };
  const gameButton = h("button.btn.soft.start-games", { onclick: games, "aria-label": "一起玩", title: "在本群一起玩" }, icon("play"), h("span", {}, "一起玩"));
  const meetButton = h("button.btn.soft.start-gathering", { onclick: () => void invite() }, icon("pin"), "发起小聚");
  const memoryButton = h("button.btn.soft", { onclick: () => memories() }, icon("hist"), "小聚回忆");
  const actions = h("nav.group-activities", {"aria-label":"群聊活动"}, gameButton, meetButton, memoryButton);
  const header = h("header.chat-header", {},
    h("button.ib.back", { "aria-label": "回到消息列表", onclick: () => ui.go("list") }, icon("back")), title,
    h("div.chat-controls", {}, h("button.ib.group-people", { "aria-label": "群资料", title: "群资料", onclick: () => toggleInfo() }, icon("users")),
      h("button.ib", { "aria-label": "更多", title: "更多", "aria-haspopup": "menu", onclick: event => moreMenu(event.currentTarget) }, icon("more"))));
  const timeline = h("section.timeline", { tabIndex: 0, "aria-label": "群聊记录" });
  const newer = h("button.new-replies", { hidden: true, onclick: () => { timeline.scrollTop = timeline.scrollHeight; newer.hidden = true; } }, icon("down"), "有新回复");
  const stopButton = h("button.btn.sm.danger", { onclick: () => void stopRound() }, icon("stop", true), "停止本轮"), roundText = h("span");
  const skipButton = h("button.btn.sm", { hidden: true, type: "button", onclick: revealReady }, "看已收到的消息");
  const round = h("div.round", { role: "status", hidden: true }, roundText, skipButton, stopButton);
  const announcer = h("p.sr-only", { role: "status", "aria-live": "polite", "aria-atomic": "true" });
  const surface = h("section.group-surface", { "aria-label": "群聊", hidden: true }, header, h("div.timeline-wrap", {}, timeline, newer), round, actions);
  const draftWrites = new WeakMap();
  const composer = mountGroupComposer(ui, { feature, nameOf,
    photoScope: () => {
      const group = current()?.group;
      if (!visible || !group || gathering?.replay) return null;
      const members = gathering?.participants || group.members;
      return {stamp:[openSequence,selected,group.epoch,group.membershipRevision,gathering?.id,...members],
        label:(gathering ? "小聚 · " : "群聊 · ") + members.map(nameOf).join("、")};
    },
    send: (blocks, selection, trigger) => send(blocks, selection, trigger),
    edited: (id, channel) => {
      // Editing again, even to identical text, starts a different draft.
      if (submitting(id, channel)) inFlight.draft = null;
    },
    save: (groupId, channel, draft) => {
      if (!host.isWriter() || submitting(groupId, channel)) return;
      const group = byGroup.get(groupId)?.group;
      if (group) (group.drafts ||= {})[channel] = draft;
      // Only the outcome for the current draft can gate a background handoff.
      draftWrites.set(draft, client.store.saveDraft(groupId, channel, draft).then(() => true, () => false));
    } });
  composer.form.hidden = true;
  $("text-surface").after(surface);
  $("composer").after(composer.form, announcer);
  cleanups.push(() => { composer.destroy(); surface.remove(); composer.form.remove(); announcer.remove(); });

  // ---------- 一行一行的消息 ----------
  const stickers = new Map();
  function stickerMarkup(block) {
    const known = ui.state.stickerCatalog.get(block.asset_id) || ui.state.favoriteStickers.get(block.asset_id) || stickers.get(block.asset_id);
    const src = known?.thumbnail_src || known?.display_src || known?.src, label = escapeHtml(block.caption || "表情");
    if (src && src.startsWith("/")) return `<div class="content-sticker"><img ${imageAttr}="${escapeHtml(src)}" alt="${label}" loading="lazy" decoding="async" /></div>`;
    if (!stickers.has(block.asset_id) && /^[A-Za-z0-9][A-Za-z0-9_-]{5,63}$/.test(block.asset_id)) {
      stickers.set(block.asset_id, null);
      void ui.api(`/stickers?${new URLSearchParams({ q: block.asset_id, limit: "60" })}`, { headers: {} })
        .then(reply => { stickers.set(block.asset_id, reply.stickers?.find(item => item.asset_id === block.asset_id) || null); if (stickers.get(block.asset_id)) render(); }, () => {});
    }
    return `<div class="content-message">〔${label}〕</div>`;
  }
  function blocksMarkup(message) {
    const ids = message.role === "user" ? chatOf(recordOf(message))?.mentions || [] : [];
    const tags = message.contentBlocks.map(block => ids.length > 1 ? groupTags(block.text, ids, nameOf) : inlineMentions(block.text, ids, nameOf));
    const named = new Set(tags.flat().map(tag => tag.id));
    const at = message.role === "user" && !named.has(EVERYONE) ? ids.filter(id=>!named.has(id)).map(id => `<span class="at">@${escapeHtml(nameOf(id))}</span> `).join("") : "";
    let first = true;
    const parts = message.contentBlocks.map((block, index) => {
      if (block.type === "sticker") return stickerMarkup(block);
      const lead = first ? at : "";
      first = false;
      let text = "", from = 0;
      for (const tag of tags[index]) {
        text += escapeHtml(block.text.slice(from, tag.start)) + '<span class="at">' + escapeHtml(block.text.slice(tag.start, tag.end)) + '</span>';
        from = tag.end;
      }
      text += escapeHtml((block.text || "").slice(from));
      return `<div class="content-${block.type === "action" ? "action" : block.type === "speech" ? "speech" : "message"}">${lead}${text}</div>`;
    });
    if (first && at) parts.unshift(`<div class="content-message">${at}</div>`);
    return parts.join("");
  }
  function messageMarkup(message, group, earlier) {
    const user = message.role === "user", id = message.characterId, gone = !user && !group.members.includes(id), usage = user ? null : recordOf(message);
    const quote = message.quote ? `<blockquote class="quoted-line"><b>${escapeHtml(message.quote.character_id ? nameOf(message.quote.character_id) : "我")}</b>${escapeHtml(message.quote.text)}</blockquote>` : "";
    const voice = !user && !message.presenting && message.replyAs === "voice" ? window.projectSnowVoice?.note(message) : "";
    const calls = ui.state.featurePreferences?.usagePreferences?.showUsage === true && usage?.usage?.provider_calls && message.utteranceIndex === 0 ? `这一轮 ${usage.usage.provider_calls} 次调用` : "";
    return `<article class="message ${user ? "user" : "assistant"}${earlier ? " earlier-day" : ""}" data-message-id="${escapeHtml(message.id)}"${user ? "" : ` data-snow-character="${escapeHtml(id)}"`}><div class="message-avatar">${user ? ui.analystAvatarMarkup() : `<button type="button" data-member="${escapeHtml(id)}" aria-label="${escapeHtml(nameOf(id))}：更多">${ui.avatarMarkup(ui.characterById(id))}</button>`}</div><div class="message-body">${user ? "" : `<span class="who-said">${escapeHtml(nameOf(id))}${gone ? "（已离开）" : ""}</span>`}${quote}<div class="message-content-stack${voice ? " voice" : ""}">${voice || blocksMarkup(message)}</div>${user || message.presenting ? "" : window.projectSnowVoice?.bar(message) || ""}${calls ? `<div class="message-foot">${calls}</div>` : ""}</div>${user || message.presenting ? "" : window.projectSnowVoice?.button(message) || ""}<button type="button" class="ib message-do" ${message.presenting ? "hidden" : ""} data-message-menu="${escapeHtml(message.id)}" aria-label="${user ? "我" : escapeHtml(nameOf(id))}的这条消息：更多操作" aria-haspopup="menu">${iconMarkup("more")}</button></article>`;
  }
  function dayMarkup(item) {
    const places = new Map();
    for (const id of item.group.members) { const place = ui.presenceOf(id).location; if (place) places.set(place, [...(places.get(place) || []), nameOf(id)]); }
    const where = [...places].slice(0, 4).map(([place, names]) => `${names.slice(0, 3).join("、")}${names.length > 3 ? "她们" : ""}在${place}`).join("，"), choice = host.dayDecision(item.group);
    const pick = dayOpen(item) && !working() ? `<span class="seg" role="radiogroup" aria-label="新的一天怎么聊">${[["start_today", "从今天开始"], ["continue_previous", "接着上次聊"]].map(([key, label]) =>
      `<button type="button" role="radio" data-day="${key}" aria-checked="${key === choice}">${label}</button>`).join("")}</span>` : "";
    return `<section class="day-card slim" data-ui-key="day-card" aria-label="新的一天"><div><h3>新的一天 · ${escapeHtml(dateLabel(host.day(), { weekday: true }))}</h3>${where ? `<p>${escapeHtml(where)}。</p>` : ""}</div>${pick}</section>`;
  }
  // A retry is a new request. A receipt lookup keeps the original snapshot.
  function retryBlock(record) {
    const group = current()?.group, chat = chatOf(record);
    if (!chat || !group || group.groupId !== record.groupId || group.epoch !== record.groupEpoch ||
        group.membershipRevision !== record.membershipRevision) return "membership_changed";
    if (chat.gathering_id !== gathering?.id || gathering && (gathering.replay ||
        chat.participants?.length !== gathering.participants.length ||
        !chat.participants?.every(id => gathering.participants.includes(id)))) return "gathering_closed";
    if (record.imageAttached) return "image_pick_required";
    return "";
  }
  const keptNotice = record => client.retainedFailure?.(record) ? "本轮未完成，已保留记录。上次可能已计费，未重新发送。" : "";
  // Only the player's lookup can open this prompt. Closing a meeting must
  // leave its receipt accessible without restarting it or sending an opener.
  function recoverRound(requestId, memoryOpen) {
    const item = current(), epoch = ui.state.historyEpoch, session = ui.state.account?.session_id;
    if (!memoryOpen && !item?.requests?.has(requestId)) return;
    const scope = memoryOpen || roundScope(item.group);
    return attempt(() => client.recover(requestId, {
      current: () => !ui.state.changingAccount && epoch === ui.state.historyEpoch &&
        session === ui.state.account?.session_id && scope(),
      confirmFailure: () => ask({
        title: "已查到本轮失败记录",
        note: "上次可能已计费，请以服务商账单为准。确认后会保留记录，不会重发。另发新消息需手动发送，可能产生新的费用。",
        action: "保留本轮记录，另发新消息", cancel: "暂不处理", danger: true,
      }),
    }));
  }
  function troubleMarkup(record) {
    if (!record || record.imported) return "";
    const box = (text, ...fixes) => `<div class="trouble round-trouble" data-ui-key="round:${escapeHtml(record.requestId)}"><span>${escapeHtml(text)}</span>${fixes.length ? `<span class="fix">${fixes.join("")}</span>` : ""}</div>`;
    const act = (kind, label, primary = false) => `<button type="button" class="btn sm${primary ? " primary" : ""}" data-round="${kind}" data-request="${escapeHtml(record.requestId)}">${label}</button>`;
    if (pending(record)) {
      if (client.active?.record.requestId === record.requestId) return "";
      const label = record.operation === "summary" ? "群聊前情" : chatOf(record)?.gathering_id ? "小聚" : "上一轮";
      const note = offline() ? "的模拟结果还没有取回。" : "的结果还没有确认，可能已经产生费用。";
      return box(label + note, ...(client.active || !host.isWriter() ? [] : [act("recover", "看看结果", true)]));
    }
    if (record.stopped) return `<div class="message-time" data-ui-key="round:${escapeHtml(record.requestId)}">这一轮停下了</div>`;
    if (record.operation !== "chat" || record.phase === "committed" && !record.errorCode) return "";
    if (keptNotice(record)) return box(keptNotice(record));
    if (record.phase === "expired" || record.phase === "committed") return problem(record.errorCode) ? box(problem(record.errorCode)) : "";
    const reason = retryBlock(record);
    if (reason) return box(problem(reason));
    return box(problem(record.errorCode), ...(LINE_PROBLEMS.has(record.errorCode) ? [act("connect", "重新接通", true)] : []), act("again", "再发一次"));
  }
  function resultMarkup(item, last) {
    // An earlier summary or stopped meeting can be unresolved even after
    // later chat messages have committed. Never turn a lookup into a retry.
    return item.records.filter(row => pending(row) && row !== last).map(troubleMarkup).join("") + troubleMarkup(last);
  }
  function roomNotes(group) {
    const type = dedicated(group) ? "meeting" : "group";
    return (ui.activityBook()?.entries || []).filter(entry => entry.room?.type === type
      && entry.room.id === group.groupId && (type === "meeting" || entry.room.revision === group.membershipRevision
        && entry.room.members.length === group.members.length && entry.room.members.every(id => group.members.includes(id))));
  }
  function timelineMarkup(item, notes) {
    const last = item.records.filter(record => record.operation === "chat").at(-1), active = client.active?.record;
    const today = host.day(), fresh = host.dayDecision(item.group) === "start_today" || item.group.segmentStartDay === today, parts = [];
    let day = "", shown = "", previous = 0, scene = "";
    const markNotes = until => {
      while (notes.length && notes.at(-1).at <= until) {
        const entry = notes.pop(), key = escapeHtml(entry.id);
        parts.push(`<div class="day-mark" data-ui-key="activity:${key}"><button type="button" class="chip" data-play-note="${key}">${escapeHtml(clock(entry.at))} · ${entry.kind === "story" ? "故事接龙" : "活动手账"} · 回看</button></div>`);
      }
    };
    for (const message of spoken(item.messages)) {
      const at = Date.parse(message.createdAt), key = dayKey(at), own = ownDay(at), chat = chatOf(recordOf(message)), place = message.channel === "in_person" ? chat?.gathering_id || "gathering" : "";
      markNotes(at);
      if (key === today && day && day !== today) { parts.push(dayMarkup(item)); shown = own; previous = 0; }
      if (own !== shown) { parts.push(`<div class="day-mark" data-ui-key="day:${own}">${escapeHtml(own === ownDay() ? "今天" : dayLabel(at, { weekday: true }))}</div>`); previous = 0; }
      if (place !== scene) parts.push(`<div class="day-mark" data-ui-key="scene:${escapeHtml(message.id)}">${place ? `小聚${chat?.location ? ` · ${escapeHtml(chat.location)}` : ""}` : "回到群聊"}</div>`);
      if (message.id === firstUnread) parts.push('<div class="unread-mark" data-ui-key="unread">下面是新消息</div>');
      day = key;
      shown = own;
      scene = place;
      if (at - previous > 5 * 60000) parts.push(`<div class="message-time" data-ui-key="time:${escapeHtml(message.id)}">${escapeHtml(clock(at))}</div>`);
      previous = at;
      if (message.role === "user" && recordOf(message)?.imageAttached)
        parts.push(`<div class="message-time" data-ui-key="photo:${escapeHtml(message.id)}">本轮附图 · 未保留原图</div>`);
      parts.push(messageMarkup(message, item.group, fresh && key < today));
      if (message.role === "user") {
        const record = recordOf(message);
        if (record !== last && keptNotice(record)) parts.push(troubleMarkup(record));
      }
    }
    markNotes(Infinity);
    if (day && day < today) parts.push(dayMarkup(item));
    parts.push(resultMarkup(item, last));
    const waiting = concealed.values().next().value;
    if (waiting) parts.push(typingMarkup(waiting.record, item, waiting.utterance.character_id));
    else if (active?.groupId === selected && active.operation === "chat") parts.push(typingMarkup(active, item));
    else if (feature("continue_chat") && caps().text && last && !working() && day === today && !scene) parts.push('<button type="button" class="chip go-on" data-ui-key="go-on" data-round="continue">让她们接着聊</button>');
    return parts.join("");
  }
  function typingMarkup(record, item, typing = "") {
    const said = new Set(item.messages.filter(message => message.requestId === record.requestId && message.role === "character").map(message => message.characterId));
    const next = typing || (chatOf(record)?.mentions || []).find(id => !said.has(id));
    const voice = next ? record.voiceMembers?.includes(next) : record.voiceMembers?.length;
    return `<span class="typing-indicator" data-ui-key="typing"${next ? ` data-snow-character="${escapeHtml(next)}"` : ""}>${next ? ui.avatarMarkup(ui.characterById(next)) : ""}<span class="typing-dots" aria-hidden="true"><i></i><i></i><i></i></span><span class="${voice ? "speaking-status" : "sr-only"}">${next ? escapeHtml(nameOf(next)) : "有人"}${voice ? "正在说话中…" : "正在输入"}</span></span>`;
  }
  function emptyMarkup(group) {
    return `<div class="greet"><span class="fan sm" aria-hidden="true">${group.members.slice(0, 3).map(id => ui.polaroidMarkup(ui.characterById(id))).join("")}</span><p>${escapeHtml(group.members.slice(0, 3).map(nameOf).join("、"))}${group.members.length > 3 ? "她们" : ""}都在。说点什么吧，想找谁就 @ 谁。</p></div>`;
  }

  // Presentation never blocks the stream, persistence or the next speaker.
  // A fast/replayed response can contain several committed lines in one packet.
  const concealed = new Map();
  let revealTimer = 0;
  function resetPacing() {
    clearTimeout(revealTimer);
    revealTimer = 0;
    concealed.clear();
  }
  function revealReady() {
    if (!concealed.size) return;
    resetPacing();
    render();
    host.listChanged();
    void readVisible();
  }
  function scheduleBubble() {
    const pending = concealed.values().next().value;
    if (revealTimer || !pending) return;
    const { record, utterance, shown } = pending;
    const ms = utterance.content_blocks[shown].type === "voice" ? 140 : typingDelay(utterance.content_blocks[shown], record.requestId, utterance.utterance_index + shown);
    revealTimer = setTimeout(() => {
      revealTimer = 0;
      if (!visible || document.hidden || gathering || location.hash !== "#chat" || selected !== record.groupId) return revealReady();
      const block = utterance.content_blocks[pending.shown++];
      if (pending.shown >= utterance.content_blocks.length) concealed.delete(pending.id);
      announcer.textContent = nameOf(utterance.character_id) + "：" + (block.text || block.caption || "表情");
      render();
      host.listChanged();
      void readVisible();
      scheduleBubble();
    }, ms);
  }
  // An explicit voice request belongs to the committed reply, even if the
  // reader has changed rooms. Do not play it here or buy anything on recovery.
  function prepareReply({ record, utterance, live }) {
    if (!live || !host.isWriter() || ui.state.changingAccount || client.closed ||
        chatOf(record)?.communication_channel !== "text" || !utterance.voice_proof ||
        !record.voiceMembers?.includes(utterance.character_id)) return;
    window.projectSnowVoice?.arrived({ id:record.requestId + ":" + utterance.utterance_index,
      groupId:record.groupId, role:"character", requestId:record.requestId, characterId:utterance.character_id,
      contentBlocks:utterance.content_blocks, voiceProof:utterance.voice_proof, utteranceIndex:utterance.utterance_index });
  }
  function pace({ record, utterance }) {
    if (document.hidden || location.hash !== "#chat" || !utterance.content_blocks.length) return;
    const id = record.requestId + ":" + utterance.utterance_index;
    if (record.voiceMembers?.includes(utterance.character_id) && utterance.voice_proof) {
      utterance = { ...utterance, content_blocks: [{ type: "voice", text: "语音消息" }] };
    }
    if (!concealed.has(id)) concealed.set(id, { id, record, utterance, shown: 0 });
    scheduleBubble();
  }
  function visibleChat(messages) {
    return messages.flatMap(message => {
      if (!inChat(message)) return [];
      const pending = concealed.get(message.id);
      if (!pending) return [message];
      return pending.shown ? [{ ...message, contentBlocks: message.contentBlocks.slice(0, pending.shown), presenting: true }] : [];
    });
  }

  // ---------- 画出来 ----------
  const nearEnd = () => timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 72;
  // The keyboard and a growing input take height away. Keep the last line in sight.
  let atEnd = true;
  timeline.addEventListener("scroll", () => { atEnd = nearEnd(); }, { passive: true });
  const timelineResize = new ResizeObserver(() => { if (visible && !gathering && atEnd) timeline.scrollTop = timeline.scrollHeight; });
  timelineResize.observe(timeline);
  cleanups.push(() => timelineResize.disconnect());
  let shownId = "", seen = new Set();
  function render({ end = false } = {}) {
    if (!visible) return;
    let item = current();
    if (!item) return void leave();
    const { group } = item, active = client.active?.record;
    const mine = active?.groupId === selected && active.operation === "chat" &&
      (chatOf(active)?.gathering_id || null) === (gathering?.id || null);
    renderRound(item, mine ? active : null);
    composer.update({ locked: !host.isWriter() || stage?.presenting() || working() || !!inFlight || !!queued || !(gathering ? caps().gathering : caps().text),
      interruptible: !stage?.presenting() && mine && canInterrupt(), ready: ui.configured() });
    if (gathering) return stage?.refresh(item, mine, pendingChat());
    if (dedicated(group)) return void leave();
    item = { ...item, messages:visibleChat(item.messages),
      records:item.records.filter(r => !local() || chatOf(r)?.communication_channel !== "in_person") };
    gameButton.hidden = !local();
    memoryButton.hidden = !local() || !(data.messages.some(m => !inChat(m)) ||
      data.records.some(row => pending(row) && chatOf(row)?.gathering_id));
    actions.hidden = !local() && !caps().gathering;
    gameButton.disabled = working();
    meetButton.hidden = !caps().gathering;
    meetButton.disabled = working();
    reconcileMarkup(title, `<span class="trio">${group.members.slice(0, 3).map(id => ui.avatarMarkup(ui.characterById(id), { priority: true })).join("")}</span><span class="who"><b>${escapeHtml(group.title)}</b><small>${group.topic ? `话题：${escapeHtml(group.topic)} · ` : ""}${group.members.length} 位成员</small></span>`);
    title.setAttribute("aria-label", `${group.title}，打开群资料`);
    const changed = shownId !== selected, follow = end || changed || nearEnd(), ids = spoken(item.messages).map(message => message.id);
    const arrived = changed ? [] : ids.filter(id => !seen.has(id));
    const notes = roomNotes(group);
    if (!timeline.querySelector(".play-chat-feed")) reconcileMarkup(timeline, ids.length || notes.length ? timelineMarkup(item, notes) : `${emptyMarkup(group)}${resultMarkup(item, item.records.at(-1))}${mine ? typingMarkup(active, item) : ""}`);
    ui.bindAvatarImages(surface);
    if (!document.hidden) for (const id of arrived) timeline.querySelector(`[data-message-id="${CSS.escape(id)}"]`)?.classList.add("is-new");
    shownId = selected;
    seen = new Set(ids);
    if (follow) { timeline.scrollTop = timeline.scrollHeight; newer.hidden = true; }
    else if (arrived.some(id => item.messages.find(message => message.id === id)?.role === "character")) newer.hidden = false;
  }
  function renderRound(item, active) {
    const count = active ? item.messages.filter(message => message.requestId === active.requestId && message.role === "character").length : 0;
    round.hidden = (!active && !concealed.size) || Boolean(gathering);
    skipButton.hidden = !concealed.size;
    roundText.textContent = concealed.size ? nameOf(concealed.values().next().value.utterance.character_id) + "正在输入…" : stopping ? "正在停下……" : count ? `这一轮已有 ${count} 位回复` : client.active?.recovery ? "正在确认上一轮的结果……" : "她们看到了，正在想怎么回……";
    stopButton.hidden = active?.snapshot?.envelope.protocol !== "public-group-chat-v2";
    stopButton.disabled = Boolean(stopping) || !host.isWriter();
  }
  timeline.addEventListener("scroll", () => { if (nearEnd()) newer.hidden = true; }, { passive: true });
  timeline.addEventListener("click", event => {
    if (composer.form.dataset.play) return;
    const target = event.target.closest("button"), { messageMenu: messageId, member, day, round: kind, request, hear } = target?.dataset || {};
    if (target?.dataset.playNote) {
      const entry = roomNotes(current().group).find(note => note.id === target.dataset.playNote);
      if (entry) void ui.openActivities({ entry });
    } else if (target?.dataset.transcript) void window.projectSnowVoice?.transcript(current()?.messages.find(item => item.id === target.dataset.transcript));
    else if (target?.dataset.selectVoice) void window.projectSnowVoice?.choose(target.dataset.selectVoice);
    else if (messageId) messageMenu(target, messageId);
    else if (hear) window.projectSnowVoice?.toggle(current()?.messages.find(item => item.id === target.closest("[data-message-id]").dataset.messageId));
    else if (member) memberMenu(target, member);
    else if (day) void attempt(async () => { await chooseDay(selected, day); await client.refresh(); });
    else if (kind === "recover") void recoverRound(request);
    else if (kind === "connect") void ui.openConnect();
    else if (kind === "continue") void send([], {}, "continue");
    else if (kind === "again") void sendAgain(request);
  });

  // ---------- 说话 ----------
  let inFlight = null, queued = null;
  function submitting(id, channel) {
    const draft = inFlight?.draft;
    return draft && draft.id === id && draft.channel === channel;
  }
  function canInterrupt() {
    const record = client.active?.record;
    return !stopping && !queued && host.isWriter() && inFlight?.current() && record?.groupId === selected &&
      chatOf(record)?.turn_style === "natural" && !client.active?.recovery;
  }
  function roundScope(group) {
    const seq = openSequence, room = gathering, epoch = ui.state.historyEpoch, session = ui.state.account?.session_id;
    return () => visible && seq === openSequence && room === gathering && selected === group.groupId &&
      epoch === ui.state.historyEpoch && session === ui.state.account?.session_id && !ui.state.changingAccount &&
      current()?.group.epoch === group.epoch && current().group.membershipRevision === group.membershipRevision;
  }
  async function send(blocks, selection, trigger = "user") {
    if (!ui.configured()) return void ui.openConnect();
    const group = current()?.group;
    if (!group || stage?.presenting() || queued || composer.form.dataset.play || gathering?.replay || dedicated(group) && !gathering) return;
    if (!host.approvedRoster(group, gathering?.participants)) {
      const room = gathering, stamp = composer.stamp();
      if (!await confirmRoster(group, room?.participants) || room !== gathering || stamp !== composer.stamp() ||
          !visible || current()?.group.groupId !== group.groupId || !ui.configured()) return;
    }
    let picture=null;
    if (selection.attachment) {
      const current = roundScope(group), stamp = composer.stamp();
      picture = await selection.attachment.approve();
      if (!picture || !picture.valid() || !current() || !host.isWriter() || stamp !== composer.stamp() ||
          !ui.configured() || stage?.presenting() || queued) return;
    }
    revealReady();
    if (gathering && trigger === "user") window.projectSnowVoice?.prime();
    let followUp = null;
    if (working() || inFlight) {
      if (!canInterrupt() || trigger !== "user") return;
      const stamp = composer.stamp(), before = inFlight, record = client.active.record;
      queued = { groupId:group.groupId, requestId:record.requestId, stamp };
      stopping = record.requestId;
      composer.flush();
      render();
      try {
        const stopped = await client.stop(record.requestId, {forFollowUp:true});
        const final = await before.work;
        const current = () => before.current() && host.isWriter() && ui.configured() && stamp === composer.stamp() &&
          !stage?.presenting() && !composer.form.dataset.play && client.store.fence === record.writerFence;
        // A stop may be acknowledged while the original stream is still settling.
        const confirmed = stopped?.alreadyCommitted ? final?.disposition === "complete" :
          stopped?.request_id === record.requestId && stopped.disposition === final?.disposition;
        if (!confirmed || final?.request_id !== record.requestId || final.in_progress ||
            !["complete", "stopped"].includes(final.disposition) || working() || !current() || queued?.requestId!==record.requestId) {
          if (visible && selected===group.groupId) toast("已保留草稿，请确认后再发。");
          return;
        }
        followUp = {record, current, stopped: final.disposition === "stopped"};
      } catch { toast("上一轮还未核对完成，已保留草稿。"); return; }
      finally { queued = null; stopping = ""; render(); }
    }
    // Queue the last edit before begin(). Pause or leave must not re-save
    // this submission while IndexedDB is committing the user message.
    if (selection.fromComposer) composer.flushPending();
    const draft = selection.fromComposer ? { id:group.groupId, channel:gathering ? "in_person" : "text" } : null;
    const round = inFlight = { stamp:composer.stamp(), current:roundScope(group), draft };
    try {
      const mentions = selection.everyone && !gathering
        ? expandEveryone(blocks.flatMap(block => groupTags(block.text, group.members, nameOf)), group.members, selection.quote?.character_id, group.nextRoundSeq)
        : selection.mentions || [];
      if (local() && mentions.length > 3 && (!selection.everyone ||
          new Set(blocks.flatMap(block => groupTags(block.text, group.members, nameOf))
            .filter(tag => group.members.includes(tag.id)).map(tag => tag.id)).size > 3)) return toast(PROBLEMS.group_call_limit);
      round.work = attempt(() => client.send(group.groupId, { blocks, picture, ownsDraft:() => !!round.draft, revision:group.membershipRevision, mentions: local() ? mentions.slice(0,3) : mentions,
        opening: selection.opening, voiceMembers: selection.voiceMembers,
        quote: selection.quote || null, gathering, topic: selection.result || (selection.opening ? "小聚开场，和刚到的大家打声招呼" : gathering ? "" : group.topic || ""), trigger }, followUp));
      return await round.work;
    } finally { if (inFlight === round) inFlight = null; render(); }
  }
  async function sendAgain(requestId) {
    const item = current(), record = item?.requests?.get(requestId), chat = chatOf(record);
    const epoch = ui.state.historyEpoch;
    if (!chat || retryBlock(record) || !await ask({ title: "再发一次？", note: offline() ? "将在本机重新模拟这一轮。" : "上一次可能已经产生费用，再发会再算一次。", action: "再发一次" })) return;
    if (epoch !== ui.state.historyEpoch || !visible || retryBlock(record) ||
        current()?.requests?.get(requestId)?.phase !== "failed") return;
    const scope = gathering?.participants || item.group.members;
    await send(chat.content_blocks, { result: chat.trigger === "continue" && chat.topic?.startsWith("刚结束") ? chat.topic : "",
      opening:chat.trigger === "continue" && chat.topic === "小聚开场，和刚到的大家打声招呼", mentions: (chat.mentions || []).filter(id => scope.includes(id)), quote: chat.quote && (!chat.quote.character_id || scope.includes(chat.quote.character_id)) ? chat.quote : null }, chat.content_blocks.length ? "user" : "continue");
  }
  async function stopRound() {
    const record = client.active?.record;
    if (!record || stopping) return;
    stopping = record.requestId;
    render();
    try { await attempt(() => client.stop(record.requestId)); } finally { stopping = ""; render(); }
  }

  // ---------- 菜单 ----------
  function messageMenu(anchor, messageId) {
    const message = current()?.messages.find(item => item.id === messageId);
    if (!message) return;
    const text = messageText(message), mine = message.role === "user", scope = current().group.members;
    const source = recordOf(message);
    const canQuote = source && witnessed([source], current().group, gathering).length;
    menu(anchor, [
      { label: "复制", icon: "copy", run: async () => { try { await navigator.clipboard.writeText(text); toast("已复制"); } catch { toast("浏览器不让复制，请手动选中"); } } },
      mine ? null : { label: message.favorite ? "取消收藏" : "收藏", icon: "star", run: () => void attempt(async () => { await client.store.favorite(selected, message.id); await client.refresh(); toast(message.favorite ? "已取消收藏" : "已放进收藏夹"); }) },
      feature("quote") && canQuote && (mine || scope.includes(message.characterId)) ? { label: "引用", icon: "msg", run: () => composer.patch({ quote: { character_id: message.characterId || null, text: [...text].slice(0, 200).join("") } }) } : null,
      { label: "存成图片", icon: "out", run: () => void attempt(async () => {
        const rows = current().messages.filter(item => item.requestId === message.requestId), { saveFile } = await import("/ui/parts.js");
        saveFile(await drawGroupCard(current().group, rows, nameOf, id => ui.characterAvatar(ui.characterById(id)), userName(), ui.state.config?.analyst_avatar), `${current().group.title}.png`);
      }) }]);
  }
  function memberMenu(anchor, id) {
    menu(anchor, [
      current()?.group.members.includes(id) ? { label: `@ ${nameOf(id)}`, icon: "at", run: () => composer.mention(id) } : null,
      { label: "单独聊聊", icon: "msg", run: () => void ui.openCharacter(id) },
      { label: "去见她", icon: "pin", run: () => void ui.visitCharacter(id) }]);
  }
  function moreMenu(anchor) {
    const item = current();
    if (!item) return;
    menu(anchor, [
      { label: "群资料", icon: "users", run: () => toggleInfo(true) },
      ui.hasActivities?.() ? { label: "群聊游戏", icon: "play", run: games } : null,
      caps().gathering ? { label: "发起小聚", icon: "pin", run: () => void invite() } : null,
      { label: item.group.pinned ? "取消置顶" : "置顶", icon: "pinned", run: () => void updateLocal(group => { group.pinned = !group.pinned; }) },
      { label: "导出文字", icon: "out", run: () => void exportText() }, null,
      { label: "清空记录", icon: "trash", danger: true, run: () => void forget(false) },
      { label: "解散这个群", icon: "x", danger: true, run: () => void forget(true) }]);
  }
  async function exportText() {
    const item = current(), { saveFile } = await import("/ui/parts.js");
    saveFile(new Blob([transcript(item.group, item.messages, nameOf, userName())], { type: "text/plain;charset=utf-8" }), `${item.group.title}.txt`);
  }
  async function forget(remove, groupId = selected) {
    const item = byGroup.get(groupId);
    if (!item) return;
    const scope = dedicated(item.group)
      ? await ui.confirmHistoryClear("移除这次小聚？", "将删除这次小聚和相关手账内容", "移除")
      : await ui.confirmHistoryClear(remove ? `解散「${item.group.title}」？` : `清空「${item.group.title}」的记录？`,
        "将删除这个群的聊天、小聚、收藏和相关手账内容", remove ? "解散" : "清空");
    if (!scope) return;
    await attempt(async () => {
      if (client.active?.record.groupId === groupId || item.records.some(pending)) throw Error("subject_generation_busy");
      const acknowledge = ui.readReceipt("group", groupId);
      await (remove ? client.store.remove(groupId) : client.store.clear(groupId));
      if (groupId === selected) { await endGathering(); composer.reset(); if (remove) leave(); }
      await client.refresh();
      await host.clearGroupMemory(groupId);
      await ui.clearActivities?.([`group:${groupId}`]);
      ui.emit("history-cleared", { streams: [`group:${groupId}`], scope });
      if (ui.groupHistoryAvailable() && !byGroup.get(groupId)?.messages.length) acknowledge?.();
      ui.emit("history-changed");
    });
  }

  // ---------- 进出 ----------
  const reading = new Set();
  async function readVisible() {
    const item = current(), last = item?.messages.findLast(m => !concealed.has(m.id))?.seq || 0;
    if (!item || !host.isWriter() || !visible || !ui.readingRoom(selected, true) ||
        location.hash !== "#chat" || !last || reading.has(selected) ||
        last <= (item.group.lastReadSeq || 0) && !item.group.drafts?.unreadCarry) return;
    const id = item.group.groupId;
    const seen = unreadMessages(item.group, item.messages).filter(m => inChat(m) && !concealed.has(m.id) && ui.inboxBubbles(m));
    const acknowledge = seen.length && ui.groupHistoryAvailable() ? ui.readReceipt("group", id) : null;
    reading.add(id);
    try {
      const saved = await client.store.markRead(id, last, seen.map(m => m.id));
      const latest = byGroup.get(id);
      if (!latest) return;
      latest.group.lastReadSeq = Math.max(latest.group.lastReadSeq || 0, saved.lastReadSeq);
      const pending = new Set([...(saved.drafts?.unreadCarry || []), ...(latest.group.drafts?.unreadCarry || [])]);
      for (const message of seen) pending.delete(message.id);
      if (pending.size) (latest.group.drafts ||= {}).unreadCarry = [...pending];
      else if (latest.group.drafts) delete latest.group.drafts.unreadCarry;
      if (!pending.size && saved.nextSeq <= last + 1 && latest.group.nextSeq <= last + 1) acknowledge?.();
      host.listChanged();
    } catch { return; }
    finally { reading.delete(id); }
    if (visible && selected === id && current() !== item) void readVisible();
  }
  function changed(sameRoom = false) {
    surface.hidden = !visible || Boolean(gathering);
    composer.form.hidden = !visible || Boolean(gathering?.replay);
    composer.form.classList.toggle("in-scene", Boolean(gathering));
    host.viewChanged({ sameRoom });
    ui.emit("room-changed", {});
  }
  let openSequence = 0;
  async function openGroup(id, messageId = "") {
    const seq = ++openSequence;
    // The writer already maintains this roster on every commit. Only cold
    // links (or a new group) need a store read. A late read cannot navigate.
    const cached = byGroup.get(id);
    if (!cached || messageId && !cached.messages.some(row => row.id === messageId)) {
      const before = data, rows = await client.store.state();
      if (seq !== openSequence) return false;
      if (before === data) accept(rows);
    }
    const item = byGroup.get(id);
    if (!item) { toast(PROBLEMS.group_missing); return false; }
    if (dedicated(item.group) || local() && item.messages.some(row => row.id === messageId && !inChat(row))) {
      memories(id, messageId);
      return false;
    }
    const sameRoom = visible && !gathering && selected === id;
    if (gathering) await endGathering({ quiet: true });
    if (seq !== openSequence) return false;
    resetPacing();
    if (!visible) focusBack = document.activeElement;
    selected = id;
    visible = true;
    origin = "";
    firstUnread = unreadMessages(item.group, item.messages).find(m => inChat(m) && ui.inboxBubbles(m))?.id || "";
    composer.open(item.group, "text", item.group.members);
    changed(sameRoom);
    render({ end: true });
    await readVisible();
    if (seq !== openSequence || selected !== id || !visible) return false;
    jump(messageId || firstUnread, Boolean(messageId));
    return true;
  }
  function jump(id, point) {
    const node = id && timeline.querySelector(`[data-message-id="${CSS.escape(id)}"]`);
    if (!node) return;
    node.scrollIntoView({ block: "center" });
    if (!point) return;
    node.classList.add("is-target");
    setTimeout(() => node.classList.remove("is-target"), 2600);
  }
  function stopMeeting() {
    const record = client.active?.record;
    if (gathering && dedicated(current()?.group) && record?.groupId === selected &&
        chatOf(record)?.gathering_id === gathering.id && !client.active.recovery) void stopRound();
  }
  function leave() {
    ++openSequence;
    if (!visible) return;
    stopMeeting();
    resetPacing();
    window.projectSnowVoice?.leave();
    composer.close();
    stage?.dispose();
    stage = gathering = null;
    visible = false;
    selected = shownId = firstUnread = "";
    changed();
    if (focusBack?.isConnected) focusBack.focus({ preventScroll: true });
    focusBack = null;
  }
  function toggleInfo(open = $("info-panel").hidden) { if (open) ui.openDrawer("info-panel"); else ui.closeDrawers(); }

  // ---------- 建群、改成员、小聚 ----------
  const forms = () => import("/ui/group-forms.js");
  const context = { host, ui, client, caps, feature, plan, changeSpeech, nameOf, attempt, dayOpen, chooseDay, updateLocal, forget, exportText, confirmRoster, chargeNotice, meetingPlaces,
    get item() { return current(); }, get gathering() { return gathering; }, open: openGroup, start: startGathering, replay, problem };
  const composeGroup = async (seed = [], { gathering: meet = false, game = "" } = {}) => {
    if (meet ? !caps().gathering : !caps().text) return toast(PROBLEMS[meet ? "group_gathering_disabled" : "group_chat_disabled"]);
    const module = await forms();
    if (meet) return module.openInvitation(context, null, seed);
    if (!game || !ui.hasActivities?.()) return module.openEditor(context, null, seed);
    return module.openEditor({ ...context, open: async id => {
      if (await openGroup(id)) await ui.openActivities({ groupId:id, kind:game });
    } }, null, seed);
  };
  // A new room is created only at the explicit start action. In particular a
  // meeting opened by an activity has no separate, billable greeting round.
  async function startActivityRoom(members, meet, from) {
    if (!local() || !host.isWriter() || client.active || ui.busy() || !members.every(id => ui.characterById(id))
        || !(meet ? caps().gathering && feature("invite") : caps().text)) throw Error("activity_busy");
    // A new visitor may have a signed world before they have moved. Use the
    // same real venue as the invitation picker, never a synthetic "基地" ID.
    const location = meetingPlaces()[0];
    if (meet && !location) throw Error("invalid_group_participants");
    const epoch = ui.state.historyEpoch;
    const next = { ...newGroup(members, nameOf, meet ? "小聚 · " + location : ""),
      ...(meet ? { createdFromGathering:true } : {}) };
    if (!await confirmRoster(next, meet ? members : null)) return;
    const saved = await client.store.create(next);
    await client.refresh();
    if (!host.isWriter() || epoch !== ui.state.historyEpoch) throw Error("history_busy");
    if (meet) await startGathering(saved.groupId, { participants:members, location, from, activity:true });
    else await ui.openGroup(saved.groupId);
    return saved.groupId;
  }
  function activityRoom() {
    if (!visible || gathering?.replay || !current()) return null;
    return { id:selected, group:current().group, meeting:gathering, form:composer.form, timeline, stage,
      ready:!working() && !concealed.size && (!gathering || stage?.available()),
      continueGame: feature("topic") && feature("continue_chat") ?
        (result, first) => send([], { result, mentions:first ? [first] : [] }, "continue") : null,
      restore:() => render({end:true}) };
  }
  const invite = async () => (await forms()).openInvitation(context, current());
  async function startGathering(groupId, { participants, location, from = "", backGroup = "", greet = false, replay = false, activity = false }) {
    if (greet || activity) {
      composer.close();
      resetPacing();
      if (!visible) focusBack = document.activeElement;
      selected = groupId;
      visible = true;
    } else if (selected !== groupId || !visible) {
      if (!await openGroup(groupId)) return;
    }
    const item = current(), id = !greet && !activity && !replay && gathering?.id || uuid();
    if (!item) return leave();
    stage?.dispose();
    stage = null;
    const session = gathering = { id, participants, replay, ...(location ? { location } : {}) };
    if (greet || activity || !origin) origin = { from, backGroup };
    window.projectSnowVoice?.hush();
    const { mountGathering } = await import("/ui/gathering.js");
    if (!visible || gathering !== session) return;
    composer.open(item.group, "in_person", participants);
    changed();
    const next = await mountGathering({ ...context, host, ui, gathering, messages: () => current()?.messages || [], chatOf, recordOf, end: () => void endGathering(), stop: stopRound, stopping: () => stopping,
      playbackChanged: () => render(), address: person => composer.mention(person), recover: recoverRound, keptNotice,
      again: sendAgain, retryBlock, adjust: async () => (await forms()).openInvitation(context, current()) });
    if (!next) return;
    if (gathering !== session || !visible) { next.dispose(); return; }
    stage = next;
    render();
    if (greet && !working() && ui.configured() && host.isWriter()) void send([], { opening:true }, "continue");
  }
  async function endGathering({ quiet = false } = {}) {
    if (!gathering) return;
    const back = origin, meeting = selected, standalone = dedicated(current()?.group);
    stopMeeting();
    composer.close();
    stage?.dispose();
    stage = gathering = null;
    origin = "";
    if (quiet) return;
    // Back to where it began: the person it started with, or the group.
    if (standalone) {
      leave();
      if (back?.backGroup) await openGroup(back.backGroup);
      else if (back?.from) await ui.openCharacter(back.from);
      else ui.go("home");
      memories(meeting);
      return;
    }
    if (back?.from) { leave(); await ui.openCharacter(back.from); return; }
    const item = current();
    composer.open(item.group, "text", item.group.members);
    changed();
    render({ end: true });
  }
  async function replay(rows) {
    if (local()) return memories(selected, rows[0]?.id);
    const chat = chatOf(recordOf(rows[0])), people = [...new Set([...(chat?.participants || []), ...rows.map(message => message.characterId)])].filter(id => ui.characterById(id));
    await startGathering(selected, { participants: people, location: chat?.location || "", replay:true });
    composer.form.hidden = true;
    await stage?.replay(rows);
  }

  // Standalone meetings and older in-person rounds share one read-only index.
  // Only receipt lookup is offered after leaving, never resend or continue.
  function meetingEntries() {
    const sessions = new Map();
    for (const {group, records, messages} of byGroup.values()) {
      const byId = new Map(records.map(r => [r.requestId, r]));
      for (const row of messages) {
        if (!dedicated(group) && inChat(row)) continue;
        const record = byId.get(row.requestId), chat = chatOf(record);
        const id = dedicated(group) ? group.groupId : chat?.gathering_id || row.requestId;
        if (!sessions.has(id)) sessions.set(id, {group, rows:[], place:chat?.location, people:chat?.participants || group.members});
        const entry = sessions.get(id);
        entry.rows.push(row);
        if (record && pending(record)) entry.pending = record.requestId;
        if (keptNotice(record)) entry.failure = keptNotice(record);
      }
      // Opening rounds may leave no utterance at all. Keep their receipt
      // reachable in memories even if there isn't a message to link from.
      if (local()) for (const record of records) {
        const chat = chatOf(record);
        if (!pending(record) || !chat?.gathering_id) continue;
        const key = dedicated(group) ? group.groupId : chat.gathering_id;
        const entry = sessions.get(key) || { group, rows: [], place: chat.location, people: chat.participants || group.members };
        entry.pending ||= record.requestId;
        sessions.set(key, entry);
      }
    }
    for (const {group} of byGroup.values()) {
      if (!dedicated(group)) continue;
      const notes = roomNotes(group);
      if (!notes.length) continue;
      const entry = sessions.get(group.groupId) || {group, rows:[], place:notes[0].room.place, people:notes[0].room.present};
      entry.notes = notes;
      sessions.set(group.groupId, entry);
    }
    for (const entry of sessions.values()) entry.at = Date.parse(entry.rows[0]?.createdAt || entry.group.createdAt);
    return [...sessions.values()].sort((a,b) => b.at - a.at);
  }
  function memories(groupId = "", messageId = "") {
    let all = meetingEntries();
    let entry = all.find(e => e.group.groupId === groupId && (!messageId || e.rows.some(r=>r.id===messageId)));
    const offs = [];
    const box = sheet({title:"小聚回忆", className:"meeting-memories", note:"只读记录 · 可回放本机已有的声音，不会重新合成",
      onclose:() => { window.projectSnowVoice?.stopReplay?.(box.body); offs.forEach(off => off()); }});
    function show(item) {
      window.projectSnowVoice?.stopReplay?.(box.body);
      entry = item;
      box.body.replaceChildren();
      box.foot.replaceChildren();
      box.foot.hidden = false;
      if (!item) {
        for (const e of all) box.body.append(h("button.sr.door", {onclick:()=>show(e)},
          h("div", {}, h("b", {}, e.place || e.group.title), h("small", {}, fullTime(e.at) + " · " + e.people.map(nameOf).join("、"))), icon("chev")));
        if (!all.length) box.body.append(h("p", {}, "小聚结束后，就能在这里回看了。"));
      } else {
        const {group, rows, place, people} = item;
        box.body.append(h("h3", {}, place || group.title), h("p", {}, fullTime(item.at) + " · " + people.map(nameOf).join("、")));
        for (const row of spoken(rows)) box.body.append(h("article.memory-line", { dataset:{messageId:row.id} },
          h("b", {}, row.role === "user" ? "我" : nameOf(row.characterId)), h("p", {}, messageText(row))));
        window.projectSnowVoice?.replayButtons?.(box.body, rows);
        for (const entry of item.notes || []) {
          box.body.append(h("button.sr.door", { onclick:() => { box.close(); void ui.openActivities({ entry }); } },
            h("div", {}, h("b", {}, entry.kind === "story" ? "故事接龙" : "活动手账"), h("small", {}, entry.title)), icon("chev")));
        }
        if (item.failure) box.body.append(h("p", {role:"status"}, item.failure));
        if (item.pending) {
          if (client.active?.record.requestId === item.pending) box.body.append(h("p", {role:"status"}, "正在收好这一轮已确认的发言……"));
          else box.body.append(h("button.btn", {onclick:async event=>{
            event.currentTarget.disabled = true;
            await recoverRound(item.pending, () => box.dialog.open && entry?.pending === item.pending);
            if (box.dialog.open) refreshMeeting();
          }}, "核对本轮结果"));
        } else if (!item.failure && !spoken(rows).length && !item.notes?.length) box.body.append(h("p", {}, "这次没有收到发言。"));
        box.foot.append(h("button.btn", {onclick:()=>show(null)}, "全部回忆"));
        if (dedicated(group) && !item.pending) box.foot.append(h("button.link",
          {onclick:()=>void forget(true, group.groupId)}, "移除记录"));
      }
      box.foot.append(h("button.btn.primary", {onclick:box.close}, "看完了"));
      box.body.scrollTop = 0;
      if (messageId) box.body.querySelector(`[data-message-id="${CSS.escape(messageId)}"]`)?.scrollIntoView({block:"center"});
    }
    function refreshMeeting() {
      if (!box.dialog.open) return;
      const rowId = entry?.rows[0]?.id;
      all = meetingEntries();
      show(rowId ? all.find(item => item.rows.some(row => row.id === rowId)) : null);
    }
    offs.push(ui.on("account-changed", box.close), ui.on("history-cleared", box.close),
      ui.on("group-changed", () => { if (entry?.pending || all.some(item => item.pending)) refreshMeeting(); }));
    show(entry);
  }

  // A late group reply is no evidence that a replacement key works.
  let liveLineRequest = "";
  // ---------- 引擎来问的 ----------
  client.on((type, value, context) => {
    if (type === "change") { accept(value); host.listChanged(); render(); void readVisible(); ui.emit("group-changed", { fromCloud: context?.fromCloud === true }); }
    else if (type === "pending") {
      liveLineRequest = value.recovery ? "" : value.record.requestId;
      const chat = chatOf(value.record);
      if (!value.recovery && chat && (!chat.trigger || chat.trigger === "user") && submitting(value.record.groupId, chat.communication_channel)) {
        const owner = byGroup.get(value.record.groupId)?.group;
        if (owner?.epoch === value.record.groupEpoch && owner.drafts) delete owner.drafts[chat.communication_channel];
        if (selected === value.record.groupId && inFlight.stamp === composer.stamp()) composer.reset();
      }
      if (value.record.groupId !== selected) return;
      if (chat?.gathering_id && chat.gathering_id === gathering?.id) stage?.roundStarted(value.record.requestId);
      render({ end: !value.recovery });
    } else if (type === "utterance") {
      const used = chatOf(value.record);
      if (value.live && liveLineRequest === value.record.requestId && used?.provider === ui.state.provider && used.model === ui.state.model) ui.state.lineAnswered = true;
      if (value.record.groupId === selected && visible) {
        if (stage && chatOf(value.record)?.gathering_id === gathering?.id) stage.say(value);
        else if (!stage && chatOf(value.record)?.communication_channel === "text") pace(value);
      }
      prepareReply(value);
      // GroupStore.commit emits only newly appended IDs, including a first
      // successful recovery. Keep playback and synthesis under the live gate.
      if (chatOf(value.record)?.communication_channel === "text") ui.emit("group-spoke", {
        groupId: value.record.groupId, characterId: value.utterance.character_id,
        bubbles: ui.inboxBubbles({ role: "character", channel: chatOf(value.record)?.communication_channel,
          contentBlocks: value.utterance.content_blocks, replyAs: value.utterance.voice_proof &&
            value.record.voiceMembers?.includes(value.utterance.character_id) ? "voice" : "" }),
        messageId: `${value.record.requestId}:${value.utterance.utterance_index}`,
        trigger: chatOf(value.record)?.trigger || "user" });
    } else if (type === "failure") {
      if (value.record.groupId === selected && value.retryAfterSeconds && chatOf(value.record)?.trigger !== "proactive") toast(`太快了，${value.retryAfterSeconds} 秒后再试。`);
      if (value.record.groupId === selected && gathering?.id === chatOf(value.record)?.gathering_id) stage?.roundEnded(value.record.requestId,true);
    } else if (type === "complete") {
      const away = value.result.unavailable_members || [];
      if (value.record.groupId === selected && away.length) toast(`${away.map(item => nameOf(item.character_id)).join("、")}这一轮没有发言。`);
      if (value.record.groupId === selected && gathering?.id === chatOf(value.record)?.gathering_id) stage?.roundEnded(value.record.requestId);
    } else if (type === "writer" && !value && gathering) void endGathering();
    // The transport clears active before its final IndexedDB refresh. Retire the
    // interrupt action now, keeping the next draft editable until send() settles.
    if ((type === "complete" || type === "failure") && visible && value.record.groupId === selected) {
      composer.update({ locked: true, interruptible: false, ready: ui.configured() });
      stopButton.disabled = true;
    }
  });
  const wake = () => { if (!document.hidden) void readVisible(); };
  document.addEventListener("visibilitychange", wake);
  document.addEventListener("close", wake, true);
  addEventListener("popstate", wake);
  cleanups.push(() => { document.removeEventListener("visibilitychange", wake); removeEventListener("popstate", wake); },
    () => document.removeEventListener("close", wake, true), ui.on("phone-visibility", wake), ui.on("inbox-visible", wake),
    ui.on("group-speech-changed", () => { host.listChanged(); if (visible) render(); }),
    ui.on("activities-changed", () => { if (visible && !gathering) render(); }),
    ui.on("line-changed", () => { liveLineRequest = ""; render(); }), ui.on("voice-changed", () => { if (visible && !gathering) render(); }), ui.on("busy-changed", () => composer.refresh()), ui.on("world-changed", () => { if (visible && !gathering) render(); }));
  accept(await client.store.state());

  return { client, openGroup, composeGroup, leave, endGathering, memories, activityRoom, startActivityRoom, confirmRoster,
    flushDraft() {
      if (!visible) return true;
      composer.flushPending();
      const current = () => byGroup.get(selected)?.group.drafts?.[gathering ? "in_person" : "text"];
      const draft = current(), saved = draftWrites.get(draft);
      return saved?.then(ok => current() === draft ? ok : draftWrites.get(current()) ?? true) ?? true;
    },
    get visible() { return visible; }, get selectedId() { return visible ? selected : ""; }, get gathering() { return gathering; },
    get unresolved() { return client.unresolved; }, get busy() { return Boolean(client.active); }, get typing() { return visible && (Boolean(composer.form.dataset.play) || composer.dirty()); },
    canCreate: () => caps().text, canGather: () => caps().gathering && feature("invite"),
    rows: () => [...byGroup.values()].filter(item=>!dedicated(item.group)).map(({ group, messages }) => {
      messages = visibleChat(messages);
      const last = messages.findLast(message => message.contentBlocks.length);
      return { id: group.groupId, name: group.title, members: group.members, at: Date.parse(last?.createdAt || group.createdAt) || 0, pinned: Boolean(group.pinned), muted: plan(group).muted,
        text: last ? `${last.role === "user" ? "我" : nameOf(last.characterId)}：${last.replyAs === "voice" ? "〔语音消息〕" : messageText(last.role === "user" ? last : { ...last, contentBlocks: last.contentBlocks.slice(-1) }).replace(/\s+/g, " ").slice(0, 60)}` : `${group.members.length} 位成员`,
        unread: plan(group).muted ? 0 : unreadMessages(group, messages).reduce((n, m) => n + ui.inboxBubbles(m), 0) };
    }),
    rowMenu(id, anchor) {
      const group = byGroup.get(id)?.group, change = edit => attempt(async () => { await client.store.updateLocal(id, edit); await client.refresh(); });
      if (group) menu(anchor, [
        { label: group.pinned ? "取消置顶" : "置顶", icon: "pinned", run: () => void change(item => { item.pinned = !item.pinned; }) },
        { label: plan(group).muted ? "恢复提醒" : "免打扰", icon: plan(group).muted ? "bell" : "mute", run: () => void changeSpeech(group, {muted: !plan(group).muted}) }, null,
        { label: "解散这个群", icon: "x", danger: true, run: () => void forget(true, id) }]);
    },
    search: query => searchGroups({ ...data, messages:visibleChat(data.messages).filter(m => !dedicated(byGroup.get(m.groupId)?.group)) }, query, { nameOf, userName:userName() }),
    favorites: () => searchGroups(data, "", { favorites: true, nameOf, userName:userName() }),
    unfavorite: (groupId, messageId) => client.store.favorite(groupId, messageId).then(() => client.refresh()),
    speech: id => byGroup.has(id) ? plan(byGroup.get(id).group) : null,
    group: id => byGroup.get(id)?.group || null,
    async renderInfo(panel) { (await forms()).renderGroupInfo(context, panel); },
    renderTranscript(root) {
      const rows = spoken(current()?.messages || []).filter(message => gathering ? chatOf(recordOf(message))?.gathering_id === gathering.id : inChat(message));
      reconcileMarkup(root, rows.map(message => `<article class="transcript-entry" data-message-id="${escapeHtml(message.id)}"${message.characterId ? ` data-snow-character="${escapeHtml(message.characterId)}"` : ""}><header><b>${message.role === "user" ? "我" : escapeHtml(nameOf(message.characterId))}</b><time>${escapeHtml(clock(Date.parse(message.createdAt)))}</time></header><p>${message.contentBlocks.map(block => block.type === "action" ? `（${escapeHtml(block.text)}）` : escapeHtml(block.text || `〔${block.caption || "表情"}〕`)).join("\n")}</p></article>`).join("") || "<p>还没有人说话。</p>");
      window.projectSnowVoice?.replayButtons?.(root, rows);
    },
    refresh: options => client.refresh(null, options), writerChanged: owned => client.writerChanged(owned), beginClearAll: () => client.beginClearAll(), finishClearAll: () => client.finishClearAll(),
    close() { leave(); client.close(); for (const cleanup of cleanups) cleanup(); } };
}
