// 她们先来找你：打开时发来的消息、群里先开口、约定到点，还有系统通知。
import { h, icon, toast, clock, loadStyles } from "/ui/dom.js";
import { daysUntil, loadFeed, unreadUpdate } from "/ui/feed.js";
import { allowGroupSpeech, groupSpeechAllowed, sendEligibleGroupRound } from "/modules/group-proactive.mjs";

const VISIT = "letters_visit_v1", VISIT_MS = 4 * 3600000, AGAIN = new Set(["letter_already_sent", "letter_in_progress"]);

// ---------- 开关 ----------
export const writingOn = host => host.state.featurePreferences?.proactivePreferences?.enabled !== false;
const tell = (host, channel, enabled) => host.v2("/proactive/preference", { method: "POST", body: JSON.stringify({ channel, enabled }) });
/** 「她们主动发消息」covers the messages at opening and the one before a rendezvous. The server is told first: it is the one that would ask the model. */
export async function setWriting(host, on) {
  const { proactive } = await host.features();
  await tell(host, "letter", on);
  await tell(host, "single", on);
  if (!on) return void await proactive.disable();
  await host.saveUiPreferences({ proactivePreferences: { enabled: true } });
  await host.authorizeProactive();
}
const groupRules = host => ({ context: () => host.groupContext(), day: () => host.groupDay(), feature: name => host.state.config?.group_chat?.features?.[name] === true, get: key => host.storeGet("app_state", key), save: host.saveFeatureState });
export const groupWritingOn = host => groupSpeechAllowed(groupRules(host));
export async function setGroupWriting(host, on) {
  await tell(host, "group", on);
  await allowGroupSpeech(groupRules(host), on);
}

// ---------- 系统通知：只说是谁，不说内容 ----------
export const notificationsReady = () => "Notification" in window;
export const notificationsOn = host => notificationsReady() && Notification.permission === "granted" && host.state.featurePreferences?.viewPreferences?.notify === true;
export async function setNotifications(host, on) {
  if (on && await Notification.requestPermission() !== "granted") { toast("浏览器不让发通知，请在地址栏左边的网站设置里打开。"); return false; }
  await host.saveUiPreferences({ viewPreferences: { ...host.state.featurePreferences?.viewPreferences, notify: on } });
  return true;
}
function notify(host, text, open) {
  if (!document.hidden || !notificationsOn(host)) return;
  try {
    const note = new Notification("小吉终端", { body: text, tag: text, icon: "/shared/brand/xiaoji-icon-192.png" });
    note.onclick = () => { window.focus(); note.close(); open(); };
  } catch { /* Some phones only allow notifications from an installed app. */ }
}

// ---------- 打开时发来的消息 ----------
function freeToWrite(host, id, now = Date.now(), presence = host.worldPresence(), here = host.here()) {
  // A second letter can be queued before a visit, but by the time it runs they may already be together.
  const location = presence[id]?.location;
  const last = host.state.threads.get(id)?.messages.at(-1)?.createdAt || 0;
  return Boolean(location && location !== here && !host.signedPendingRendezvous(id).value &&
    !host.unread(id) && now - last > 2 * 3600000);
}
/** Whoever has been talking to the visitor lately is likelier to write; anybody may. */
function whoMightWrite(host, now = Date.now()) {
  const here = host.here(), presence = host.worldPresence();
  return host.state.characters.map(({ character_id: id }) => {
    const last = host.state.threads.get(id)?.messages.at(-1)?.createdAt || 0, days = last ? (now - last) / 86400000 : Infinity;
    const free = freeToWrite(host, id, now, presence, here);
    return { id, order: free ? Math.random() ** (1 / (days < 3 ? 6 : days < 14 ? 3 : last ? 1.5 : 1)) : -1 };
  }).filter(item => item.order >= 0).sort((a, b) => b.order - a.order).map(item => item.id);
}
let writing = false;
export async function letters(host, proactive) {
  const limits = host.state.config?.proactive_messages?.letters;
  const { account, credential, historyEpoch } = host.state;
  const active = () => !host.state.changingAccount && !host.state.staleProactiveWorld
    && account?.session_id === host.state.account?.session_id && historyEpoch === host.state.historyEpoch
    && credential === host.state.credential && writingOn(host) && host.configured() && host.state.writerOwned && !document.hidden;
  if (writing || !limits?.enabled || !active()) return;
  writing = true;
  try {
    await proactive.refresh();
    if (!active()) return;
    if (!proactive.preferences().enabled) await host.authorizeProactive();
    if (!active() || !proactive.preferences().enabled) return;
    await proactive.recoverLetters();
    if (!active()) return;
    const before = await host.storeGet("app_state", VISIT), visit = before && Date.now() - before.startedAt < VISIT_MS ? structuredClone(before) : { startedAt: Date.now(), asked: [], finished: false };
    if (visit.finished) return;
    let written = visit.asked.length;
    for (const id of whoMightWrite(host).filter(item => !visit.asked.includes(item))) {
      if (!active()) return;
      if (written >= limits.max_per_visit) break;
      if (!freeToWrite(host, id)) continue;
      const thread = await host.dbGetThread(id), history = thread.messages.filter(message => message.status === "sent" && !message.partial).slice(-6).map(message => ({
        role: message.role, communication_channel: message.communicationChannel, content_blocks: host.wireBlocks(message.contentBlocks), created_at: new Date(message.createdAt).toISOString() }));
      if (!active()) return;
      if (!freeToWrite(host, id)) continue;
      visit.asked.push(id);
      await host.saveFeatureState(VISIT, visit);
      if (!active()) return;
      if (!freeToWrite(host, id)) continue;
      host.setProactiveWriting(host.characterById(id).display_name);
      const result = await proactive.letter(id, { history, localHour: new Date().getHours(),
        stillEligible: () => active() && freeToWrite(host, id) });
      if (result.ok) written += 1;
      else if (!AGAIN.has(result.reason)) break; // A limit, or a line that has trouble: nobody else tries on the visitor's account.
    }
    if (!active()) return;
    visit.finished = true;
    await host.saveFeatureState(VISIT, visit);
  } catch { /* Nothing was promised; the next visit starts over. */ }
  finally { writing = false; host.setProactiveWriting(""); }
}

