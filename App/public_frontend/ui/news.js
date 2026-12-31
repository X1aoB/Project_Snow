// 她们先来找你：空闲时聊两句、群里先开口、约定到点，还有系统通知。
import { h, icon, loadOptionalModule, toast, clock, greetingPeriod, loadStyles } from "/ui/dom.js";
import { desktopName } from "/modules/client-device.mjs";
import { daysUntil, loadFeed, unreadUpdate } from "/ui/feed.js";
import { allowGroupSpeech, groupSpeechAllowed, saveSpeechChoice, sendEligibleGroupRound } from "/modules/group-proactive.mjs";

import { installPhoneInvitation } from "/modules/phone-invitation.mjs";
import { freeToWrite, whoMightWrite, letterHistory } from "/modules/letter-choices.mjs";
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
  if (!on && host.state.account?.signed_in) {
    if (host.deviceLetters && !await host.deviceLetters.stop())
      toast("本机后台许可尚待核对，请到「通讯线路」重新检查。");
    if (host.background && host.state.account.line) await host.background.set(false);
  }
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
  if (on && await Notification.requestPermission() !== "granted") {
    toast(desktopName() ? "未获通知许可。请回到小吉终端窗口重试，并检查系统通知设置。" : "浏览器不让发通知，请在地址栏左边的网站设置里打开。");
    return false;
  }
  await host.saveUiPreferences({ viewPreferences: { ...host.state.featurePreferences?.viewPreferences, notify: on } });
  return true;
}
function notify(host, text, open, tag = text) {
  if (!document.hidden || !notificationsOn(host) || quiet(host)) return;
  try {
    const session = host.state.account?.session_id;
    const note = new Notification("小吉终端", { body: text, tag, icon: "/shared/brand/xiaoji-icon-192.png" });
    note.onclick = () => {
      note.close();
      if (session === host.state.account?.session_id && !host.state.changingAccount) { window.focus(); open(); }
    };
  } catch { /* Some phones only allow notifications from an installed app. */ }
}

// ---------- 有空时，偶尔来找你 ----------
let writing = false, recovered = null;

// Check only while the user can receive it. The native background reader never calls this.
const activeChecks = new WeakSet();
// Defer foreground wakes while the phone is committing a new permission.
// Starting one now would invalidate its in-flight response.
const registeringPhone = new WeakSet();
export async function groupInvitation(host, reserve) {
  const calm = () => Boolean(host.groups() && foreground(host) && navigator.onLine !== false && !quiet(host) && !host.state.changingAccount
    && !host.state.staleProactiveWorld && host.state.writerOwned && host.state.storageAvailable && !interrupted(host) && !writing);
  if (registeringPhone.has(host) || activeChecks.has(host) || !calm() || !host.state.config?.group_chat?.features?.proactive) return;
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
  const active = () => current() && foreground(host) && (!host.phoneLetters || document.hasFocus()) &&
    navigator.onLine !== false && !quiet(host) && !interrupted(host);
  if (registeringPhone.has(host) || writing || activeChecks.has(host) || !limits?.enabled || !active()) return;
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
    // An account worker owns generation while its grant is on or uncertain.
    // Receipt reconciliation above always remains available.
    if (host.deviceLetters?.view().pending || await host.background?.reserve() || !active()) return;
    const before = await host.storeGet("app_state", VISIT), nextAt = nextInvitation(before);
    if (!active()) return;
    // A worker may have closed after the paid claim but before receiving its receipt.
    // Never turn the same overdue deadline into a second foreground generation.
    if (before?.phone?.planId && before.phone.at === before.nextAt) {
      const key = "letter_request_v1:" + before.phone.planId;
      const attempted = await host.storeGet("app_state", key);
      if (!active()) return;
      if (attempted?.letter) {
        if (["pending", "unknown"].includes(attempted.status)) {
          await proactive.recoverLetters();
          if (!active() || ["pending", "unknown"].includes((await host.storeGet("app_state", key))?.status)) return;
        }
        if (active()) await plan(Date.now() + delayMinutes(6, 12));
        return;
      }
    }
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
    const history = letterHistory(host, thread);
    const stillEligible = () => active() && !host.background?.view().changing && !host.background?.view().enabled && freeToWrite(host, id);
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

  void loadFeed(host.state.config).then(feed => {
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
  // Older WebViews attach the installed bridge after loading a new web
  // entry. Re-read capabilities at sync, never trust the event payload.
  function connectPhone() {
    if (!window.SnowPhone && !host.noticeControls) return;
    window.removeEventListener("snow:phone-sync", connectPhone);
    installPhoneInvitation(host, proactive, VISIT);
    if (host.phoneLetters) void import("/modules/phone-letters.mjs").then(({ installPhoneLetters }) =>
      installPhoneLetters(host, {
        busy: () => activeChecks.has(host) || interrupted(host),
        idle: () => !writing && !activeChecks.has(host),
        registering: on => on ? registeringPhone.add(host) : registeringPhone.delete(host),
        async run(check) {
          if (writing || activeChecks.has(host)) return "busy";
          writing = true;
          try { return await check(); } finally { writing = false; }
        }
      })).catch(() => {});
  }
  if (!window.SnowPhone && window === top && typeof window.SnowNative?.postMessage === "function")
    window.addEventListener("snow:phone-sync", connectPhone);
  connectPhone();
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
  const tags = new Map();
  host.on("account-changed", () => tags.clear());
  host.on("message-arrived", ({ kind, room }) => {
    if (!document.hidden || !notificationsOn(host)) return;
    if (!tags.has(room)) tags.set(room, crypto.randomUUID());
    notify(host, "你有新消息，点击查看。", () => kind === "group" ? host.openGroup(room) : host.openCharacter(room),
      tags.get(room));
  });
}
