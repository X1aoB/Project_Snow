// 她们先来找你：空闲时聊两句、群里先开口、约定到点，还有系统通知。
import { h, icon, loadOptionalModule, toast, clock, greetingPeriod, loadStyles } from "/ui/dom.js";
import { daysUntil, loadFeed, unreadUpdate } from "/ui/feed.js";
import { allowGroupSpeech, groupSpeechAllowed, saveSpeechChoice, sendEligibleGroupRound } from "/modules/group-proactive.mjs";

import { installPhoneInvitation } from "/modules/phone-invitation.mjs";
import { invitationWake } from "/modules/invitation-wake.mjs";
import { MINUTE, delayMinutes, invitationTime, nextInvitation } from "/modules/proactive-clock.mjs";

const VISIT = "letters_visit_v1";
const foreground = host => host.foreground?.() ?? !document.hidden;
const quiet = host => invitationTime(host.state.featurePreferences).quiet;
function interrupted(host) {
  const groups = host.groups?.();
  return host.busy?.() || host.editingComposer?.() || groups?.busy || groups?.typing || groups?.unresolved ||
    (groups?.visible && groups.gathering) || document.querySelector("dialog[open]") ||
    document.activeElement?.matches("input:not([type=button]), textarea, [contenteditable=true]");
}

// ---------- 开关 ----------
export const writingOn = host => host.state.featurePreferences?.proactivePreferences?.enabled !== false;
const tell = (host, channel, enabled) => host.v2("/proactive/preference", { method: "POST", body: JSON.stringify({ channel, enabled }) });
/** 「她们主动发消息」covers the invitations to chat and the one before a rendezvous. The server is told first: it is the one that would ask the model. */
export async function setWriting(host, on) {
  const { proactive } = await host.features();
  await tell(host, "letter", on);
  await tell(host, "single", on);
  if (!on) return void await proactive.disable();
  await host.saveUiPreferences({ proactivePreferences: { enabled: true } });
  await host.authorizeProactive();
}
const groupRules = host => ({
  account: () => host.state.account, context: () => host.groupContext(), day: () => host.groupDay(),
  feature: name => host.state.config?.group_chat?.features?.[name] === true, get: key => host.storeGet("app_state", key),
  save: host.saveFeatureState, quiet: () => quiet(host),
  interrupted: () => !foreground(host) || navigator.onLine === false || host.state.changingAccount || host.state.staleProactiveWorld ||
    !host.state.writerOwned || !host.state.storageAvailable || host.editingComposer?.() ||
    host.groups()?.typing || host.groups()?.gathering || document.querySelector("dialog[open]") || writing
});
export const groupWritingOn = host => groupSpeechAllowed(groupRules(host));
export async function setGroupWriting(host, on) {
  const choice = host.state.account?.group_speech?.all;
  await saveSpeechChoice(host, "all", { enabled:on, muted:false, minutes:0, revision:choice?.revision || 0 });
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
  if (!document.hidden || !notificationsOn(host) || quiet(host)) return;
  try {
    const note = new Notification("小吉终端", { body: text, tag: text, icon: "/shared/brand/xiaoji-icon-192.png" });
    note.onclick = () => { window.focus(); note.close(); open(); };
  } catch { /* Some phones only allow notifications from an installed app. */ }
}