// ---------- 约定到点 ----------
async function reminderCard(host, logic, { id, characterId, locationName, remindAt }) {
  await loadStyles("/ui/panels.css");
  const name = host.characterById(characterId)?.display_name || "她", close = () => card.remove();
  const card = h("aside.due", { role: "alert", dataset: { snowCharacter: characterId } }, icon("clock"), h("div", {}, h("b", {}, `和${name}约好的时间到了`), h("small", {}, [clock(remindAt), locationName].filter(Boolean).join(" · "))),
    h("div.due-do", {}, h("button.btn.sm.primary", { onclick: () => { close(); void host.visitCharacter(characterId); } }, "赴约"),
      h("button.btn.sm", { onclick: async () => { close(); const done = await logic.reminders.snooze(id, 10).catch(() => null); toast(done?.ok ? "10 分钟后再提醒你" : "今天的时间不够了，就不再提醒了"); } }, "等 10 分钟"),
      h("button.ib.plain", { "aria-label": "知道了", onclick: () => { close(); void logic.reminders.clear(id); } }, icon("x"))));
  document.body.append(card);
}

import { hasVoices } from "/ui/voice-access.js";
let started = false;
export async function startNews(host) {
  if (started) return;
  started = true;
  const logic = await host.logic(), { proactive } = logic;
  const voice = () => {
    if (host.state.config?.voice || hasVoices(host)) void import("/ui/voice.js").then(module => module.startVoice(host));
  };
  host.on("account-changed", voice);
  voice();

  void loadFeed().then(feed => {
    const look = () => {
      const now = Date.now();
      const calendar = feed.birthdays.flatMap(item => {
        const character = host.characterById(item.character_id);
        const days = daysUntil(item, now);
        return character && days !== null ? [{ character, days, month: item.month, day: item.day }] : [];
      }).sort((a, b) => a.days - b.days);
      host.state.birthdayCalendar = calendar;
      host.state.birthdaysToday = calendar.filter(item => !item.days).map(item => item.character);
      host.state.update = unreadUpdate(feed, host.localPreferences);
      host.renderHome();
    };
    look();
    setInterval(look, 60000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) look(); });
  }, () => {});
  if (host.state.config?.accounts?.enabled) {
    const cloud = () => { if (host.state.account?.records?.enabled) void import("/ui/cloud.js").then(module => module.startCloud(host)); };
    cloud();
    host.on("account-changed", cloud);
  }

  // Switched off here means off at the server too, even when this browser got a new identity there.
  if (host.state.writerOwned && host.state.config?.proactive_messages?.enabled) {
    if (!writingOn(host)) void Promise.all(["letter", "single"].map(channel => tell(host, channel, false))).catch(() => {});
    void groupWritingOn(host).then(on => on ? null : tell(host, "group", false)).catch(() => {});
  }
  let soon = 0;
  const write = () => { clearTimeout(soon); soon = setTimeout(() => void letters(host, proactive), 1500); };
  write();
  host.on("line-changed", write);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) write(); });

  // Groups only speak up while nobody is typing, reading a dialog or waiting for an answer.
  const calm = () => { const groups = host.groups(); return Boolean(groups && !document.hidden && !host.state.changingAccount && !host.state.staleProactiveWorld && host.state.writerOwned && host.state.storageAvailable && !groups.typing && !groups.busy && !groups.unresolved && !host.busy() && !writing
    && !document.querySelector("dialog[open]") && !document.activeElement?.matches("input, textarea")); };
  let speaking = false;
  const speak = async () => {
    if (speaking || !calm() || !host.state.config?.group_chat?.features?.proactive) return;
    speaking = true;
    try { await sendEligibleGroupRound(host.groups(), groupRules(host), calm); } catch { /* The slot stays used; tomorrow is another day. */ } finally { speaking = false; }
  };
  setInterval(() => void speak(), 60000);
  setTimeout(() => void speak(), 20000);

  host.on("reminder-due", ({ reminder }) => {
    void reminderCard(host, logic, reminder);
    notify(host, `约定到点了：和${host.characterById(reminder.characterId)?.display_name || "她"}`, () => void host.openCharacter(reminder.characterId));
  });
  host.on("message-arrived", ({ characterId }) => notify(host, `${host.characterById(characterId)?.display_name || "她"}发来一条消息`, () => void host.openCharacter(characterId)));
  host.on("message-saved", message => {
    if (message.role === "assistant" && message.source === "chat" && message.status === "sent" && Date.now() - message.createdAt < 60000) notify(host, `${host.characterById(message.characterId)?.display_name || "她"}回复了你`, () => void host.openCharacter(message.characterId));
  });
  host.on("group-spoke", ({ groupId }) => notify(host, `「${host.groups()?.group(groupId)?.title || "群聊"}」有新消息`, () => void host.openGroup(groupId)));
}