// ---------- 有空时，偶尔来找你 ----------
function freeToWrite(host, id, now = Date.now(), presence = host.worldPresence(), here = host.here()) {
  // They may move or start chatting while we are looking up the shared schedule.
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
let writing = false, recovered = null;

// Check only while the user can receive it. The native background reader never calls this.
const activeChecks = new WeakSet();
export async function groupInvitation(host, reserve) {
  const calm = () => Boolean(host.groups() && foreground(host) && navigator.onLine !== false && !quiet(host) && !host.state.changingAccount
    && !host.state.staleProactiveWorld && host.state.writerOwned && host.state.storageAvailable && !interrupted(host) && !writing);
  if (activeChecks.has(host) || !calm() || !host.state.config?.group_chat?.features?.proactive) return;
  activeChecks.add(host);
  try { await sendEligibleGroupRound(host.groups(), groupRules(host), calm, reserve); }
  finally { activeChecks.delete(host); }
}

export async function letters(host, proactive, reserve) {
  const limits = host.state.config?.proactive_messages?.letters;
  const { account, credential, historyEpoch } = host.state;
  const current = () => !host.state.changingAccount && !host.state.staleProactiveWorld
    && account?.session_id === host.state.account?.session_id && historyEpoch === host.state.historyEpoch
    && credential === host.state.credential && writingOn(host) && host.configured() && host.state.writerOwned;
  const active = () => current() && foreground(host) && navigator.onLine !== false && !quiet(host) && !interrupted(host);
  if (writing || activeChecks.has(host) || !limits?.enabled || !active()) return;
  writing = true;
  const planned = nextAt => { if (current()) host.emit("letter-planned", { nextAt }); };
  const plan = async nextAt => {
    if (!current()) return;
    await host.saveFeatureState(VISIT, { nextAt });
    planned(nextAt);
  };
  try {
    if (recovered?.runtime !== proactive || recovered.historyEpoch !== historyEpoch || recovered.session !== account?.session_id) {
      await proactive.recoverLetters(); // Receipts only, even if we are still on cooldown.
      if (!active()) return;
      recovered = { runtime: proactive, historyEpoch, session: account?.session_id };
    }
    const before = await host.storeGet("app_state", VISIT), nextAt = nextInvitation(before);
    if (!active()) return;
    if (nextAt > Date.now()) {
      if (nextAt !== before?.nextAt) await plan(nextAt);
      else planned(nextAt);
      return nextAt;
    }

    // Persist backoff before any network work. Waking, reconnecting or
    // refreshing the page never starts a second sweep through the cast.
    await plan(Date.now() + delayMinutes(6, 12));
    if (!active()) return;
    const candidates = whoMightWrite(host);
    if (!candidates.length) return;
    await proactive.refresh();
    if (!active()) return;
    if (!proactive.preferences().enabled) await host.authorizeProactive();
    if (!active() || !proactive.preferences().enabled) return;
    const schedule = await host.v2("/proactive/schedule", { method: "GET", cache: "no-store" });
    if (!active() || !Number.isFinite(schedule.wait_seconds) || !Array.isArray(schedule.recent)) return;
    if (schedule.wait_seconds > 0) {
      await plan(Date.now() + schedule.wait_seconds * 1000 + delayMinutes(1, 9));
      return;
    }
    const id = candidates.find(item => !schedule.recent.includes(item) && freeToWrite(host, item));
    if (!id || !schedule.remaining) return;
    const thread = await host.dbGetThread(id);
    const history = thread.messages.filter(message => message.status === "sent" && !message.partial).slice(-6).map(message => ({
      role: message.role, communication_channel: message.communicationChannel, content_blocks: host.wireBlocks(message.contentBlocks), created_at: new Date(message.createdAt).toISOString() }));
    const stillEligible = () => active() && freeToWrite(host, id);
    if (!stillEligible()) return;
    const gap = Math.max(30, limits.minimum_gap_minutes || 0);
    await plan(Date.now() + gap * MINUTE + delayMinutes(3, 23));
    if (!stillEligible()) return;
    reserve?.();
    host.setProactiveWriting(host.characterById(id).display_name);
    await proactive.letter(id, { history, localHour: invitationTime(host.state.featurePreferences).hour, stillEligible });
  } catch { /* Keep the saved delay. Never spend a second call to compensate for a lost reply. */ }
  finally { writing = false; host.setProactiveWriting(""); }
}

// ---------- 约定到点 ----------
async function reminderCard(host, logic, { id, characterId, locationName, remindAt }) {
  await loadStyles("/ui/panels.css");
  const name = host.characterById(characterId)?.display_name || "她", close = () => card.remove();
  const card = h("aside.due", { role: "alert", dataset: { snowCharacter: characterId } }, icon("clock"), h("div", {}, h("b", {}, `和${name}约好的时间到了`), h("small", {}, [clock(new Date(remindAt)), locationName].filter(Boolean).join(" · "))),
    h("div.due-do", {}, h("button.btn.sm.primary", { onclick: () => { close(); void host.visitCharacter(characterId); } }, "赴约"),
      h("button.btn.sm", { onclick: async () => { close(); const done = await logic.reminders.snooze(id, 10).catch(() => null); toast(done?.ok ? "10 分钟后再提醒你" : "今天的时间不够了，就不再提醒了"); } }, "等 10 分钟"),
      h("button.ib.plain", { "aria-label": "知道了", onclick: () => { close(); void logic.reminders.clear(id); } }, icon("x"))));
  document.body.append(card);
}

import { hasVoices } from "/ui/voice-access.js";
let started = false, homeStarted = false;
// The calendar and the voice controls don't need to wait for a character's
// position. Starting these never starts a conversation or a cloud sync.
export function startHomeServices(host) {
  if (homeStarted) return;
  homeStarted = true;

  // Check the device day even if the feed is unavailable or the app slept
  // through midnight. Refreshing a minute label must not replace a focused tile.
  let minuteTimer, day = new Date().toDateString();
  const updateClock = () => {
    clearTimeout(minuteTimer);
    if (document.hidden) return;
    const now = new Date(), today = now.toDateString();
    if (today !== day) { day = today; host.renderHome(); }
    const welcome = document.querySelector("#home-surface .welcome-copy");
    if (welcome) {
      welcome.querySelector("time").textContent = clock(+now);
      const label = welcome.querySelector(".local-period"), period = greetingPeriod(now.getHours());
      if (label.textContent !== period) {
        label.textContent = period;
        welcome.querySelector(".local-greeting").textContent = period + "好，";
      }
    }
    minuteTimer = setTimeout(updateClock, MINUTE - +now % MINUTE);
  };
  updateClock();
  document.addEventListener("visibilitychange", updateClock);
  window.addEventListener("pageshow", updateClock);
  let startingVoice = false, voiceRetry;
  async function startVoice(retry) {
    if (!hasVoices(host) || window.projectSnowVoice || startingVoice || navigator.onLine === false) return;
    startingVoice = true;
    clearTimeout(voiceRetry);
    try {
      const player = await loadOptionalModule("/ui/voice.js");
      await player.startVoice(host);
    } catch {
      // Only initialize the player. Never replay synthesis or a conversation.
      if (retry && navigator.onLine) voiceRetry = setTimeout(() => void startVoice(false), 1200);
      else if (navigator.onLine && !document.hidden) toast("声音暂时没有加载出来，请保留草稿，联网后刷新页面。");
    } finally { startingVoice = false; }
  }
  const voice = () => void startVoice(true);
  host.on("account-changed", voice);
  host.on("line-changed", voice);
  window.addEventListener("online", voice);
  voice();

  void loadFeed().then(feed => {
    const look = () => {
      const now = Date.now();
      const calendar = feed.birthdays.flatMap(item => {
        const character = host.characterById(item.character_id);
        const days = daysUntil(item, now);
        return character && days !== null ? [{ character, days, month: item.month, day: item.day }] : [];
      }).sort((a, b) => a.days - b.days);
      const update = unreadUpdate(feed, host.localPreferences);
      const old = host.state.birthdayCalendar;
      if (old?.length === calendar.length && old.every((item, i) => item.character === calendar[i].character && item.days === calendar[i].days)
          && host.state.update === update) return;
      host.state.birthdayCalendar = calendar;
      host.state.birthdaysToday = calendar.filter(item => !item.days).map(item => item.character);
      host.state.update = update;
      host.renderHome();
    };
    look();
    setInterval(look, 60000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) look(); });
  }, () => {});
}

export async function startNews(host) {
  if (started) return;
  started = true;
  startHomeServices(host);
  if (host.state.config?.accounts?.enabled) {
    const offer = () => {
      if (host.state.account?.signed_in && !host.localPreferences.getItem("project-snow-public:tour:1"))
        void loadOptionalModule("/ui/xiaoji.js").then(module => module.offerTour(host)).catch(() => {});
    };
    host.on("account-changed", offer);
    offer();
  }
  const logic = await host.logic(), { proactive } = logic;
  if (host.state.config?.accounts?.enabled) {
    const cloud = () => {
      if (!host.state.account?.records?.enabled) return;
      const session = host.state.account.session_id;
      void loadOptionalModule("/ui/cloud.js").then(module => {
        if (host.state.account?.session_id === session) module.startCloud(host);
      }).catch(() => {
        if (host.state.account?.session_id === session) toast("云记录暂时没有加载出来，联网后可在「账号与记录」手动同步。");
      });
    };
    cloud();
    host.on("account-changed", cloud);
  }

  // Switched off here means off at the server too, even when this browser got a new identity there.
  if (host.state.writerOwned && host.state.config?.proactive_messages?.enabled) {
    if (!writingOn(host)) void Promise.all(["letter", "single"].map(channel => tell(host, channel, false))).catch(() => {});
    if (!host.state.account?.group_speech?.all) void groupWritingOn(host).then(on => on ? null : tell(host, "group", false)).catch(() => {});
  }
  installPhoneInvitation(host, proactive, VISIT);
  const wake = invitationWake({
    visible: () => foreground(host) && navigator.onLine !== false,
    checkLetter: reserve => letters(host, proactive, reserve),
    checkGroup: reserve => groupInvitation(host, reserve)
  });
  for (const type of ["account-changed", "line-changed", "quiet-hours-changed", "phone-visibility"]) host.on(type, wake);
  for (const type of ["online", "offline", "pageshow", "focus"]) window.addEventListener(type, wake);
  document.addEventListener("visibilitychange", wake);

  host.on("reminder-due", ({ reminder }) => {
    void reminderCard(host, logic, reminder);
    notify(host, `约定到点了：和${host.characterById(reminder.characterId)?.display_name || "她"}`, () => void host.openCharacter(reminder.characterId));
  });
  host.on("message-arrived", ({ characterId }) => notify(host, `${host.characterById(characterId)?.display_name || "她"}发来一条消息`, () => void host.openCharacter(characterId)));
  host.on("message-saved", message => {
    if (message.role === "assistant" && message.source === "chat" && message.status === "sent" && Date.now() - message.createdAt < 60000) notify(host, `${host.characterById(message.characterId)?.display_name || "她"}回复了你`, () => void host.openCharacter(message.characterId));
  });
  host.on("group-spoke", ({ groupId, characterId }) => {
    if (!host.groups()?.speech(groupId)?.muted) notify(host,
      `${host.characterById(characterId)?.display_name || "群友"}在「${host.groups()?.group(groupId)?.title || "群聊"}」发来一条消息`,
      () => void host.openGroup(groupId));
  });
}
