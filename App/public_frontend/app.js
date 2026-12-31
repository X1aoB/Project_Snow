import { apiRoot, publicHttp, takeBootRequest } from "/modules/first-screen.mjs";
import { imageAttr, ios, setImage } from "/modules/native-ios.mjs";
import { quietHours, speechHeaders } from "/modules/proactive-clock.mjs";
import { typingDelay } from "/modules/reply-pace.mjs";
import { loadStageRelease, writeDraftsDatabase, MAX_VISIBLE_MESSAGES, historyWindow, reconcileMarkup, createHttpClient, pruneHistoryDatabase, mergeHistoryDatabase, createSafeStorage, compareMessageCursor, beforeMessageCursor, portableCopy, PRESENTATION_TIMING, remainingNaturalWait, segmentWait, COMMUNICATOR_TIMING, communicatorDelayPlan, CommittedReply, MotionScope, anonymousServerTimings } from "/modules/runtime.js";
import { DIALOGUE_PROTOCOL, SCENE_PROTOCOL, dialogueRecordKey, decodeSidecar, mergeDialogueReceipts, relevantDialogueReceipts, fitDialogueContext, isPureRendezvousJoin, sceneVisualKey } from "/dialogue-context.js";
import { h, icon, iconMarkup, toast, loadOptionalModule, menu, ask, clock, dateLabel, dayLabel, daysBetween, ownDay, shortTime, loadHandwriting, loadStyles } from "/ui/dom.js";
import { installDock, installPressLight, installChatViewport } from "/ui/interaction.js";
import { renderHome } from "/ui/home.js";
import { privateVoice } from "/ui/voice-access.js";
import { placePortrait } from "/modules/character-stage/framing.mjs";

let accountSpace = null, notifyAccount = () => {}, leavingSpace = false;
const storageName = name => name + (accountSpace?.name || "");
const deviceSetting = /^project-snow-public:(?:motion|tone|reading:v1|welcome:2|tour:1|remember-device|dismissed-build|map-landscape)$/;
const preferenceKey = key => deviceSetting.test(key) ? key : storageName(key);
function scopedPreferences(resolve) {
  const storage = createSafeStorage(resolve);
  return {
    getItem: key => storage.getItem(preferenceKey(key)),
    setItem: (key, value) => storage.setItem(preferenceKey(key), value),
    removeItem: key => storage.removeItem(preferenceKey(key)),
  };
}
const localPreferences = scopedPreferences(() => window.localStorage);
const tabPreferences = scopedPreferences(() => window.sessionStorage);
const dialogueHttp = createHttpClient("/public/v2");
let groupsRuntime = null, singlePhoto = null;
let groupNetworkBusy = false;
const dbName = "project-snow-public";
const dbVersion = 4;
const SUBSCRIPTION_PROVIDER = "codex_subscription";
const RELAY_PROVIDER = "relay";
const providerMode = (id) => id === SUBSCRIPTION_PROVIDER ? "subscription" : id === RELAY_PROVIDER ? "relay" : "api";
const SUBSCRIPTION_MODEL = "gpt-5.6-luna";
const SUBSCRIPTION_EFFORT = "max";
const SUBSCRIPTION_EFFORT_LABELS = Object.freeze({ none: "无推理", minimal: "极低", low: "低", medium: "中", high: "高", xhigh: "更高", max: "极高", ultra: "最高", persistent: "持续推理 · Persistent" });
const SUBSCRIPTION_SESSION_KEY = "project-snow-public:subscription-pair";
// Reuse the approved neutral face crop without changing the original media…
const CHARACTER_AVATAR_OVERRIDES = Object.freeze({
  "447ed3c401c9": Object.freeze({
    thumbnail_src: "/assets/avatars/longyan-neutral-96.webp",
    src: "/assets/avatars/longyan-neutral-200.webp",
    portrait_focus_x: 50,
    portrait_focus_y: 50,
    portrait_scale: 1,
  }),
});
const state = {
  config: null,
  credential: "",
  credentialExpiresAt: 0,
  credentialRetention: "tab",
  provider: "",
  model: "",
  reasoningEffort: "",
  relayBase: "",
  relayHost: "",
  subscription: createSubscriptionState(),
  characters: [],
  stickers: [],
  stickerCatalog: new Map(),
  stickerLoadPromise: null,
  stickerCursor: null,
  stickerHasMore: true,
  stickerSection: "character",
  stickerQuery: "",
  favoriteStickerIds: new Set(),
  favoriteStickers: new Map(),
  recentStickerIds: [],
  rendezvousDismissals: new Set(),
  featurePreferences: {},
  selectedSticker: null,
  actionComposerOpen: false,
  invitationPopoverKey: "",
  jointMovementNoticeIds: new Set(),
  jointMovementNoticeTimer: 0,
  selected: "",
  threads: new Map(),
  worldPackage: "",
  scene: null,
  sceneByCharacter: new Map(),
  dialogueByCharacter: new Map(),
  sceneActionByCharacter: new Map(),
  arrivalRequestByCharacter: new Map(),
  latest: new Map(),
  typingByCharacter: new Map(),
  presentationByCharacter: new Map(),
  chatRequestByCharacter: new Map(),
  retrySnapshots: new Map(),
  presenceResolvePending: 0,
  deferredPresenceCharacter: "",
  deferredPresenceRunning: false,
  modeTransitionSequence: 0,
  modeTransitionPending: false,
  modeTransitionController: null,
  requestStatusByCharacter: new Map(),
  requestRecoveryByCharacter: new Map(),
  requestStatusOwnerByCharacter: new Map(),
  arrivalPending: false,
  autoSummaryEnabled: true,
  dayContinuityPreference: "start_today",
  selectionSequence: 0,
  selectingLocal: 0,
  selectionController: null,
  stageArtRequestSequence: 0,
  stageRelease: null,
  stageArtController: null,
  stageArtPending: null,
  stageArtTransition: null,
  stageArtSurface: null,
  stagePresentationCache: new Map(),
  stageRenderSequence: 0,
  stageSpeechGate: null,
  stageWarmController: null,
  expressionManifestCache: new Map(),
  expressionBytesCache: new Map(),
  stageMotionRequestSequence: 0,
  stageMotionAnimation: null,
  stageMotionCharacterId: "",
  stageEnterAnimation: null,
  playedStageMotionKeys: new Set(),
  replyTimingByRequest: new Map(),
  streamingPresentationByCharacter: new Map(),
  completedPresentationByCharacter: new Map(),
  readyReplyIds: new Set(),
  paintedMessageIds: new Set(),
  seenMessageEntries: new WeakSet(),
  typewriter: { key: "", timer: 0, fullText: "", displayedText: "" },
  summaryInFlight: new Set(),
  summaryControllers: new Map(),
  persistedMessages: new Map(),
  historyEpoch: 0,
  storageAvailable: true,
  memoryStores: { threads: new Map(), messages: new Map(), app_state: new Map() },
  drafts: new Map(),
  replyDrafts: new Map(),
  voiceAsk: "",
  composerDraftKey: "",
  draftTimer: 0,
  pinnedCharacters: new Set(),
  timelineVisibleLimit: 60,
  timelineEndId: "",
  transcriptVisibleLimit: 200,
  transcriptEndId: "",
  historyPageLoading: false,
  drawerReturnFocus: null,
  account: null,
  changingAccount: 0,
  staleProactiveWorld: false,
  birthdaysToday: [],
  update: null,
  cloud: {},
  historyRetentionDays: 0,
  writerReady: false,
  writerOwned: true,
  writerId: "",
  writerRelease: null,
  writerChannel: null,
  writerRenewTimer: 0,
};

const featureListeners = new Map(), featureMemoryWrites = new Map();
let featureModulePromise, featurePreferenceWrite = Promise.resolve(), featurePreferenceEpoch = 0, snowFeatureLogic;
const featureModule = () => featureModulePromise ||= import("/modules/snow-feature-logic.js");
// Android subscribes to these events in the top-level page. Never send a chat
// payload, notification text, account identifier, credential or snapshot.
const newDeviceReplies = new WeakMap();
const hasDeviceBridge = () => window.top === window && typeof window.SnowNative?.postMessage === "function";
// Only the native transport gets the account digest and records cursor.
// Neither belongs in DOM events. A notification check never starts a sync.
let cloudReloads = 0, phoneId = 1000000, trackingRecords = false, lastPhoneScope = "";
const phoneBridge = () => hasDeviceBridge() && window.SnowPhone;
const letterWorker = window.SnowPhone?.letterWorker === true;
function conversationHeaders(id, previous = null) {
  const messages = id && state.threads.get(id)?.messages;
  const last = messages && messages.findLast(m => m.role === "assistant" && m.status === "sent" && !m.partial && !m.createdAtEstimated);
  return speechHeaders(state.featurePreferences, previous ?? last?.createdAt);
}
function phoneOwner() {
  const account = !leavingSpace && state.account?.signed_in && state.account;
  return /^[a-f0-9]{64}$/.test(account?.history_scope) ? account.history_scope : "";
}
const phoneEnabled = () => Boolean(phoneOwner() && state.account.records?.enabled
  && !state.account.account?.purge_after_ms && !state.cloud?.paused);
function phonePost(op, args) {
  try {
    if (!phoneBridge()) return false;
    window.SnowNative.postMessage(JSON.stringify({ v: 1, id: ++phoneId, op, args }));
    return true;
  } catch { return false; }
}
function phoneScope(force = false) {
  if (!phoneBridge()) return;
  const args = {
    owner: phoneOwner(), enabled: phoneEnabled(),
    actors: state.characters.map(person => [person.character_id, person.display_name]),
    muted: (groupsRuntime?.rows() || []).filter(group => group.muted).map(group => group.id).sort(),
    quiet: quietHours(state.featurePreferences)
  };
  const key = JSON.stringify(args);
  if ((force || lastPhoneScope !== key) && phonePost("phoneScope", args)) {
    lastPhoneScope = key;
    host.background?.publish();
  }
}
// Only an acknowledged records run may supply the initial notification watermark.
let confirmedCursor = null;
function phoneCursor(cursor, session) {
  ios.records?.checkpoint(cursor, session);
  if (!phoneBridge() || !phoneEnabled() || state.account?.session_id !== session ||
      typeof cursor !== "string" || !/^[a-zA-Z0-9_.-]{1,64}$/.test(cursor)) return;
  confirmedCursor = { owner: phoneOwner(), cursor, session };
  if (trackingRecords) phonePost("phoneCursor", { owner: phoneOwner(), cursor });
}
let inboxPaused = false, deviceBlurred = false;
const arrivals = new Map();
let delivery = 0;
function readReceipt(kind, room) {
  const session = state.account?.session_id, owner = phoneOwner(), writer = writerOwnershipGeneration;
  const version = () => room ? arrivals.get(room) : delivery, seen = version();
  const valid = () => session && owner && session === state.account?.session_id && owner === phoneOwner() &&
    phonePage() && !location.search && !window.SnowPhone.letterWorker && foreground() && document.hasFocus() &&
    !deviceBlurred && !inboxPaused && !state.changingAccount && !state.account.account?.purge_after_ms &&
    state.writerOwned && writer === writerOwnershipGeneration && state.storageAvailable &&
    (kind === "thread" || host.groupHistoryAvailable()) && seen === version();
  if (valid()) return () => {
    if (valid()) window.dispatchEvent(new CustomEvent("snow:device-event", { detail: { type: "read", kind, ...(room && { room }) } }));
  };
  return null;
}
function readingRoom(room, group = false) {
  return foreground() && !inboxPaused && !window.SnowPhone?.letterWorker &&
    (!phoneBridge() || !deviceBlurred && document.hasFocus()) && chatVisible() && !document.querySelector("dialog[open]") &&
    (group ? groupsRuntime?.selectedId === room && !gatheringOpen()
      : !groupsRuntime?.visible && state.selected === room && currentThread()?.channel === "text");
}
function inboxBubbles(message) {
  if (!message || message.partial || message.imported === true) return 0;
  if (message.role === "assistant") {
    if (message.status !== "sent" || message.communicationChannel !== "text" ||
        !["letter", "chat", "proactive_reminder"].includes(message.source)) return 0;
  } else if (message.role !== "character" || message.channel !== "text") return 0;
  const blocks = message.role === "assistant" && message.displayBlocks || message.contentBlocks;
  if (!Array.isArray(blocks)) return 0;
  const count = blocks.filter(b => b?.type === "sticker" || b?.type === "message" && plain(b.text).trim()).length;
  return count && message.replyAs === "voice" ? 1 : count;
}
function freshReply(message, local = true) {
  const n = inboxBubbles(message);
  if (n && n <= 8) message.bubbles = n;
  newDeviceReplies.set(message, local);
}
function deviceEvent(type, detail, live) {
  if (type === "account-changed" && live) {
    if (hasDeviceBridge()) window.dispatchEvent(new CustomEvent("snow:device-event", { detail: { type: "account" } }));
    return;
  }
  const group = type === "group-spoke";
  const local = !group && newDeviceReplies.get(detail);
  if (!group && (!live || !newDeviceReplies.delete(detail))) return;
  notifyMessage(detail, group, group || local ? Date.now() : detail.createdAt, local && detail.source === "letter" && !detail.imported);
}
function notifyMessage(detail, group, at = Date.now(), letter = false) {
  if (leavingSpace || state.changingAccount || !state.storageAvailable || group && !host.groupHistoryAvailable()
      || state.config?.offline_preview || state.credential === LOCAL_DEMO_SESSION || state.config?.simulated_review) return;
  // Account mail belongs to its authenticated inbox, including cloud copies.
  if (!group && !letter && phoneBridge()?.accountLetters && detail.source === "letter") return;
  const bubbles = group ? detail.bubbles : inboxBubbles(detail);
  if (!Number.isSafeInteger(bubbles) || bubbles < 1) return;
  const sender = detail.characterId, name = characterById(sender)?.display_name;
  const room = group ? detail.groupId : sender;
  const id = group ? detail.messageId : detail.id || detail.requestId;
  if (!name || ![sender, room, id].every(value => typeof value === "string" && /^[\w:.-]{1,160}$/.test(value))) return;
  if (group && (!detail.messageId || groupsRuntime?.speech(room)?.muted)) return;
  const reading = readingRoom(room, group);
  const event = { type: "message", kind: group ? "group" : "thread", room, sender, name, id, reading,
    at, ...(bubbles <= 8 ? { bubbles } : {}) };
  if (letter && !group && typeof detail.requestId === "string" && /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(detail.requestId))
    event.letterPlanId = detail.requestId;
  if (hasDeviceBridge()) {
    arrivals.set(room, ++delivery);
    window.dispatchEvent(new CustomEvent("snow:device-event", { detail: event }));
  }
  else if (!reading) featureEmit("message-arrived", event);
}
// The shell's compatibility scripts only cover older, fingerprinted entries.
// New entries own their lifecycle. A delayed logo must not hold the splash up.
let phoneSuspended = false;
const foreground = () => !phoneSuspended && !document.hidden;
function phonePage() {
  return phoneBridge() && location.origin === "https://snow.xiaob.dev" &&
    !location.username && !location.password && ["/", "/index.html"].includes(location.pathname);
}
function flushPhoneDrafts() {
  if (!state.writerOwned || writerTakeover || leavingSpace || state.changingAccount) return;
  if (state.draftTimer) void saveDraftNow().catch(() => {});
  groupsRuntime?.flushDraft?.();
}
function installPhoneLifecycle() {
  let ready = false, frame = 0, mouthFrame = 0;
  function firstView() {
    if (ready || frame || !phonePage()) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (!phonePage() || phoneSuspended || document.hidden || !state.characters.length) return;
      if (!homeRoot.hidden && (!homeRoot.childElementCount || homeRoot.querySelector(".home-main .loader"))) return;
      ready = phonePost("ready", {});
    });
  }
  function wake() {
    if (!phonePage() || document.hidden) return;
    firstView();
    if (!phoneSuspended) return;
    phoneSuspended = false;
    featureEmit("phone-visibility");
    syncInterfaceTone();
    const time = $("stage-time");
    if (time.textContent) time.textContent = " · " + PERIOD_NAMES[currentPeriod()];
    const slot = singleSpine, visit = chatVisit;
    if (slot && ownsChatVoice(visit)) mouthFrame = requestAnimationFrame(() => {
      if (phonePage() && !phoneSuspended && !document.hidden && slot === singleSpine && ownsChatVoice(visit)) slot.syncSpeaking?.();
    });
  }
  window.addEventListener("snow:pause", () => {
    if (phonePage()) inboxPaused = true;
    if (!phonePage() || phoneSuspended) return;
    phoneSuspended = true;
    cancelAnimationFrame(mouthFrame);
    flushPhoneDrafts();
    featureEmit("phone-visibility");
  });
  window.addEventListener("snow:resume", () => {
    if (phonePage()) inboxPaused = false;
    wake();
    featureEmit("inbox-visible");
  });
  window.addEventListener("blur", () => { deviceBlurred = true; });
  window.addEventListener("focus", () => { deviceBlurred = false; featureEmit("inbox-visible"); });
  document.addEventListener("visibilitychange", wake);
  window.addEventListener("snow:phone-sync", firstView);
  featureOn("route-changed", firstView);
  firstView();
  deferUntilFirstScreenSettled(firstView);
  return wake;
}
function installIOSLifecycle() {
  if (!ios.available) return;
  ios.connectUI(host, {
    openDB, historyVersion: () => state.historyEpoch - cloudReloads,
    async syncRecords(current) {
      const cloud = await loadOptionalModule("/ui/cloud.js");
      return current() && cloud.syncNow(host);
    },
    blocked: () => leavingSpace || document.body.inert || document.querySelector("dialog[open], .menu")
      || $("chat-app").classList.contains("ui-hidden") || (gatheringOpen() && !gatheringOpen().replay),
    suspend(paused) {
      phoneSuspended = inboxPaused = paused;
      if (paused) flushPhoneDrafts();
      else syncInterfaceTone();
    }
  });
}
function installDeviceNavigation() {
  if (!hasDeviceBridge()) return;
  const wake = installPhoneLifecycle();
  const syncStatus = phase => {
    if (!phoneBridge()) return;
    const cloud = state.cloud || {}, at = phoneEnabled() && Number.isSafeInteger(cloud.at) ? cloud.at : 0;
    phase ||= !phoneEnabled() ? cloud.paused ? "paused" : "unavailable" : cloud.working ? "syncing"
      : cloud.problem ? "failed" : !at || cloud.pending ? "pending" : "synced";
    window.dispatchEvent(new CustomEvent("snow:phone-sync-status", { detail: { phase, at } }));
  };
  for (const type of ["cloud-changed", "account-changed"]) featureOn(type, () => {
    if (!phoneEnabled() || confirmedCursor?.owner !== phoneOwner() || confirmedCursor?.session !== state.account?.session_id)
      confirmedCursor = null;
    syncStatus();
  });
  window.addEventListener("snow:phone-sync-request", event => {
    const reason = event.detail?.reason;
    if (!phoneBridge() || !["resume", "manual", "permission"].includes(reason)) return;
    event.preventDefault(); // Synchronous capability acknowledgement, even during the first load.
    const session = state.account?.session_id, owner = phoneOwner();
    if (!phoneEnabled() || leavingSpace || state.changingAccount) {
      syncStatus(state.cloud?.paused ? "paused" : "unavailable");
      return;
    }
    const current = () => !leavingSpace && session === state.account?.session_id && owner === phoneOwner();
    void loadOptionalModule("/ui/cloud.js").then(module => {
      if (!current()) return;
      if (phoneEnabled()) module.requestSync(host, reason);
      syncStatus();
    }).catch(() => { if (current()) syncStatus("failed"); });
  });
  window.addEventListener("snow:phone-sync", event => {
    if (!phoneBridge()) return;
    trackingRecords = event.detail?.tracking === true;
    phoneScope(true);
    host.background?.wake(true);
    if (trackingRecords && confirmedCursor?.owner === phoneOwner())
      phoneCursor(confirmedCursor.cursor, confirmedCursor.session);
    syncStatus();
  });
  for (const type of ["account-changed", "preferences-changed", "group-changed", "group-speech-changed", "quiet-hours-changed", "cloud-changed"])
    featureOn(type, () => phoneScope());
  phoneScope();
  let latest = 0, navigation = 0;
  featureOn("route-changed", () => navigation++);
  window.addEventListener("snow:pause", () => latest++);
  const blocked = () => document.hidden || document.body.inert || globalRequestBusy() || editingComposer()
    || document.querySelector("dialog[open], .menu") || $("chat-app").classList.contains("ui-hidden")
    || Boolean(gatheringOpen() && !gatheringOpen().replay);
  window.addEventListener("snow:open-room", async event => {
    if (!hasDeviceBridge() || leavingSpace || state.changingAccount) return;
    const owner = phoneOwner(), tap = typeof window.SnowPhone?.acceptsRoom === "function";
    try {
      if (tap && window.SnowPhone.acceptsRoom(event.detail, owner) !== true) return;
    } catch { return; }
    const { kind, room, remote, eventId } = event.detail || {}, request = ++latest, viewAtTap = navigation;
    const letter = Object.prototype.hasOwnProperty.call(event.detail || {}, "eventId");
    // A pull may itself replace the view. Every other history change (including
    // clear/import or account handover) invalidates the pending destination.
    const epoch = state.historyEpoch - cloudReloads, session = state.account?.session_id;
    const until = Date.now() + 45000;
    const current = () => hasDeviceBridge() && latest === request && !state.changingAccount && !leavingSpace
      && session === state.account?.session_id && owner === phoneOwner() && epoch === state.historyEpoch - cloudReloads
      && Date.now() <= until;
    const waitForView = async () => {
      while (current() && blocked()) await delay(250);
      return current();
    };
    if (!await waitForView()) return;
    if (typeof room === "string" && /^[\w.-]{1,96}$/.test(room) && ["group", "thread"].includes(kind)) {
      if (tap && phonePage()) {
        const view = navigation;
        if (await host.phoneLetters?.back?.() === false || !await waitForView() || view !== navigation) return;
        inboxPaused = false;
        wake();
      }
      if (letter) {
        const ready = () => current() && viewAtTap === navigation && !blocked();
        if (!tap) return;
        const module = await loadOptionalModule("/modules/notification-target.mjs").catch(() => null);
        if (module) await module.openPhoneLetter(host, { kind, room, remote, eventId }, ready);
        else if (ready()) go("list", "", { replace: true });
        return;
      }
      if (remote === true && kind === "thread") {
        await host.background?.pull(true);
        if (!await waitForView()) return;
      }
      if (remote === true && phoneEnabled()) {
        try {
          const cloud = await loadOptionalModule("/ui/cloud.js");
          if (!await waitForView()) return;
          if (phoneEnabled()) await cloud.syncNow(host); // joins a manual or first-open pull
        } catch { /* The local copy can still be opened offline. */ }
      }
      if (!await waitForView()) return;
      try {
        if (kind === "group" && groupsRuntime?.rows().some(row => row.id === room)) {
          await openGroup(room);
          return;
        }
        if (kind === "thread" && characterById(room) && await messageCount(room)) {
          if (await waitForView()) await openCharacter(room);
          return;
        }
      } catch { /* A notification can outlive its conversation. */ }
    }
    if (current() && !blocked()) go("list", "", { replace: true });
  });
  // The native shell can exit when dispatchEvent returns true. Tab changes
  // never need to be unwound. A standard browser still uses its own history.
  window.addEventListener("snow:back", event => {
    if (!hasDeviceBridge() || !event.cancelable || event.defaultPrevented) return;
    const { view, detail } = route(), menus = document.querySelectorAll(".menu"), dialogs = document.querySelectorAll("dialog[open]");
    if (menus.length) menus[menus.length - 1].dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    else if (dialogs.length) {
      const dialog = dialogs[dialogs.length - 1];
      if (dialog.requestClose) dialog.requestClose();
      else if (dialog.dispatchEvent(new Event("cancel", { cancelable: true }))) dialog.close();
    } else if (communicatorOpen()) showCommunicator(false);
    else if (state.actionComposerOpen || state.invitationPopoverKey) { closeImmersivePopovers({ restoreFocus: false }); void saveDraftNow(); }
    else if (!$("info-panel").hidden || !$("transcript-panel").hidden) closeDrawers();
    else if ($("chat-app").classList.contains("ui-hidden")) hideStageInterface(false);
    else if (view === "chat") {
      if (gatheringOpen() && !gatheringOpen().replay) void groupsRuntime.endGathering();
      else go("home", "", { replace: true });
    } else if (view !== "home" || detail) go("home", "", { replace: true });
    else return;
    event.preventDefault();
  });
  window.dispatchEvent(new Event("snow:device-ready"));
}
function featureEmit(type, detail, live = false) {
  if (type === "message-saved" || type === "group-spoke" || type === "account-changed") {
    try { deviceEvent(type, detail, live); } catch { /* The optional bridge never blocks a save. */ }
  }
  for (const listener of featureListeners.get(type) || []) {
    try { listener(structuredClone(detail)); } catch {}
  }
}
function featureOn(type, listener) {
  if (!featureListeners.has(type)) featureListeners.set(type, new Set());
  featureListeners.get(type).add(listener);
  return () => featureListeners.get(type)?.delete(listener);
}
function featureBusyFor(characterId) {
  return Boolean(state.chatRequestByCharacter.has(characterId) || typingStateFor(characterId)
    || state.summaryInFlight.has(characterId) || state.sceneActionByCharacter.has(characterId)
    || state.arrivalRequestByCharacter.has(characterId) || state.modeTransitionPending || state.presenceResolvePending || state.arrivalPending);
}
async function withFeatureWrite(characterId, operation) {
  if (!state.writerOwned || featureBusyFor(characterId) || featureMemoryWrites.has(characterId)) return { ok: false, reason: "busy" };
  const write = Promise.resolve().then(operation);
  featureMemoryWrites.set(characterId, write);
  updateComposerAvailability();
  try { return await write; }
  finally { featureMemoryWrites.delete(characterId); updateComposerAvailability(); }
}
function featureSnapshot() {
  const decoded = decodeStatePackage(state.worldPackage || ""), pending = decoded.pending_rendezvous ?? decoded.world?.pending_rendezvous;
  return { ...structuredClone({ selected: state.selected, characters: state.characters, scene: state.scene,
    channel: currentThread()?.channel || "text", worldPackage: state.worldPackage, localDayKey: localDayKey(),
    movementCatalog: movementCatalog(), modelReady: configured(), writerOwned: state.writerOwned, historyEpoch: state.historyEpoch,
    tone: document.documentElement.dataset.tone, toneTime: document.documentElement.dataset.time,
    proactiveDuration: { options: retentionPolicy()?.options || [], current: state.credentialRetention || "tab", credentialExpiresAt: state.credentialExpiresAt || 0 },
    rendezvous: { authoritative: Object.hasOwn(decoded, "pending_rendezvous") || Object.hasOwn(decoded.world || {}, "pending_rendezvous"),
      dayKey: localDayKey(), items: Object.entries(pending || {}).map(([character_id, value]) => ({ ...value, character_id })) } }),
    busy: historyOrBackgroundBusy(), busyFor: featureBusyFor };
}
let memoryLogicReady;
function ensureMemoryLogic() {
  memoryLogicReady ||= createMemoryLogic().catch(error => { memoryLogicReady = null; throw error; });
  return memoryLogicReady;
}
async function createMemoryLogic() {
  const logic = (await featureModule()).createFeatureLogic({
    snapshot: featureSnapshot, on: featureOn,
    emit: featureEmit, localPreferences, tabPreferences, revealPlan: typewriterRevealPlan,
    defaultAuto: hasActivities(),
    announce: text => { $("stage-announcer").textContent = text; },
    loadState: key => storeGet("app_state", key).then(value => structuredClone(value)), saveState: saveFeatureState,
    readStates: async () => structuredClone((await storeAll("app_state")).filter(record => record.key.startsWith("stage_read_v1:"))),
    groupUsageRecords: () => groupsRuntime?.client.store.usageRecords() || [],
    usageReceipts: async () => structuredClone((await storeAll("app_state")).filter(record => /^(proactive|operation)_usage_v1:/.test(record.key))),
    preferences: () => structuredClone(state.featurePreferences), savePreferences: patch => saveUiPreferences(patch, true),
    loadDialogue: async characterId => structuredClone(await loadDialogueRecord(characterId)),
    saveDialogue: async (characterId, record) => {
      if (!state.writerOwned) throw new Error("history_busy");
      await storePut("app_state", record);
      state.dialogueByCharacter.set(characterId, structuredClone(record));
    },
    getMessage: async messageId => structuredClone(await storeGet("messages", messageId)),
    messages: async characterId => structuredClone(await loadMessagePage(characterId, { limit: Number.MAX_SAFE_INTEGER })),
    allMessages: async () => structuredClone((await storeAll("messages")).map(normalizeMessage)),
    withMemoryWrite: withFeatureWrite,
  });
  await logic.ready;
  snowFeatureLogic = logic;
  return logic;
}
// An early visit to settings can precede the deferred first-screen install.
// Both paths must share the same client, listeners and reminder timer.
let featuresReady;
function ensureFeatures() {
  return featuresReady ||= installFeatures();
}
async function installFeatures() {
  const logic = await ensureMemoryLogic();
  const { installFeatureRuntime } = await import("/modules/snow-feature-runtime.js");
  await installFeatureRuntime(logic, { conversationHeaders, wornLook, snapshot: featureSnapshot, on: featureOn, emit: featureEmit,
    visible: foreground, suspended: () => phoneSuspended,
    request: (path, options) => dialogueHttp.request(path, options), savePreferences: patch => saveUiPreferences(patch, true),
    preferences: () => structuredClone(state.featurePreferences), loadState: key => storeGet("app_state", key), saveState: saveFeatureState,
    readRequests: async () => structuredClone((await storeAll("app_state")).filter(record => record.key.startsWith("proactive_request_v1:"))),
    // Registration can adopt the guest's database, including unfinished
    // invitations. Only the profile that opened a request may recover it.
    letterScope: () => state.account?.signed_in ? state.account.history_scope || state.account.records?.owner_tag : "guest",
    readLetters: async () => structuredClone((await storeAll("app_state")).filter(record => record.key.startsWith("letter_request_v1:"))),
    withRequest: withFeatureWrite, retention: () => state.credentialRetention, storageForRetention: kind => kind === "tab" ? tabPreferences : localPreferences,
    contextCurrent: value => !state.changingAccount && !state.staleProactiveWorld
      && value.provider === state.provider && value.model === state.model && value.credential === state.credential
      && value.reasoning_effort === subscriptionReasoningPayload().reasoning_effort && value.enabled === state.config?.proactive_messages?.enabled,
    context: async characterId => { const thread = await dbGetThread(characterId); await loadDialogueRecord(characterId);
      return { ...state.config?.proactive_messages, writerOwned: state.writerOwned, ready: configured(), historyEpoch: state.historyEpoch,
        provider: state.provider, model: state.model, ...subscriptionReasoningPayload(), credential: state.credential,
        character_id: characterId, segment_id: thread.conversationSegmentId, state_package: state.worldPackage,
        session_context_package: dialoguePackage(thread) }; }, commit: saveProactiveMessage });
  return logic;
}
async function saveFeatureState(key, record) {
  const epoch = state.historyEpoch, db = await openDB();
  if (!db || !state.storageAvailable || !state.writerOwned || epoch !== state.historyEpoch) throw new Error("history_busy");
  const value = { ...structuredClone(record), key };
  await new Promise((resolve, reject) => {
    const tx = db.transaction("app_state", "readwrite"); tx.objectStore("app_state").put(value);
    tx.oncomplete = resolve; tx.onerror = tx.onabort = () => reject(tx.error || new Error("history_storage_required"));
  });
  if (epoch !== state.historyEpoch || !state.writerOwned) throw new Error("history_busy");
  state.memoryStores.app_state.set(key, value);
}
async function operationReceipt(characterId, requestId, createdAt, source, usage) {
  if (!usage || typeof usage !== "object") return null;
  const key = `operation_usage_v1:${source}:${characterId}:${requestId}`;
  const prior = await storeGet("app_state", key);
  const fields = (await featureModule()).receiptFields(usage, prior?.usage);
  return {key, characterId, requestId, createdAt: prior?.createdAt || createdAt, source, usage: fields,
    model: typeof usage.model === "string" ? usage.model.slice(0, 200) : prior?.model || ""};
}

async function saveProactiveMessage(result, record) {
  // Deliver letters between turns.
  const epoch = state.historyEpoch, session = state.account?.session_id;
  const matches = () => session === state.account?.session_id && epoch === state.historyEpoch && state.writerOwned;
  while (record.letter && matches() && featureBusyFor(result.character_id)) await delay(400);
  if (!matches()) throw new Error("history_busy");
  const thread = await dbGetThread(result.character_id);
  if (record.letter) await ensureContinuityDecision(thread);
  const segment = record.letter ? thread.conversationSegmentId : record.envelope.segment_id;
  const generation = featurePreferenceEpoch, id = thread.characterId;
  const existing = await storeGet("messages", result.message_id);
  if (!matches() || generation !== featurePreferenceEpoch || thread.historyEpoch !== epoch
      || thread.conversationSegmentId !== segment) throw new Error("history_busy");
  if (!existing && !thread.messages.some(message => message.requestId === result.request_id && message.role === "assistant")) {
    thread.messages.push(normalizeMessage({ id: result.message_id, characterId: id, role: "assistant",
      requestId: result.request_id, source: record.letter ? "letter" : "proactive_reminder", status: "sent", contentBlocks: result.content_blocks, voiceProof: result.voice_proof,
      communicationChannel: "text", conversationSegmentId: segment, createdAt: record.letter ? Date.now() : record.createdAt,
      usage: { ...result.usage, model: record.envelope.model } }));
    freshReply(thread.messages.at(-1));
    thread.historyPins.letter = result.message_id;
    thread.messageCount = Math.max(thread.messageCount, thread.messages.length);
  }
  await dbPutThread(thread, { appState: [record, record.usageReceipt] });
  if (!state.storageAvailable) throw new Error("history_storage_required");
  if (!matches() || generation !== featurePreferenceEpoch) return;
  if (state.selected === thread.characterId) renderAll();
  renderCharacters();
}
async function openFeatureTranscript({ messageId } = {}) {
  if (messageId) {
    const target = await storeGet("messages", messageId);
    if (!target) return false;
    if (target.characterId !== state.selected) await selectCharacter(target.characterId);
    if (target.characterId !== state.selected) return false;
    const thread = currentThread(), messages = await loadMessagePage(target.characterId, { limit: Number.MAX_SAFE_INTEGER });
    thread.messages = [...new Map([...messages, ...thread.messages].map(message => [message.id, message])).values()].sort(compareMessageCursor);
    const index = thread.messages.findIndex(message => message.id === messageId);
    state.transcriptVisibleLimit = 60;
    state.transcriptEndId = thread.messages[Math.min(index + 20, thread.messages.length - 1)]?.id || "";
  }
  openDrawer("transcript-panel");
  const node = [...$("transcript-content").querySelectorAll("[data-message-id]")].find(node => node.dataset.messageId === messageId);
  pointOut(node);
  return !messageId || Boolean(node);
}
function featureMemories(receipts) {
  const deleted = new Set(state.featurePreferences.deletedMemoryIds || []);
  return (receipts || []).filter(receipt => !deleted.has(receipt?.memory?.memory_id));
}

// A request may outlive the character currently visible in the UI.
function TypingIndicatorState({ channel, characterId, requestId, phase = "typing" }) {
  this.channel = channel === "in_person" ? "in_person" : "text";
  this.characterId = plain(characterId);
  this.requestId = plain(requestId);
  this.phase = plain(phase || "typing");
}

let dbPromise = null;
let storageWarningShown = false;

function useMemoryStorage() {
  state.storageAvailable = false;
  dbPromise = Promise.resolve(null);
  if (!storageWarningShown) {
    storageWarningShown = true;
    showBanner("浏览器不让保存，这次聊天关掉就没有了。");
  }
}

const $ = (id) => document.getElementById(id);
const errorMessages = {
  image_pick_required: "没有保存原图。请重新选图并确认费用后再发。",
  invalid_request: "内容不完整，请刷新页面再试。",
  provider_not_enabled: "这家厂商现在用不了，请换一家。",
  relay_url_invalid: "中转站地址不对。只支持 https 域名，例如 https://api.example.com/v1。",
  model_not_chat: "这个型号不适合对话，请选择语言模型。",
  provider_credential_rejected: "厂商不认这个 API Key。看看有没有填错，账户有没有余额和权限。",
  provider_model_discovery_failed: "没有读到型号列表，可以自己填型号。",
  provider_endpoint_unavailable: "服务商没有提供这条接口。请核对基础地址、路径前缀和 /v1。",
  provider_redirect_rejected: "服务商要求跳转到另一个地址。请直接填写服务商提供的最终基础地址。",
  provider_invalid_response: "服务商没有返回可用的对话内容，原请求可能已经计费。",
  provider_stream_incomplete: "服务商的回复中途断开了，可以查询原结果，不会重新生成。",
  provider_response_too_large: "服务商返回的内容超出了接收上限，可以先查询原结果。",
  hosted_model_too_long: "这个型号超过账号托管的 160 个字符上限。请换短一些的型号，或取消托管后在本机使用完整型号。",
  chat_offline: "网络已断开。消息还没发出，联网后可以重新发送。",
  provider_network_error: "连不上厂商，请稍后再试。",
  provider_timeout: "厂商太久没有回应，请再试一次。",
  provider_rate_limited: "厂商说请求太快了，歇一会儿再发。",
  provider_request_failed: "服务商未能确认结果。请先查询原请求，避免重复计费。",
  provider_quota_exhausted: "这个 Key 的额度用完了，或者所选型号不在赠送额度里。请到厂商后台看看用量和账单。",
  provider_model_unavailable: "这个 Key 用不了所选的型号，请换一个。",
  provider_parameter_rejected: "厂商不接受我们为这个型号发送的参数。请先换一个型号，也欢迎在反馈里写上型号名字。",
  provider_unavailable: "厂商的服务暂时不可用，请稍后再试。",
  provider_region_unavailable: "服务商不支持当前服务器所在地区，请换一条可用的线路。",
  subscription_disabled: "网站还没有开放 Codex 订阅，请用 API Key。",
  subscription_not_connected: "你的连接器没有连上，请到「设置 · 通讯线路」重新配对。",
  subscription_disconnected: "连接器断开了，请到「设置 · 通讯线路」重新配对。",
  subscription_pairing_expired: "配对码过期了，请重新生成。",
  subscription_model_unavailable: "你的订阅用不了这个型号或强度，请换一个。不会自动替换。",
  subscription_effort_unavailable: "你的订阅用不了这个推理强度，请换一个。",
  subscription_result_unknown: "请求已经交给你的连接器，还不知道结果。先看看连接器，别重复发送。",
  subscription_login_required: "请在自己的电脑上运行 codex login，登录有订阅的账号，再重新连接。",
  subscription_rate_limited: "你的 Codex 订阅到了额度或频率上限，请稍后再试。",
  subscription_generation_failed: "连接器没有生成出回复，请看看它的提示。",
  subscription_protocol_error: "连接器版本太旧，请重新下载并配对。",
  subscription_connector_stopped: "连接器停了，请在电脑上重新启动它。",
  subscription_capacity_reached: "现在连接的人太多，请稍后再配对。",
  subscription_busy: "连接器还在处理上一条，请等它说完。",
  subscription_request_too_large: "这段聊天太长了，请从新的一天开始再聊。",
  character_unavailable: "她的资料暂时读不到，请稍后再试。",
  public_database_unavailable: "网站的数据库暂时不可用，请稍后再试。",
  generation_queue_full: "现在说话的人太多，请稍后再试。",
  generation_queue_timeout: "排队太久了，请再试一次。",
  upstream_invalid_response: "厂商没有返回内容，请再试一次。",
  role_guard_rejected: "这次生成的话不像她，没有采用。请再试一次。",
  rate_limit_exceeded: "说得太快了。这是网站的限制，和你的 Key、余额无关。",
  credential_invalid: "线路断开了，请重新接通。",
  line_expired: "线路到期了，或者在别的设备上断开了。",
  generation_interrupted: "她说到一半断了，请再试一次。",
  request_in_progress: "上一条还在处理，请稍等。",
  subject_generation_busy: "这个账号还有一条在处理，请稍等再试。",
  invalid_look: "这套装甲暂时不可用。请换回原装或刷新衣橱后再发。",
  request_id_conflict: "出了点问题，请再发一次。",
  invalid_presence_transition: "现在去不了，请刷新页面再试。",
  invalid_presence_request: "现在去不了，请刷新页面再试。",
  request_result_unavailable: "原结果暂时查不到，未自动重发。",
  session_context_invalid: "这次见面隔得太久了，请重新去见她。聊天记录都在。",
  session_context_subject_mismatch: "登录的账号变了，请重新去见她。聊天记录都在。",
  session_context_conflict: "她那边的情况变了，请再试一次。",
  invalid_scene_action: "这个约定变了，请看看现在的约定。",
  invalid_dialogue_context: "没有听懂要去哪里、什么时候，请说清楚一点再发。",
  turnstile_required: "人机验证没有完成，请再试一次。",
  turnstile_expired: "人机验证过期了，请再验证一次。",
  turnstile_timeout: "人机验证太久没有回应，请再点一次。",
  turnstile_unavailable: "人机验证没有加载出来，请刷新页面再试。",
  turnstile_browser_rejected: "人机验证不接受这个浏览器环境。请用普通的 Chrome 或 Edge 窗口打开，先关掉可能拦截验证的扩展或代理。",
  turnstile_browser_unsupported: "这个浏览器用不了人机验证，请换最新版的 Chrome 或 Edge。",
  turnstile_configuration_invalid: "网站的人机验证暂时有问题，请稍后再试。",
  turnstile_clock_invalid: "人机验证说时间不对，请校准设备时间再刷新。",
  chat_failed: "没有成功，请再试一次。",
  request_failed: "没有成功，请稍后再试。",
  invalid_response: "返回的内容不完整，请再试一次。",
  network_unavailable: "网络断了，请检查后重试。",
  request_timeout: "太久没有回应，还不确定有没有送到。",
  request_too_large: "这段聊天太长，发不出去。请从新的一天开始再聊。",
  request_cancelled: "厂商那边可能仍会生成，并产生费用。",
  stream_disconnected: "连接断在了半路，可以再取一次。",
  experience_notice_required: "页面太旧了，请刷新后再试。",
  credential_retention_unavailable: "现在不能记住线路，请选「关掉页面就忘」。",
  credential_retention_notice_required: "页面太旧了，请刷新后再试。",
  sticker_unavailable: "这个表情暂时用不了，换一个吧。",
  state_subject_mismatch: "她那边的情况变了，请再发一次。",
  state_invalid: "她那边的情况变了，请再发一次。",
};

const PUBLIC_ERROR_STAGES = new Set([
  "content_validation",
  "state_validation",
  "character_data",
  "generation_queue",
  "retrieval",
  "provider",
  "generation_validation",
  "idempotency_store",
  "transport",
  "unknown",
]);
const errorStageMessages = {
  content_validation: "这条内容发不出去，请改一改再试。",
  state_validation: "她那边的情况变了，请再发一次。",
  character_data: "她的资料暂时读不到，请稍后再试。",
  generation_queue: "现在说话的人太多，请稍后再试。",
  retrieval: "她的资料暂时读不到，请稍后再试。",
  provider: "厂商暂时没有回应，请稍后再试。",
  generation_validation: "这次生成的话不像她，没有采用。请再试一次。",
  idempotency_store: "网站的数据库暂时不可用，请稍后再试。",
  transport: "连接断了，请稍后再试。",
  unknown: "没有成功，请稍后再试。",
};
const errorStageByCode = {
  invalid_request: "content_validation",
  sticker_unavailable: "content_validation",
  invalid_movement_location: "content_validation",
  invalid_presence_request: "content_validation",
  request_too_large: "content_validation",
  request_read_timeout: "transport",
  request_timeout: "transport",
  request_failed: "transport",
  stream_disconnected: "transport",
  service_draining: "generation_queue",
  subject_generation_busy: "generation_queue",
  generation_queue_full: "generation_queue",
  generation_queue_timeout: "generation_queue",
  generation_interrupted: "unknown",
  generation_failed: "unknown",
  provider_not_enabled: "provider",
  provider_credential_rejected: "provider",
  provider_model_discovery_failed: "provider",
  provider_network_error: "provider",
  provider_endpoint_unavailable: "provider",
  provider_redirect_rejected: "provider",
  provider_invalid_response: "provider",
  provider_stream_incomplete: "provider",
  provider_response_too_large: "provider",
  provider_timeout: "provider",
  provider_rate_limited: "provider",
  provider_request_failed: "provider",
  provider_quota_exhausted: "provider",
  provider_model_unavailable: "provider",
  provider_parameter_rejected: "provider",
  provider_unavailable: "provider",
  provider_region_unavailable: "provider",
  upstream_invalid_response: "generation_validation",
  role_guard_rejected: "generation_validation",
  public_database_unavailable: "idempotency_store",
  request_id_conflict: "idempotency_store",
  request_in_progress: "idempotency_store",
  state_invalid: "state_validation",
  state_subject_mismatch: "state_validation",
  invalid_presence_transition: "state_validation",
  character_unavailable: "character_data",
};

const STATE_PACKAGE_RECOVERY_CODES = new Set(["state_subject_mismatch", "state_invalid"]);
const MIA_CHARACTER_ID = "702f4375675b";
const MIA_BUNDLED_EXPRESSION_MANIFEST = "/assets/expressions/mia/manifest.json";
// The same approved bundled JSON in Git/LF and a Windows/CRLF checkout.
const MIA_BUNDLED_EXPRESSION_MANIFEST_HASHES = Object.freeze([
  "89bb5eac7185dc24bb3af84d1f97200fdbe6037d4f7d97111866c8447d13c1aa",
  "2593b7b1f8a519b7eae7189fd1779099afc7a9e4f220d5f7dad1653d88c29023",
]);
const EXPRESSION_FETCH_TIMEOUT_MS = 12000;
const EXPRESSION_DECODE_TIMEOUT_MS = 8000;
const EXPRESSION_UPDATE_TIMEOUT_MS = 20000;
const EXPRESSION_IMAGE_MAX_BYTES = 64 * 1024 * 1024;
const STAGE_PRESENTATION_CACHE_LIMIT = 12;
const STAGE_SPEECH_SYNC_WAIT_MS = 240;
const EXPRESSION_STATES = new Set([
  "neutral", "gentle_smile", "happy", "amused", "teasing", "relieved",
  "serious", "focused", "thinking", "confused", "skeptical", "concerned",
  "surprised", "embarrassed", "sad", "disappointed", "annoyed", "angry",
]);
const STAGE_MOTIONS = new Set(["none", "lean_in", "tremble", "recoil", "startle"]);
const ACTIVE_STAGE_RENDER_STRATEGIES = new Set(["single_sprite", "layered_sprite"]);

function normalizeExpressionState(value, communicationChannel = "text") {
  if (communicationChannel !== "in_person" || typeof value !== "string") return "neutral";
  const normalized = value.trim();
  return EXPRESSION_STATES.has(normalized) ? normalized : "neutral";
}

function normalizeStageMotion(value, communicationChannel = "text") {
  if (communicationChannel !== "in_person" || typeof value !== "string") return "none";
  const normalized = value.trim();
  return STAGE_MOTIONS.has(normalized) ? normalized : "none";
}

function normalizePerformanceId(value, communicationChannel = "text") {
  if (communicationChannel !== "in_person" || typeof value !== "string") return "";
  const cue = value.trim();
  return /^[a-z][a-z0-9_]{0,79}$/.test(cue) ? cue : "";
}

function id() {
  if (window.crypto?.randomUUID) return window.crypto.randomUUID();
  const bytes = new Uint8Array(16);
  if (window.crypto?.getRandomValues) window.crypto.getRandomValues(bytes);
  else for (let index = 0; index < bytes.length; index += 1) bytes[index] = Math.floor(Math.random() * 256);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = [...bytes].map((value) => value.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
function plain(value) { return String(value ?? ""); }
function escapeHtml(value) {
  const span = document.createElement("span");
  span.textContent = plain(value);
  return span.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
function normalizedErrorStage(value) {
  const candidate = plain(value).trim();
  return PUBLIC_ERROR_STAGES.has(candidate) ? candidate : "";
}
function _errorStageForClientCode(code) {
  return errorStageByCode[plain(code)] || "unknown";
}
function chatError(code = "request_failed", detail = {}, status = 0) {
  const error = new Error(plain(code) || "request_failed");
  const payload = detail && typeof detail === "object" ? detail : {};
  error.requestId = plain(payload.request_id);
  error.usage = payload.usage && typeof payload.usage === "object" ? payload.usage : null;
  error.errorStage = normalizedErrorStage(payload.stage);
  error.retryable = typeof payload.retryable === "boolean" ? payload.retryable : null;
  const retryAfter = Number(payload.retry_after_seconds);
  error.retryAfterSeconds = Number.isFinite(retryAfter) && retryAfter > 0
    ? Math.min(300, Math.floor(retryAfter))
    : 0;
  error.resetAt = Date.parse(payload.reset_at) || 0;
  error.httpStatus = Number(status) || 0;
  return error;
}
function displayError(error) {
  const code = error instanceof Error ? error.message : plain(error);
  // The site's own per-visitor frequency cap: say when it lifts, never "your quota".
  if (code === "rate_limit_exceeded" && error?.resetAt > Date.now()) {
    const resume = new Date(error.resetAt).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
    return `${errorMessages.rate_limit_exceeded}约 ${resume} 后恢复。`;
  }
  if (["Failed to fetch", "NetworkError when attempting to fetch resource.", "Load failed"].includes(code)) return errorMessages.network_unavailable;
  if (code === "credential_invalid" && state.provider === SUBSCRIPTION_PROVIDER) return errorMessages.subscription_not_connected;
  const stage = normalizedErrorStage(error instanceof Error ? error.errorStage : "");
  if (stage && ["request_failed", "chat_failed", "generation_failed"].includes(code)) {
    return errorStageMessages[stage] || errorMessages.request_failed;
  }
  return errorMessages[code] || (/^[a-z][a-z0-9_]*$/.test(code) ? errorMessages.request_failed : code);
}

const PUBLIC_REQUEST_LIMIT_BYTES = 64 * 1024;
const PUBLIC_REQUEST_TARGET_BYTES = 63 * 1024;
const requestTextEncoder = new TextEncoder();
function jsonBodyBytes(payload) {
  return requestTextEncoder.encode(JSON.stringify(payload)).byteLength;
}
function safePrefix(value, length) {
  let result = plain(value).slice(0, Math.max(0, length));
  const finalCodeUnit = result ? result.charCodeAt(result.length - 1) : 0;
  if (finalCodeUnit >= 0xD800 && finalCodeUnit <= 0xDBFF) result = result.slice(0, -1);
  return result;
}
function fitPublicRequestPayload(payload, { arrays = [], texts = [], targetBytes = PUBLIC_REQUEST_TARGET_BYTES } = {}) {
  const fitted = structuredClone(payload);
  const target = Math.min(PUBLIC_REQUEST_LIMIT_BYTES, Math.max(1024, Number(targetBytes) || PUBLIC_REQUEST_TARGET_BYTES));
  for (const { key, minimum = 0 } of arrays) {
    const values = Array.isArray(fitted[key]) ? fitted[key] : [];
    fitted[key] = values;
    while (values.length > minimum && jsonBodyBytes(fitted) > target) {
      const index = key === "recent_history" ? values.findIndex(row => !row?.origin) : 0;
      const at = index < 0 || index >= values.length - 2 ? 0 : index;
      const pair = values[at]?.role === "user" && values[at+1]?.role === "assistant" && !values[at+1].origin;
      values.splice(at, pair && values.length > minimum + 1 ? 2 : 1);
    }
  }
  for (const key of texts) {
    if (jsonBodyBytes(fitted) <= target) break;
    const original = plain(fitted[key]);
    let low = 0;
    let high = original.length;
    let best = "";
    while (low <= high) {
      const middle = Math.floor((low + high) / 2);
      const candidate = safePrefix(original, middle);
      fitted[key] = candidate;
      if (jsonBodyBytes(fitted) <= target) {
        best = candidate;
        low = middle + 1;
      } else high = middle - 1;
    }
    fitted[key] = best;
  }
  if (jsonBodyBytes(fitted) > target) throw new Error("request_too_large");
  return fitted;
}
if (["127.0.0.1", "localhost", "[::1]"].includes(window.location.hostname)) {
  Object.defineProperty(window, "__projectSnowTest", {
    value: Object.freeze({ escapeHtml, fitPublicRequestPayload, deriveDisplayBlocks, statePackageOrder, expressionStateForMessage, normalizeExpressionState, normalizeStageMotion, expressionManifestUrlForCharacter, normalizeExpressionManifest, stagePresentationRenderer, preloadStagePresentation, clearStagePresentationCache, warmCharacterStage, updateStageCharacterArt, playStageMotion, cancelStageMotion, renderStage,
      renderSceneWith: (sceneState) => { state.scene = sceneState; renderScene(); }, go, get host() { return host; },
      firstScreenSettled: () => firstScreenSettled }),
    configurable: false,
    writable: false,
  });
}
// 要一直看到的提示自己占一行，不盖住按钮。
new MutationObserver(() => $("chat-app").toggleAttribute("data-notice", Boolean(document.querySelector(".banners > :not([hidden])"))))
  .observe(document.querySelector(".banners"), { subtree: true, childList: true, attributeFilter: ["hidden"] });
function showBanner(message) {
  const root = $("system-banner");
  root.textContent = message;
  root.hidden = !message;
  if (message) window.setTimeout(() => { if (root.textContent === message) root.hidden = true; }, 7000);
}
function delay(milliseconds) { return new Promise((resolve) => window.setTimeout(resolve, milliseconds)); }
function abortableDelay(milliseconds, signal) {
  if (!milliseconds || signal?.aborted) {
    return signal?.aborted ? Promise.reject(new DOMException("Aborted", "AbortError")) : Promise.resolve();
  }
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(finish, milliseconds);
    function finish() {
      signal?.removeEventListener("abort", cancel);
      resolve();
    }
    function cancel() {
      window.clearTimeout(timer);
      signal?.removeEventListener("abort", cancel);
      reject(new DOMException("Aborted", "AbortError"));
    }
    signal?.addEventListener("abort", cancel, { once: true });
  });
}
function reducedMotion() { return window.matchMedia("(prefers-reduced-motion: reduce)").matches || localPreferences.getItem("project-snow-public:motion") === "off"; }
function featureEnabled(name) { return state.config?.features?.[name] === true; }
function quietPresentation() { return reducedMotion() || document.hidden; }
function stageMotionTier() {
  if (reducedMotion()) return "off";
  return document.documentElement.dataset.motionLevel === "light" ? "light"
    : document.documentElement.dataset.motionLevel === "off" ? "off" : "auto";
}
const surfaceMotion = new MotionScope();
const transientMotion = new MotionScope();
const completedReplyTimings = [];
function anonymousTiming(timing) {
  const duration = value => Number.isFinite(value) ? Math.max(0, Math.round(value)) : null;
  const serverTimings = anonymousServerTimings(timing.serverTimings);
  return { send_to_first_effective_ms: timing.firstEffectiveAt ? duration(timing.firstEffectiveAt - timing.sentAt) : null,
    ready_to_paint_ms: timing.firstPaintAt && timing.bodyReceivedAt ? duration(timing.firstPaintAt - timing.bodyReceivedAt - (timing.firstNaturalWaitMs || 0)) : null,
    natural_wait_ms: duration(timing.naturalWaitMs), complete_ms: duration(timing.completedAt - timing.sentAt),
    outcome: timing.outcome, recovery: Boolean(timing.recovery), channel: timing.channel, history_band: timing.historyBand, provider: timing.provider, model_profile: timing.modelProfile,
    server_queue_ms: duration(serverTimings.queue_ms), rewrite_ms: duration(serverTimings.guard_rewrite_ms),
    server_timings_ms: serverTimings };
}
Object.defineProperty(window, "__projectSnowPerformance", { value: Object.freeze({ getSamples: () => completedReplyTimings.map(anonymousTiming) }) });
function completeReplyTiming(timing, outcome) {
  if (timing.completedAt) return;
  timing.completedAt = performance.now(); timing.outcome = outcome;
  completedReplyTimings.push(timing);
  if (completedReplyTimings.length > 100) completedReplyTimings.shift();
  const emit = () => document.dispatchEvent(new CustomEvent("project-snow:reply-timing", { detail: anonymousTiming(timing) }));
  if (document.hidden) emit(); else requestAnimationFrame(() => requestAnimationFrame(emit));
}
function syncMotionState() {
  const root = document.documentElement;
  root.dataset.motion = featureEnabled("motion_v2") ? "v2" : "legacy";
  root.dataset.pageHidden = String(document.hidden);
  const previous = root.dataset.motionLevel;
  root.dataset.motionLevel = reducedMotion() ? "off" : localPreferences.getItem("project-snow-public:motion") || "auto";
  if (previous !== root.dataset.motionLevel || document.hidden) cancelSnowScenePresentation();
  scenery?.setMotion(root.dataset.motionLevel);
}
function replyTiming(requestId) { return state.replyTimingByRequest.get(requestId); }
// 一天六个时段，天空、首页问候和场景都跟着它走。
const PERIODS = [["late", 5], ["dawn", 8], ["morning", 11], ["afternoon", 17], ["dusk", 19], ["night", 23], ["late", 24]];
const PERIOD_NAMES = Object.freeze({ dawn: "清晨", morning: "上午", afternoon: "午后", dusk: "黄昏", night: "夜晚", late: "深夜" });
function currentPeriod(now = new Date()) {
  const forced = document.documentElement.dataset.snowTime;
  return Object.hasOwn(PERIOD_NAMES, forced) ? forced : PERIODS.find(([, until]) => now.getHours() < until)[0];
}
const TONE_KEY = "project-snow-public:tone";
const systemDark = window.matchMedia("(prefers-color-scheme: dark)");
function tonePreference() {
  const value = localPreferences.getItem(TONE_KEY);
  return ["light", "dark", "system"].includes(value) ? value : "auto";
}
function syncInterfaceTone() {
  const root = document.documentElement, period = currentPeriod(), preference = tonePreference();
  const dark = preference === "dark" || (preference === "system" ? systemDark.matches : preference === "auto" && ["night", "late"].includes(period));
  const changed = root.dataset.time !== period || root.dataset.tone !== (dark ? "dark" : "light");
  root.dataset.time = period;
  root.dataset.tone = dark ? "dark" : "light";
  if (!changed) return;
  document.querySelector('meta[name="theme-color"]').content = dark ? "#0b1626" : "#d5e9fb";
  scenery?.setPeriod(period);
  featureEmit("tone-changed", { tone: root.dataset.tone, toneTime: period });
  if (state.config) renderHomeSoon();
}
syncInterfaceTone.start = () => {
  syncInterfaceTone();
  systemDark.addEventListener("change", syncInterfaceTone);
  window.setInterval(syncInterfaceTone, 30000);
};
const TEXT_SIZES = Object.freeze({ small: .93, normal: 1, large: 1.13, larger: 1.27 });
const SPACINGS = Object.freeze({ tight: .55, normal: 1, loose: 1.7 });
function syncReadingSize() {
  const view = state.featurePreferences?.viewPreferences || {}, style = document.documentElement.style;
  style.setProperty("--fs", String(TEXT_SIZES[view.textSize] || 1));
  style.setProperty("--gap", String(SPACINGS[view.spacing] || 1));
  scheduleMessageInputResize();
}
// 两个圈复用全屏容器。地址、返回栈和首页入口独立。
const PHONE = window.matchMedia("(max-width: 820px)");
function route() {
  const [view, detail = ""] = window.location.hash.slice(1).split("/");
  if (view === "circles") return { view: "page", detail: detail === "world" ? "world" : "heim" };
  return ["home", "list", "chat", "page"].includes(view) ? { view, detail } : { view: "home", detail: "" };
}
function go(view, detail = "", { replace = false } = {}) {
  const hash = `#${view}${detail ? `/${detail}` : ""}`;
  if (window.location.hash !== hash) {
    const contacts = view === "list" && route().view === "chat" || view === "chat" && route().view === "list";
    window.history[replace ? "replaceState" : "pushState"](contacts ? history.state : null, "", hash);
  }
  // Enter from right, exit from left.
  $("chat-app").dataset.nav = view === "list" || view === "home" ? "back" : "forward";
  showRoute();
}
function covered() {
  const { view } = route();
  return view === "home" || view === "page" || (view === "list" && PHONE.matches);
}
function chatVisible() { return !document.hidden && !covered(); }
// Back ends the voice visit, even on immediate reopen. Keep receipts and messages.
let chatVisit = 0;
function leaveChatVoice() {
  chatVisit++;
  window.projectSnowVoice?.leave();
}
function ownsChatVoice(visit) {
  return visit === chatVisit && !groupsRuntime?.visible && !covered();
}
function showRoute() {
  const { view, detail } = route(), shell = $("chat-app");
  const leaving = view !== "chat" && (shell.dataset.view === "chat" ||
    shell.dataset.view === "list" && !$("talk").inert && covered());
  shell.dataset.view = view;
  if (leaving) leaveChatVoice();
  if (view !== "chat") releaseChatViewport();
  featureEmit("route-changed", { view });
  if (hasActivities() && gatheringOpen() && (view === "home" || view === "list")) groupsRuntime.leave();
  $("home-surface").hidden = view !== "home";
  $("page-surface").hidden = view !== "page";
  $("talk").inert = covered();
  if (view !== "chat") showCommunicator(false, { focus: false });
  $("contact-panel").inert = PHONE.matches && view !== "list" && !communicatorOpen();
  if (covered()) closeDrawers({ restoreFocus: false });
  const tab = view === "page" ? ["heim", "world"].includes(detail) ? "home" : "me" : view;
  const tabs = document.querySelector(".tabs");
  if (tabs) tabs.dataset.activeTab = tab;
  for (const button of document.querySelectorAll(".tabs [data-tab]")) {
    if (button.dataset.tab === tab) button.setAttribute("aria-current", "page"); else button.removeAttribute("aria-current");
  }
  if (view === "home") renderHomeSoon();
  if (view === "home" && ["map", "activities", "games"].includes(detail) && hasActivities()) {
    deferUntilFirstScreenSettled(() => {
      if (location.hash !== "#home/" + detail) return;
      history.replaceState(history.state, "", "#home");
      if (!document.querySelector("dialog[open]")) {
        if (detail === "map") void openMap();
        else void openActivities({ games:detail === "games" });
      }
    });
  }
  if (view === "page") void openPage(detail);
  if (!covered()) void attachPhotoPicker();
  syncSurface();
  markOpenRow();
  syncContactPhotos();
  if (view === "chat" && !groupsRuntime?.visible && !wantedCharacter) markRead(state.selected);
}
// 面对面和小聚共用一个舞台，占满整个窗口；被首页、设置盖住时舞台停下，回来再继续。
function gatheringOpen() { return groupsRuntime?.visible && groupsRuntime.gathering || null; }
const stageComposerObserver = new ResizeObserver(([entry]) => {
  // Round the observed height. Measuring now can re-enter WebKit layout before scene.css loads.
  const height = Math.round(entry.borderBoxSize?.[0]?.blockSize ?? entry.target.offsetHeight);
  const panel = $("in-person-surface");
  if (height) panel.style.setProperty("--composer-height", height + "px");
  else panel.style.removeProperty("--composer-height");
});
function syncSurface() {
  $("stage-activities").hidden = !hasActivities();
  const shell = $("chat-app"), talk = $("talk"), group = !groupsRuntime?.visible ? "" : gatheringOpen() ? "gathering" : "text";
  const face = group ? group === "gathering" : currentThread()?.channel === "in_person";
  if (group) talk.dataset.group = group; else delete talk.dataset.group;
  $("text-surface").hidden = $("text-surface").inert = Boolean(group) || face;
  $("in-person-surface").hidden = $("in-person-surface").inert = !face;
  const channel = face && !covered() ? "in_person" : "text", shown = `${channel}:${group}`;
  if (channel !== "in_person") showCommunicator(false, { focus: false });
  if (shell.dataset.surface === shown) return;
  if (shell.classList.contains("ui-hidden")) hideStageInterface(false, { focus: false });
  shell.dataset.surface = shown;
  shell.dataset.channel = channel;
  syncContactPhotos();
  stageComposerObserver.disconnect();
  $("in-person-surface").style.removeProperty("--composer-height");
  if (channel === "in_person") {
    const form = group ? talk.querySelector(".group-composer") : $("composer");
    if (form) stageComposerObserver.observe(form, { box: "border-box" });
  }
  featureEmit("surface-changed", { channel, group });
  syncScenery();
  renderStage();
  if (channel === "text" && !$("text-surface").hidden) renderTimeline();
}
let pagesModule = null;
async function openPage(name) {
  const initiator = document.activeElement;
  try {
    pagesModule ||= loadOptionalModule("/ui/pages.js");
    const { showPage } = await pagesModule;
    if (route().view === "page" && route().detail === name) await showPage(host, $("page-surface"), name || "me", initiator);
  } catch {
    pagesModule = null;
    if (route().view !== "page" || route().detail !== name) return;
    $("page-surface").replaceChildren(h("div.calm", {}, h("h2", {}, "页面没有加载出来"), h("button.btn", { onclick: () => void openPage(name) }, "重试")));
  }
}
// A new letter can replace every tile. Keep the pressed DOM node until its
// native click (or cancellation), then render the latest state once.
let homeFrame = 0, homePress = null, homeDirty = false;
const homeRoot = $("home-surface");
homeRoot.addEventListener("pointerdown", event => {
  if (event.isPrimary && event.button === 0 && event.target.closest("button")) homePress = event.pointerId;
}, true);
homeRoot.addEventListener("keydown", event => {
  if (event.key === " " && event.target.closest("button")) homePress = "space";
}, true);
function releaseHomePress(event) {
  if (homePress === null) return;
  if (event.type === "keyup" && (homePress !== "space" || event.key !== " ")) return;
  if (event.type.startsWith("pointer") && event.pointerId !== homePress) return;
  homePress = null;
  if (homeDirty) { homeDirty = false; renderHomeSoon(); }
}
for (const type of ["pointerup", "pointercancel", "keyup"]) window.addEventListener(type, releaseHomePress, true);
window.addEventListener("blur", releaseHomePress);
function renderHomeSoon() {
  if (letterWorker) return;
  if (homeFrame || homeRoot.hidden) return;
  homeFrame = window.requestAnimationFrame(() => {
    homeFrame = 0;
    if (homeRoot.hidden) return;
    if (homePress !== null) { homeDirty = true; return; }
    renderHome(homeRoot, homeView());
  });
}
let wantedCharacter = "", reloadingHistory = null, roomIntent = 0, recoveringIntent = -1;
// Contacts and Back can restore an entry, but must not rewind the last person met.
const visitKey = "project-snow-public:last-visit";
function returningTo(characterId) {
  return history.state?.conversation && tabPreferences.getItem(visitKey) === history.state.conversation + ":" + characterId;
}
function rememberVisit(characterId) {
  if (state.selected !== characterId || groupsRuntime?.visible || route().view !== "chat") return;
  const conversation = history.state?.conversation || id();
  if (!history.state?.conversation) history.replaceState({ ...history.state, conversation }, "");
  tabPreferences.setItem(visitKey, conversation + ":" + characterId);
}
async function openCharacter(characterId, { input = "" } = {}) {
  showCommunicator(false, { focus: false });
  const intent = ++roomIntent;
  wantedCharacter = characterId;
  groupsRuntime?.leave();
  go("chat");
  // A new writer owns the lock before its local databases have been reloaded.
  // Do not focus an editable draft that the pending refresh would replace.
  if (writerTakeover) await writerTakeover.ready;
  // A cloud reload replaces all rows, then opens the requested conversation.
  if (reloadingHistory) await reloadingHistory;
  if (intent !== roomIntent || groupsRuntime?.visible) return false;
  await selectCharacter(characterId);
  if (reloadingHistory) await reloadingHistory;
  if (intent !== roomIntent || groupsRuntime?.visible) return false;
  wantedCharacter = "";
  if (state.selected !== characterId || covered()) return false;
  markRead(characterId);
  if (input && !$("message-input").value.trim()) {
    $("message-input").value = input;
    updateInputCount();
    scheduleDraftSave();
  }
  if (!PHONE.matches || input) $("message-input").focus({ preventScroll: true });
  return true;
}
async function visitCharacter(characterId, { opener = "" } = {}) {
  const pending = state.arrivalPending;
  const alreadyHere = !wantedCharacter && !groupsRuntime?.visible && route().view === "chat" &&
    state.selected === characterId && currentThread()?.channel === "in_person" && state.scene?.co_located;
  const release = prepareVisitPortrait(characterId);
  try {
    const client = groupsRuntime?.client, meeting = client?.finishingMeeting;
    const epoch = state.historyEpoch, session = state.account?.session_id, space = accountSpace;
    if (meeting && (state.changingAccount || !state.writerOwned || writerTakeover)) return false;
    const opening = openCharacter(characterId), intent = roomIntent, visit = chatVisit;
    if (!await opening) return false;
    // Wait only for this already committed meeting, never queue a visit behind generation.
    if (meeting) {
      const result = await meeting.done.catch(() => null);
      if (result?.request_id !== meeting.record.requestId || result.disposition !== "complete" || result.in_progress ||
          roomIntent !== intent || !ownsChatVoice(visit) || !chatVisible() || state.selected !== characterId ||
          state.changingAccount || leavingSpace || space !== accountSpace || state.historyEpoch !== epoch || session !== state.account?.session_id ||
          !state.writerOwned || client !== groupsRuntime?.client || client.closed || client.store.fence !== meeting.record.writerFence) return false;
    }
    if (pending || globalRequestBusy()) return false;
    // Selecting another thread can itself recover its last unconfirmed greeting.
    if (recoveringIntent === intent) return currentThread()?.channel === "in_person" && Boolean(state.scene?.co_located);
    if (!alreadyHere || currentThread()?.channel !== "in_person" || !state.scene?.co_located) {
      if (!await arriveInPerson()) return false;
    }
  } finally { release(); }
  if (opener && (state.config?.offline_preview || state.config?.local_connected) && state.config.offline_openers?.includes(opener)
      && state.writerOwned && state.selected === characterId && !groupsRuntime?.visible && chatVisible()
      && currentThread()?.channel === "in_person" && state.composerDraftKey === draftKey(characterId, "in_person")) {
    if ($("message-input").value || $("action-input").value) toast("已保留你原来的草稿。");
    else {
      $("message-input").value = opener;
      updateInputCount();
      scheduleDraftSave();
    }
  }
  return true;
}
window.addEventListener("popstate", () => {
  const shell = $("chat-app"), { view, detail } = route();
  // Only a same-document trip from the stage to the list or home. An explicit
  // exit, a second Back, closing a tab or leaving the site is always available.
  if (shell.dataset.view === "chat" && shell.dataset.channel === "in_person" &&
      !detail && (view === "home" || view === "list")) {
    const meeting = gatheringOpen();
    if (snowFeatureLogic?.reading.warnBeforeLeaving()) {
      history.pushState(null, "", "#chat");
      toast("正在播放语音。再按一次返回即可离开。");
      return;
    }
    if (hasActivities() && meeting && !meeting.replay) {
      void groupsRuntime.endGathering();
      return;
    }
  }
  shell.dataset.nav = "back";
  showRoute();
});
PHONE.addEventListener("change", () => { showRoute(); updateComposerAvailability(); });
// Keep older device-local integer badges, never replay a thread to infer them.
function unreadCount(characterId, prefs = state.featurePreferences) {
  const n = Number(prefs?.unread?.[characterId]);
  return Number.isSafeInteger(n) && n > 0 ? n : 0;
}
function saveUnread(characterId, seen = unreadCount(characterId), acknowledge = readReceipt("thread", characterId)) {
  const letters = acknowledge && host.background?.readSnapshot(characterId);
  // A concurrent arrival for a different character may be ahead of this
  // action in the write queue. Apply only this character's change.
  void saveUiPreferences(prefs => {
    const unread = { ...prefs?.unread };
    const count = unreadCount(characterId, prefs || {}) - seen;
    if (count > 0) unread[characterId] = count; else delete unread[characterId];
    return { unread };
  }, !!acknowledge).then(() => {
    if (!unreadCount(characterId)) { acknowledge?.(); letters?.(); }
  }).catch(renderCharacters);
  renderCharacters();
}
function markRead(characterId) {
  if (characterId && unreadCount(characterId) && readingRoom(characterId)) saveUnread(characterId);
}
function readOpenRoom() { if (!wantedCharacter) markRead(state.selected); }
featureOn("phone-visibility", readOpenRoom);
featureOn("inbox-visible", readOpenRoom);
featureOn("surface-changed", readOpenRoom);
document.addEventListener("visibilitychange", readOpenRoom);
document.addEventListener("close", readOpenRoom, true);
function worldPresence() {
  const decoded = decodeStatePackage(state.worldPackage || "");
  return decoded.presence || decoded.world?.presence || {};
}
function analystLocation() { return plain(decodeStatePackage(state.worldPackage || "").analyst_location); }
function presenceOf(characterId) {
  const scene = characterId === state.selected ? state.scene : null, item = worldPresence()[characterId] || {};
  return { location: plain(scene?.character_location || item.location), activity: plain(scene?.character_activity || item.activity) };
}
function presenceText(characterId) {
  const { location, activity } = presenceOf(characterId);
  return [location && `在${location}`, activity].filter(Boolean).join(" · ");
}
function homeView() {
  const people = new Map();
  for (const character of state.characters) {
    const { location } = presenceOf(character.character_id);
    if (location) people.set(location, [...(people.get(location) || []), character]);
  }
  const letters = state.characters.filter(character => unreadCount(character.character_id)).map(character => {
    const last = state.threads.get(character.character_id)?.messages.findLast(inboxBubbles);
    return last && { character, count: unreadCount(character.character_id), at: last.createdAt, where: presenceOf(character.character_id).location,
      lines: presentationBlocks(last).map(item => item.type === "sticker" ? `〔${item.caption || "表情"}〕` : item.text).filter(Boolean) };
  }).filter(Boolean).sort((a, b) => b.at - a.at);
  // Whoever spoke last, for the home's 「此刻」 when nobody is waiting for a reply.
  const recent = [...state.threads.values()].map(thread => ({ thread, last: (thread.messages || []).findLast(message => message.role === "assistant" && message.status === "sent") }))
    .filter(item => item.last && characterById(item.thread.characterId)).sort((a, b) => b.last.createdAt - a.last.createdAt)[0];
  return { circles: host.circleHome, period: currentPeriod(), now: Date.now(), letters, groupUnread: groupsRuntime?.rows().filter(row => row.unread && !row.muted),
    ready: configured(), writing: proactiveWriting, loaded: Boolean(state.characters.length), offline: state.config?.offline_preview,
    username: state.account?.signed_in ? state.account.account?.username : "",
    connected: state.config?.local_connected, demo: state.credential === LOCAL_DEMO_SESSION ||
      Boolean(state.config?.local_connected && state.config.simulated_review === true && isPreview(state.config)),
    voices: Boolean(state.config?.voice_draw?.characters?.length), privateVoices: Boolean(privateVoice(host)),
    accounts: Boolean(state.config?.accounts?.enabled), activitiesEnabled: hasActivities(),
    wardrobePending: Boolean(pendingClothing),
    retryWardrobe: (state.config?.wardrobe || state.config?.local_wardrobe) ? retryWardrobe : null,
    calendar: state.birthdayCalendar || [], outfit: wardrobe && (id => wardrobe.current(id)?.title || "病号服"),
    places: [...people].sort((a, b) => b[1].length - a[1].length), birthdays: state.birthdaysToday || [], update: state.update || null, people: state.characters,
    recent: recent && { character: characterById(recent.thread.characterId), at: recent.last.createdAt,
      line: recent.last.replyAs === "voice" ? "〔语音消息〕" : presentationBlocks(recent.last).filter(item => item.type !== "sticker" && item.type !== "action").map(item => item.text).join(" ") },
    presence: presenceOf, portrait: homePortrait, outfitRevision: wardrobe?.revision, lookId: id => wardrobe?.current(id)?.id, art: state.config?.scene_art, sceneVisualKey,
    canGather: Boolean(groupsRuntime?.canGather?.()), canGroup: Boolean(groupsRuntime?.canCreate?.()),
    avatar: (character, options) => avatarMarkup(character, options), bindImages: bindAvatarImages,
    actions: { activities: openActivities, reply: openCharacter, visit: visitCharacter, connect: () => openConnect(), map: () => openMap(), scenery: key => openMap(key),
      settings: name => go("page", name), feedback: () => void openFeedback(),
      dress: character => state.writerOwned ? void openWardrobe(character, null, { fromGuide: true }) : toast("请先在此标签页继续使用，再切换皮肤。"),
      wish: item => void openCharacter(item.character_id, { input: `生日快乐，${item.display_name}！` }),
      gather: () => void groupsRuntime?.composeGroup([], { gathering: true }), group: () => void groupsRuntime?.composeGroup([]),
      profile: async id => { if (await openCharacter(id)) openDrawer("info-panel"); },
      xiaoji: () => openLazily("/ui/xiaoji.js", module => module.greet(host)),
      guide: character => openLazily("/ui/preview.js", module => module.openPreview(host, character)),
      list: () => go("list"), update: () => go("page", "about") } };
}
/** Her standing picture for the home: the calm one from her stage set, when there is one. */
async function homePortrait(character, { original = false, thumbnail = false, full = false } = {}) {
  let small = "";
  try {
    const look = !original && wardrobe?.current(character.character_id);
    if (look) return wardrobe.image(look, thumbnail);
    small = wardrobe?.neutralImage(character.character_id, thumbnail ? "thumbnail" : "portrait") || "";
    if (small && (!full || thumbnail)) return small;
    const manifest = await loadExpressionManifest(character);
    const presentation = manifest.expressions?.neutral?.presentation || Object.values(manifest.expressions || {})[0]?.presentation;
    return plain(presentation?.stageAssetPath) || small;
  } catch { return small; }
}
let proactiveWriting = "";

const stageActorAnchorCache = new Map();
function applyStageActorAnchor(node) {
  if (!node) return;
  const characterId = plain(node.dataset.expressionCharacterId);
  const src = node.getAttribute("src") || "";
  if (!characterId || !src || node.hidden) return;
  const key = node.dataset.presentationId?.startsWith("look-") ? node.dataset.presentationId : characterId;
  if (placePortrait(node, characterId, key === characterId ? "" : key, "solo")) return;
  const cached = stageActorAnchorCache.get(key);
  if (cached !== undefined) {
    node.style.setProperty("--actor-anchor-x", cached.toFixed(3));
    node.dataset.actorAnchor = cached.toFixed(3);
    return;
  }
  node.style.setProperty("--actor-anchor-x", "0.5");
  node.dataset.actorAnchor = "0.5";
  measureStageActorAnchor(src).then((anchor) => {
    stageActorAnchorCache.set(key, anchor);
    const current = $("stage-character-art");
    if (current && current.getAttribute("src") === src && plain(current.dataset.expressionCharacterId) === characterId && !current.hidden) {
      current.style.setProperty("--actor-anchor-x", anchor.toFixed(3));
      current.dataset.actorAnchor = anchor.toFixed(3);
    }
  });
}
function measureStageActorAnchor(src) {
  return new Promise((resolve) => {
    const image = new Image();
    image.decoding = "async";
    image.onload = () => {
      try {
        const width = 124;
        const height = Math.max(1, Math.round(width * image.naturalHeight / Math.max(1, image.naturalWidth)));
        const canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        const context = canvas.getContext("2d", { willReadFrequently: true });
        if (!context) return resolve(0.5);
        context.drawImage(image, 0, 0, width, height);
        const top = Math.round(height * 0.12);
        const band = Math.max(1, Math.round(height * 0.55) - top);
        const data = context.getImageData(0, top, width, band).data;
        let total = 0;
        let weighted = 0;
        for (let index = 3; index < data.length; index += 4) {
          const alpha = data[index];
          if (alpha > 128) {
            const x = ((index - 3) / 4) % width;
            total += alpha;
            weighted += alpha * (x + 0.5);
          }
        }
        resolve(total ? Math.min(0.7, Math.max(0.3, weighted / total / width)) : 0.5);
      } catch { resolve(0.5); } // 画布被污染（跨源）或任何错误都退回居中
    };
    image.onerror = () => resolve(0.5);
    void setImage(image, src);
  });
}

// 场景背景、换场和舞台控件在 ui/scene.js，第一次面对面时才加载。
let scenery = null, sceneryLoading = null;
function sceneKey() {
  const key = state.scene?.visual_key;
  return /^[a-z_]{1,24}$/.test(key || "") ? key : "generic";
}
function currentMotionLevel() { return document.documentElement.dataset.motionLevel || "auto"; }
function loadScenery() {
  if (sceneryLoading) return sceneryLoading;
  // Hide stage controls until both layout and dialogue are ready.
  const surface = $("in-person-surface");
  const cover = $("scene-opening") || h("div.scene-opening", { id: "scene-opening", role: "status" });
  cover.replaceChildren(h("span.loader", { "aria-hidden": "true" }), "正在准备场景…");
  surface.classList.add("preparing-scene");
  if (!cover.isConnected) surface.append(cover);
  sceneryLoading = Promise.all([import("/ui/scene.js"), loadStyles("/ui/scene.css")]).then(async ([module]) => {
    scenery = await module.mountScene(host, { speaking: stageSpeaking, busy: stageBusy });
    cover.remove();
    surface.classList.remove("preparing-scene");
    syncScenery();
  }).catch(() => {
    sceneryLoading = null;
    cover.replaceChildren(h("strong", {}, "场景没有加载出来"),
      h("button.btn.primary", { onclick: () => void loadScenery() }, "重新加载场景"),
      h("button.btn", { onclick: () => go("home") }, "返回首页"));
  });
  return sceneryLoading;
}
function syncScenery() {
  const visible = $("chat-app").dataset.channel === "in_person";
  if (visible && !scenery) return void loadScenery();
  scenery?.show(visible);
}
function cancelSnowScenePresentation() { scenery?.finish(); }
function suppressArrivalDuplicateNotice() { return true; }
function stageSpeaking() {
  return Boolean($("stage-speech").matches(".is-typing, .is-revealing") || presentationFor() || state.completedPresentationByCharacter.get(state.selected));
}
function stageBusy() {
  const pending = typingStateFor();
  return stageSpeaking() || pending?.channel === "in_person" && ["connecting", "typing", "arrival", "segment", "waiting", "presenting"].includes(pending.phase);
}
function syncStageQuickMenu() {
  const queue = presentationFor(), streaming = state.streamingPresentationByCharacter.get(state.selected);
  scenery?.controls({ skippable: Boolean($("stage-speech").matches(".is-typing, .is-revealing") || snowFeatureLogic?.reading.active() || queue || streaming?.receivedCount > streaming?.visibleCount) });
}

function bodyIsVisible(node) {
  if (!node?.isConnected || node.closest("[hidden], [inert]") || document.hidden) return false;
  if (getComputedStyle(node).visibility !== "visible") return false;
  const bounds = node.getBoundingClientRect();
  const clip = node.closest("#timeline")?.getBoundingClientRect() || { left: 0, top: 0, right: innerWidth, bottom: innerHeight };
  return bounds.width > 0 && bounds.height > 0 && bounds.right > Math.max(0, clip.left) && bounds.left < Math.min(innerWidth, clip.right)
    && bounds.bottom > Math.max(0, clip.top) && bounds.top < Math.min(innerHeight, clip.bottom);
}
function recordReplyPaint(requestId, node) {
  const timing = replyTiming(requestId);
  if (!timing || timing.firstEffectiveAt || !bodyIsVisible(node)) return;
  const stage = node.id === "stage-speech";
  const stageMessage = () => {
    const message = latestInPersonMessage("assistant");
    return message?.requestId === requestId && state.typewriter.key === speechTypewriterKey(message) ? message : null;
  };
  if (stage && !stageMessage()) return;
  // First glyph paint measures rendering; a full confirmed speech block measures an…
  requestAnimationFrame(() => {
    if (timing.firstEffectiveAt || !bodyIsVisible(node)) return;
    const message = stage ? stageMessage() : null;
    if (stage && !message) return;
    const firstSpeech = stage ? visibleBlocksFor(message).find(block => block.type === "speech" && plain(block.text).trim()) : null;
    const effective = !stage || Boolean(firstSpeech && (snowFeatureLogic?.reading.owns(speechTypewriterKey(message))
      ? node.textContent.trim() : node.textContent.startsWith(plain(firstSpeech.text).trim())));
    let changed = false;
    if (!timing.firstPaintAt) {
      timing.firstPaintAt = performance.now();
      timing.firstNaturalWaitMs = timing.naturalWaitMs;
      changed = true;
    }
    if (effective) { timing.firstEffectiveAt = performance.now(); changed = true;
      featureEmit("reply-presented", { characterId: timing.characterId, messageId: timing.messageId, requestId }); }
    if (changed && timing.completedAt) document.dispatchEvent(new CustomEvent("project-snow:reply-visible", { detail: anonymousTiming(timing) }));
  });
}
let replyVisibilityFrame = 0;
function sampleVisibleReplyPaints() {
  if (document.hidden || replyVisibilityFrame) return;
  replyVisibilityFrame = requestAnimationFrame(() => {
    replyVisibilityFrame = 0;
    const pending = new Map([...state.replyTimingByRequest].filter(([, timing]) => !timing.firstEffectiveAt && timing.characterId === state.selected && timing.messageId)
      .map(([requestId, timing]) => [timing.messageId, requestId]));
    if (!$("text-surface").hidden) {
      for (const node of $("timeline").querySelectorAll(".message.assistant[data-message-id]")) {
        const requestId = pending.get(node.dataset.messageId);
        if (requestId) recordReplyPaint(requestId, node.querySelector(".message-content-stack"));
      }
    } else {
      const message = latestInPersonMessage("assistant");
      const speech = $("stage-speech");
      if (pending.has(message?.id) && speech.textContent && !speech.classList.contains("is-typing")) recordReplyPaint(message.requestId, speech);
    }
  });
}
async function waitForNaturalReply(requestId, signal) {
  const timing = replyTiming(requestId);
  if (!timing || timing.presented) return;
  const remaining = remainingNaturalWait(timing.sentAt, performance.now(), quietPresentation() || timing.skip);
  if (remaining) {
    const started = performance.now();
    // Small slices allow a live reduced-motion change or fast-forward to finish…
    try {
      while (!quietPresentation() && !timing.skip && remainingNaturalWait(timing.sentAt, performance.now()) > 0) {
        await abortableDelay(Math.min(32, remainingNaturalWait(timing.sentAt, performance.now())), signal);
      }
    } finally { timing.naturalWaitMs += performance.now() - started; }
  }
  timing.presented = true;
}
// Stop before delivery, reveal after.
function syncFastForward() {
  const button = $("fast-forward-reply"), stop = $("stop-waiting"), channel = currentThread()?.channel || "text";
  const typing = typingStateFor(), pending = typing?.channel === channel ? typing : null;
  const queue = presentationFor();
  const streaming = state.streamingPresentationByCharacter.get(state.selected);
  const revealing = !$("in-person-surface").hidden && (state.typewriter.fullText || snowFeatureLogic?.reading.active()) && latestInPersonMessage("assistant");
  const received = featureEnabled("chat_latency_v2") && Boolean(queue || revealing || state.completedPresentationByCharacter.has(state.selected) || streaming?.receivedCount > streaming?.visibleCount);
  button.hidden = !received || channel === "in_person"; // Face to face, the dialogue box has its own button for this.
  stop.hidden = !pending || received || ["waiting", "arrival", "presenting"].includes(pending.phase);
  stop.closest(".request-status-row").hidden = button.hidden && stop.hidden && !$("request-status").textContent.trim();
  syncStageQuickMenu();
}
function finishReceivedPresentation() {
  if (!document.hidden && !$("in-person-surface").hidden && snowFeatureLogic?.reading.skip()) { syncFastForward(); return; }
  flushCommunicatorPresentation();
  const currentTiming = replyTiming(typingStateFor()?.requestId);
  if (currentTiming) currentTiming.skip = true;
  const queue = presentationFor();
  if (queue) {
    queue.skip = true;
    queue.visibleCount = queue.blocks.length;
    const timing = replyTiming(queue.requestId);
    if (timing) timing.skip = true;
    renderTimeline();
  }
  if (state.typewriter.fullText) finishTypewriter(state.typewriter.key, state.typewriter.fullText);
  syncFastForward();
}
async function deliverCompletedReply(characterId, requestId, message, visibleCount = 0) {
  if (featureEnabled("chat_latency_v2") && message.communicationChannel === "text") {
    state.readyReplyIds.delete(message.id);
    if (state.streamingPresentationByCharacter.get(characterId)?.requestId === requestId) {
      state.streamingPresentationByCharacter.delete(characterId);
    }
    const queue = enqueueCommunicatorReply(characterId, requestId, message, { terminal: true });
    return queue.done;
  }
  const ready = { requestId, messageId: message.id, visibleCount, controller: new AbortController() };
  state.completedPresentationByCharacter.set(characterId, ready);
  syncFastForward();
  try {
    await waitForNaturalReply(requestId, ready.controller.signal);
    state.readyReplyIds.delete(message.id);
    if (!ownsTypingState(characterId, requestId)) return;
    await presentAssistantTurn(characterId, requestId, message, { visibleCount });
  } catch (error) {
    if (error?.name !== "AbortError") {
      cancelPresentationQueue(characterId, requestId, { render: false });
      showBanner("回复收到了，打开回看就能看到。");
    }
  } finally {
    state.readyReplyIds.delete(message.id);
    if (state.completedPresentationByCharacter.get(characterId) === ready) state.completedPresentationByCharacter.delete(characterId);
    clearTypingState(characterId, requestId);
    if (state.selected === characterId) renderAll();
    syncFastForward(); updateComposerAvailability();
  }
}
function prepareSurfaceMotion(channel) {
  const previous = $("chat-app").dataset.channel;
  if (previous === channel) return null;
  surfaceMotion.cancel();
  if (!(featureEnabled("motion_v2") || sceneActionsV2Enabled()) || quietPresentation()) return null;
  const outgoing = $(previous === "in_person" ? "in-person-surface" : "text-surface");
  if (!outgoing || outgoing.hidden) return null;
  const bounds = outgoing.getBoundingClientRect();
  const parent = outgoing.parentElement.getBoundingClientRect();
  const snapshot = outgoing.cloneNode(true);
  snapshot.removeAttribute("id");
  snapshot.querySelectorAll("[id]").forEach(node => node.removeAttribute("id"));
  snapshot.classList.add("surface-transition-snapshot");
  snapshot.inert = true;
  snapshot.setAttribute("aria-hidden", "true");
  Object.assign(snapshot.style, { top: `${bounds.top - parent.top}px`, left: `${bounds.left - parent.left}px`, width: `${bounds.width}px`, height: `${bounds.height}px` });
  outgoing.parentElement.append(snapshot);
  surfaceMotion.cleanup(() => snapshot.remove());
  return snapshot;
}
function animateSurface(channel, snapshot) {
  if (!snapshot) return;
  const incoming = $(channel === "in_person" ? "in-person-surface" : "text-surface");
  const distance = document.documentElement.dataset.motionLevel === "light" ? 0 : channel === "in_person" ? 14 : -14;
  const options = { duration: PRESENTATION_TIMING.mode, easing: "cubic-bezier(.22,.72,.24,1)", fill: "both" };
  void Promise.all([
    surfaceMotion.play(snapshot, [{ opacity: 1, transform: "translateY(0)" }, { opacity: 0, transform: `translateY(${-distance}px)` }], options),
    surfaceMotion.play(incoming, [{ opacity: 0, transform: `translateY(${distance}px)` }, { opacity: 1, transform: "translateY(0)" }], options),
  ]).finally(() => snapshot.remove());
}
const TYPEWRITER_TARGET_STEPS = 90;
const TYPEWRITER_MAX_DURATION_MS = 5200;
function codePointOf(value) { return plain(value).codePointAt(0) || 0; }
function isRegionalIndicator(value) {
  const point = codePointOf(value);
  return point >= 0x1f1e6 && point <= 0x1f1ff;
}
function isEmojiModifier(value) {
  const point = codePointOf(value);
  return point >= 0x1f3fb && point <= 0x1f3ff;
}
function isVariationSelector(value) {
  const point = codePointOf(value);
  return point >= 0xfe00 && point <= 0xfe0f || point >= 0xe0100 && point <= 0xe01ef;
}
function isEmojiTag(value) {
  const point = codePointOf(value);
  return point >= 0xe0020 && point <= 0xe007f;
}
function isCombiningMark(value) { return /^\p{Mark}$/u.test(value); }
function fallbackGraphemeSegments(value) {
  const codePoints = Array.from(plain(value));
  const segments = [];
  let current = "";
  for (const codePoint of codePoints) {
    if (!current) {
      current = codePoint;
      continue;
    }
    const currentCodePoints = Array.from(current);
    const attach = isCombiningMark(codePoint)
      || isVariationSelector(codePoint)
      || isEmojiModifier(codePoint)
      || isEmojiTag(codePoint)
      || codePoint === "\u200d"
      || current.endsWith("\u200d")
      || current === "\r" && codePoint === "\n"
      || isRegionalIndicator(codePoint) && currentCodePoints.length === 1 && isRegionalIndicator(currentCodePoints[0]);
    if (attach) current += codePoint;
    else {
      segments.push(current);
      current = codePoint;
    }
  }
  if (current) segments.push(current);
  return segments;
}
function graphemeSegments(value) {
  const text = plain(value);
  const Segmenter = globalThis.Intl?.Segmenter;
  if (typeof Segmenter === "function") {
    try {
      return Array.from(new Segmenter(undefined, { granularity: "grapheme" }).segment(text), (entry) => entry.segment);
    } catch { /* Fall through to the compatibility segmenter. */ }
  }
  return fallbackGraphemeSegments(text);
}
function typewriterDelayAfter(character, nextCharacter = "", previousCharacter = "") {
  const nextIsCloser = /[”’」』】》）)]/.test(nextCharacter);
  if (character.includes("\n")) return 180;
  if (character === "…" && nextCharacter === "…") return 24;
  if (character === "…" || /[。！？!?]/.test(character)) return nextIsCloser ? 24 : 320;
  if (/[”’」』】》）)]/.test(character) && /[。！？!?…]/.test(previousCharacter)) return 320;
  if (/[；;]/.test(character)) return 220;
  if (/[，,、：:]/.test(character)) return 110;
  return 24;
}
function typewriterRevealPlan(graphemes, startIndex = 0) {
  const remaining = Math.max(0, graphemes.length - startIndex);
  if (!remaining) return { initialDelay: 0, steps: [] };
  const batchSize = Math.max(1, Math.ceil(remaining / TYPEWRITER_TARGET_STEPS));
  const steps = [];
  let index = startIndex;
  while (index < graphemes.length) {
    const limit = Math.min(graphemes.length, index + batchSize);
    let end = limit;
    for (let cursor = index; cursor < limit; cursor += 1) {
      const pause = typewriterDelayAfter(
        graphemes[cursor],
        graphemes[cursor + 1] || "",
        graphemes[cursor - 1] || "",
      );
      if (pause > 24) {
        end = cursor + 1;
        break;
      }
    }
    const last = end - 1;
    steps.push({
      end,
      delayAfter: typewriterDelayAfter(
        graphemes[last],
        graphemes[end] || "",
        graphemes[last - 1] || "",
      ),
    });
    index = end;
  }
  const rawDuration = 24 + steps.slice(0, -1).reduce((total, step) => total + step.delayAfter, 0);
  const scale = Math.min(1, (featureEnabled("chat_latency_v2") ? 2400 : TYPEWRITER_MAX_DURATION_MS) / Math.max(1, rawDuration));
  return {
    initialDelay: Math.max(1, Math.round(24 * scale)),
    steps: steps.map((step, index) => ({
      ...step,
      delayAfter: index === steps.length - 1 ? 0 : Math.max(1, Math.round(step.delayAfter * scale)),
    })),
  };
}
function requestDelay(requestId, salt, minimum, maximum) {
  const value = `${plain(requestId)}:${plain(salt)}`;
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  const span = Math.max(0, maximum - minimum);
  return minimum + ((hash >>> 0) % (span + 1));
}
function normalizedSearch(value) {
  return plain(value).toLocaleLowerCase("zh-CN").replace(/[\s'·-]/g, "");
}
const CHAT_STREAM_TIMEOUT_MS = 165000;
const LOCAL_PINYIN_TOKENS = {
  "78aa7ab99154": ["yqe", "yiqieer"],
  "d5ecfceba959": ["klrn", "keluoruina"],
  "25b23cb64398": ["kxy", "kaixiya"],
  "6455a5dcff6a": ["bb", "bubu"],
  "41b7444e39cc": ["nld", "nailide"],
  "4370a74d6fda": ["nt", "nita"],
  "9f5804761c56": ["akxy", "ankaxiya"],
  "43f05917bfa1": ["ey", "enya"],
  "921f9ef0cc4e": ["q", "qing", "mlq", "minglaiqing"],
  "6862c43d2ac9": ["mxe", "maoxier"],
  "8d5b5c3912bb": ["qn", "qinnuo", "qin nuo"],
  "85b205f6f623": ["srs", "seruisi"],
  "702f4375675b": ["my", "mia", "miya"],
  "cf0569ac6de9": ["y", "yao"],
  "447ed3c401c9": ["ly", "longyan"],
  "a2ffc5b44d7f": ["fty", "futiya"],
  "1b0a6b35719a": ["fn", "fenni"],
  "673ba6851b05": ["ts", "taisi", "tess", "taisiketejin"],
  "daab0f4cceb4": ["mla", "molian"],
  "5157b8972632": ["wdy", "weidiya"],
  "98322bd505f4": ["cx", "chenxing"],
  "ca0144ccd81b": ["lf", "lifu"],
};
const localDayFormatter = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Hong_Kong", year: "numeric", month: "2-digit", day: "2-digit",
});
function localDayKey(timestamp = Date.now()) {
  const parts = localDayFormatter.formatToParts(new Date(timestamp));
  const values = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${values.year}-${values.month}-${values.day}`;
}
function newConversationSegment() { return id(); }

async function api(path, options = {}) {
  return publicHttp.request(path, options);
}

function openDB() {
  if (dbPromise) return dbPromise;
  dbPromise = new Promise((resolve, reject) => {
    let request;
    try {
      request = indexedDB.open(storageName(dbName), dbVersion);
    } catch (error) {
      reject(error);
      return;
    }
    request.onupgradeneeded = (event) => {
      const db = request.result;
      const transaction = request.transaction;
      const threads = db.objectStoreNames.contains("threads")
        ? transaction.objectStore("threads")
        : db.createObjectStore("threads", { keyPath: "characterId" });
      if (!db.objectStoreNames.contains("app_state")) db.createObjectStore("app_state", { keyPath: "key" });
      const messages = db.objectStoreNames.contains("messages")
        ? transaction.objectStore("messages")
        : db.createObjectStore("messages", { keyPath: "id" });
      if (!messages.indexNames.contains("by_character_created")) {
        messages.createIndex("by_character_created", ["characterId", "createdAt"], { unique: false });
      }
      if (!messages.indexNames.contains("by_character_segment_created")) {
        messages.createIndex("by_character_segment_created", ["characterId", "conversationSegmentId", "createdAt"], { unique: false });
      }
      if (Number(event.oldVersion || 0) < 4) {
        const cursorRequest = threads.openCursor();
        cursorRequest.onsuccess = () => {
          const cursor = cursorRequest.result;
          if (!cursor) return;
          const record = cursor.value || {};
          const legacyMessages = Array.isArray(record.messages) ? record.messages : [];
          for (const message of legacyMessages) {
            const normalized = normalizeMessage({ ...message, characterId: message.characterId || message.character_id || record.characterId });
            messages.put(normalized);
          }
          const metadata = { ...record, messageCount: legacyMessages.length };
          delete metadata.messages;
          cursor.update(metadata);
          cursor.continue();
        };
      }
    };
    request.onsuccess = () => {
      const db = request.result;
      db.onversionchange = () => {
        db.close();
        dbPromise = null;
      };
      resolve(db);
    };
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error("indexeddb_blocked"));
  }).catch(() => {
    useMemoryStorage();
    return null;
  });
  return dbPromise;
}
function safeExternalUrl(value) {
  try {
    const url = new URL(plain(value));
    return url.protocol === "https:" ? url.href : "";
  } catch { return ""; }
}
async function storeGet(storeName, key) {
  const db = await openDB();
  if (!db) return state.memoryStores[storeName]?.get(key) || null;
  try {
    return await new Promise((resolve, reject) => {
    const request = db.transaction(storeName, "readonly").objectStore(storeName).get(key);
    request.onsuccess = () => resolve(request.result || null);
    request.onerror = () => reject(request.error);
    });
  } catch {
    useMemoryStorage();
    return state.memoryStores[storeName]?.get(key) || null;
  }
}
async function storeAll(storeName) {
  const db = await openDB();
  if (!db) return [...(state.memoryStores[storeName]?.values() || [])];
  try {
    return await new Promise((resolve, reject) => {
    const request = db.transaction(storeName, "readonly").objectStore(storeName).getAll();
    request.onsuccess = () => resolve(request.result || []);
    request.onerror = () => reject(request.error);
    });
  } catch {
    useMemoryStorage();
    return [...(state.memoryStores[storeName]?.values() || [])];
  }
}
async function storePut(storeName, value) {
  if (state.writerReady && !state.writerOwned) return;
  const key = storeName === "messages" ? value.id : storeName === "app_state" ? value.key : value.characterId;
  state.memoryStores[storeName]?.set(key, structuredClone(value));
  const db = await openDB();
  if (!db) return;
  try {
    await new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, "readwrite");
      tx.objectStore(storeName).put(value);
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error || new Error("indexeddb_write_aborted"));
    });
  } catch {
    useMemoryStorage();
  }
}
async function storeDelete(storeName, key) {
  if (state.writerReady && !state.writerOwned) return;
  state.memoryStores[storeName]?.delete(key);
  const db = await openDB();
  if (!db) return;
  try {
    await new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, "readwrite");
      tx.objectStore(storeName).delete(key);
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error || new Error("indexeddb_delete_aborted"));
    });
  } catch {
    useMemoryStorage();
  }
}

async function messageCount(characterId) {
  const db = await openDB();
  if (!db) {
    return [...state.memoryStores.messages.values()].filter((message) => message.characterId === characterId).length;
  }
  try {
    return await new Promise((resolve, reject) => {
      const index = db.transaction("messages", "readonly").objectStore("messages").index("by_character_created");
      const request = index.count(IDBKeyRange.bound([characterId, 0], [characterId, Number.MAX_SAFE_INTEGER]));
      request.onsuccess = () => resolve(Number(request.result || 0));
      request.onerror = () => reject(request.error);
    });
  } catch {
    useMemoryStorage();
    return [...state.memoryStores.messages.values()].filter((message) => message.characterId === characterId).length;
  }
}

function markMessageEntrySeen(message) {
  state.seenMessageEntries.add(message);
  state.paintedMessageIds.add(message.id);
  while (state.paintedMessageIds.size > 1000) state.paintedMessageIds.delete(state.paintedMessageIds.values().next().value);
}
function rememberStoredMessage(message) {
  const normalized = normalizeMessage(message);
  markMessageEntrySeen(normalized);
  state.persistedMessages.set(normalized.id, JSON.stringify(normalized));
  state.memoryStores.messages.set(normalized.id, structuredClone(normalized));
  return normalized;
}
async function loadMessagePage(characterId, { before = Number.MAX_SAFE_INTEGER, limit = 60 } = {}) {
  const memoryPage = () => [...state.memoryStores.messages.values()]
    .filter((message) => message.characterId === characterId && beforeMessageCursor(message, before))
    .sort((a, b) => compareMessageCursor(b, a)).slice(0, limit).reverse().map(rememberStoredMessage);
  const db = await openDB();
  if (!db) return memoryPage();
  try {
    return await new Promise((resolve, reject) => {
    const values = [];
    const index = db.transaction("messages", "readonly").objectStore("messages").index("by_character_created");
    const timestamp = typeof before === "number" ? before : before.createdAt;
    const upper = Math.max(0, Math.min(Number.MAX_SAFE_INTEGER, timestamp));
    // Include a composite cursor's timestamp: the primary key breaks ties without…
    const range = IDBKeyRange.bound([characterId, 0], [characterId, upper], false, typeof before === "number" && timestamp < Number.MAX_SAFE_INTEGER);
    const request = index.openCursor(range, "prev");
    request.onsuccess = () => {
      const cursor = request.result;
      if (!cursor || values.length >= limit) {
        resolve(values.reverse().map(rememberStoredMessage));
        return;
      }
      if (beforeMessageCursor(cursor.value, before)) values.push(cursor.value);
      cursor.continue();
    };
    request.onerror = () => reject(request.error);
    });
  } catch {
    useMemoryStorage();
    return memoryPage();
  }
}

async function deleteMessagesForCharacter(characterId) {
  for (const [key, message] of state.memoryStores.messages) {
    if (message.characterId === characterId) state.memoryStores.messages.delete(key);
  }
  const db = await openDB();
  if (!db) return;
  try {
    await new Promise((resolve, reject) => {
      const tx = db.transaction("messages", "readwrite");
      const index = tx.objectStore("messages").index("by_character_created");
      const request = index.openKeyCursor(IDBKeyRange.bound([characterId, 0], [characterId, Number.MAX_SAFE_INTEGER]));
      request.onsuccess = () => {
        const cursor = request.result;
        if (!cursor) return;
        tx.objectStore("messages").delete(cursor.primaryKey);
        cursor.continue();
      };
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error || new Error("indexeddb_delete_aborted"));
    });
  } catch {
    useMemoryStorage();
  }
}

function normalizeBlocks(blocks, channel, fallback = "") {
  const allowed = channel === "text" ? new Set(["message", "sticker"]) : new Set(["speech", "action"]);
  let normalized = Array.isArray(blocks) ? blocks
    .filter((item) => item && allowed.has(item.type) && (item.type === "sticker" || plain(item.text).trim()))
    .slice(0, 8)
    .map((item) => item.type === "sticker"
      ? { type: "sticker", assetId: plain(item.assetId || item.asset_id), asset_id: plain(item.assetId || item.asset_id), caption: plain(item.caption).trim().slice(0, 120), src: plain(item.src), displaySrc: plain(item.displaySrc || item.display_src), thumbnailSrc: plain(item.thumbnailSrc || item.thumbnail_src), animated: Boolean(item.animated), displayAnimated: Boolean(item.displayAnimated ?? item.display_animated ?? item.animated) }
      : { type: item.type, text: plain(item.text).trim() }) : [];
  if (channel === "text" && normalized.length) {
    normalized = [
      ...normalized.filter((item) => item.type !== "sticker"),
      ...normalized.filter((item) => item.type === "sticker").slice(0, 1),
    ];
  }
  if (!normalized.length && plain(fallback).trim()) normalized.push({ type: channel === "text" ? "message" : "speech", text: plain(fallback).trim() });
  return normalized;
}
function renderBlocksText(blocks) { return (blocks || []).map((block) => block.text).filter(Boolean).join("\n"); }
function wireBlocks(blocks) {
  return (blocks || []).map((block) => block.type === "sticker"
    ? { type: "sticker", asset_id: plain(block.assetId || block.asset_id), caption: plain(block.caption).slice(0, 120) }
    : { type: block.type, text: plain(block.text).trim() });
}
function normalizeMessage(message) {
  const channel = (message.communicationChannel || message.communication_channel) === "in_person" ? "in_person" : "text";
  const blocks = normalizeBlocks(message.contentBlocks || message.content_blocks, channel, message.content || "");
  const role = message.role === "assistant" ? "assistant" : "user";
  const storedDisplayBlocks = message.displayBlocks || message.display_blocks;
  const displayBlocks = message.committedBlocks?.length ? blocks : role === "assistant"
    ? deriveDisplayBlocks(storedDisplayBlocks ? normalizeBlocks(storedDisplayBlocks, channel) : blocks, channel)
    : blocks;
  const rawCreatedAt = message.createdAt ?? message.created_at;
  const parsedCreatedAt = Number(rawCreatedAt);
  const hasCreatedAt = Number.isFinite(parsedCreatedAt) && parsedCreatedAt > 0;
  return {
    id: message.id || id(),
    characterId: plain(message.characterId || message.character_id),
    role,
    content: renderBlocksText(blocks),
    ...(role === "user" && message.imageAttached === true && {imageAttached:true}),
    contentBlocks: blocks,
    displayBlocks,
    communicationChannel: channel,
    expressionState: normalizeExpressionState(
      message.expressionState ?? message.expression_state,
      channel,
    ),
    stageMotion: normalizeStageMotion(message.stageMotion ?? message.stage_motion, channel),
    performanceId: normalizePerformanceId(message.performanceId ?? message.performance_id, channel),
    createdAt: hasCreatedAt ? parsedCreatedAt : Date.now(),
    ...(message.voiceProof ? { voiceProof: plain(message.voiceProof).slice(0, 40) } : {}),
    ...(role === "assistant" && Number.isInteger(message.bubbles) && message.bubbles > 0 && message.bubbles <= 8
      ? { bubbles: message.bubbles } : {}),
    ...((message.replyAs || message.reply_as) === "voice" ? { replyAs: "voice" } : {}),
    createdAtEstimated: Boolean(message.createdAtEstimated || message.created_at_estimated || !hasCreatedAt),
    status: ["sent", "pending", "failed"].includes(message.status) ? message.status : "sent",
    requestId: plain(message.requestId || message.request_id),
    movementLocationId: plain(message.movementLocationId || message.movement_location_id),
    requestSnapshot: message.requestSnapshot && typeof message.requestSnapshot === "object"
      ? structuredClone(message.requestSnapshot)
      : null,
    errorCode: message.errorCode || "",
    partial: Boolean(message.partial),
    committedBlocks: Array.isArray(message.committedBlocks) ? message.committedBlocks : [],
    errorStage: normalizedErrorStage(message.errorStage || message.error_stage),
    source: message.source || "chat",
    ...(role === "assistant" && message.imported === true ? { imported: true } : {}),
    ...(message.encounter ? { encounter: true } : {}),
    ...(message.dialogueLink && { dialogueLink: plain(message.dialogueLink).slice(0, 768) }),
    evidenceSources: Array.isArray(message.evidenceSources || message.evidence_sources)
      ? (message.evidenceSources || message.evidence_sources).slice(0, 8).map(source => ({
        document_id: plain(source.document_id).slice(0, 160), title: plain(source.title).slice(0, 160), source_type: plain(source.source_type).slice(0, 160),
      })).filter(source => source.title || source.document_id) : [],
    conversationSegmentId: plain(message.conversationSegmentId || message.conversation_segment_id),
    usage: message.usage && typeof message.usage === "object" ? { ...message.usage } : null,
    extraUsage: Array.isArray(message.extraUsage) ? structuredClone(message.extraUsage) : [],
    movementStatus: message.movementStatus && typeof message.movementStatus === "object"
      ? structuredClone(message.movementStatus)
      : message.movement_status && typeof message.movement_status === "object"
        ? structuredClone(message.movement_status)
        : null,
  };
}
function normalizeThread(record, characterId) {
  const segmentId = plain(record?.conversationSegmentId) || id();
  const normalizedMessages = (record?.messages || []).map((message) => normalizeMessage({
    ...message,
    characterId: message.characterId || message.character_id || characterId,
    conversationSegmentId: message.conversationSegmentId || message.conversation_segment_id || segmentId,
  }));
  // Loaded history, including legacy embedded rows, is already established content…
  normalizedMessages.forEach(markMessageEntrySeen);
  return {
    characterId,
    historyEpoch: state.historyEpoch,
    messages: normalizedMessages,
    historyPins: { ...record?.historyPins },
    memorySince: record?.dayChoice === "start_today" ? record.localDayKey : plain(record?.memorySince),
    summary: plain(record?.summary),
    channel: record?.channel === "in_person" ? "in_person" : "text",
    turnCount: Number(record?.turnCount || 0),
    summarizedThroughMessageId: plain(record?.summarizedThroughMessageId),
    summarizedThroughTurnCount: Number(record?.summarizedThroughTurnCount || 0),
    summaryRequestId: plain(record?.summaryRequestId),
    summaryCheckpointMessageId: plain(record?.summaryCheckpointMessageId),
    summaryUpdatedAt: Number(record?.summaryUpdatedAt || 0),
    conversationSegmentId: segmentId,
    localDayKey: plain(record?.localDayKey),
    continuityDecision: ["continue_previous", "start_today"].includes(record?.continuityDecision) ? record.continuityDecision : "",
    pendingTopics: Array.isArray(record?.pendingTopics) ? record.pendingTopics.map(plain).slice(0, 12) : [],
    dayChoice: ["continue_previous", "start_today"].includes(record?.dayChoice) ? record.dayChoice : "",
    previousDay: record?.previousDay?.conversationSegmentId ? structuredClone(record.previousDay) : null,
    lastActiveAt: Number(record?.lastActiveAt || 0),
    legacyStatePackage: plain(record?.statePackage),
    messageCount: Number(record?.messageCount || normalizedMessages.length),
    hasOlderMessages: Boolean(record?.hasOlderMessages),
  };
}
async function dbGetThread(characterId, initialLimit = 60) {
  if (state.threads.has(characterId)) {
    const cached = state.threads.get(characterId);
    if (initialLimit > cached.messages.length && cached.hasOlderMessages) {
      cached.messages = await loadMessagePage(characterId, { limit: initialLimit });
      cached.hasOlderMessages = cached.messages.length < Number(cached.messageCount || 0);
    }
    return cached;
  }
  const record = await storeGet("threads", characterId);
  const persistedCount = await messageCount(characterId);
  const storedMessages = persistedCount
    ? await loadMessagePage(characterId, { limit: initialLimit })
    : (record?.messages || []);
  const thread = normalizeThread({ ...record, messages: storedMessages, messageCount: persistedCount || storedMessages.length }, characterId);
  thread.hasOlderMessages = (persistedCount || storedMessages.length) > storedMessages.length;
  state.threads.set(characterId, thread);
  return thread;
}
// A settled reply and its unread bubbles share one durable commit, including
// when the user has already left the room. Never count a provisional write.
function dbPutThread(thread, options = {}) {
  const fresh = message => newDeviceReplies.has(message);
  if (!thread.messages.some(fresh)) return persistThread(thread, options);
  const appState = [...(options.appState || [])];
  return persistUnread(thread.characterId, () => thread.messages.filter(fresh), appState,
    () => persistThread(thread, { ...options, appState }), thread.historyEpoch);
}
// A confirmed local reply and a cloud delta both commit their count with the row.
function persistUnread(id, messages, appState, save, epoch = state.historyEpoch) {
  const generation = featurePreferenceEpoch, session = state.account?.session_id;
  return queuePreferenceWrite(async () => {
    const prefs = await storeGet("app_state", "ui_preferences");
    const current = () => generation === featurePreferenceEpoch && state.historyEpoch === epoch
      && state.account?.session_id === session && state.writerOwned && !leavingSpace && !state.changingAccount;
    // A replay at the server can be the very first delivery here. A cloud
    // merge may also have saved the same final ID ahead of this queued write.
    const incoming = [];
    for (const message of messages()) {
      const stored = await storeGet("messages", message.id);
      if (stored?.status === "sent" && !stored.partial) newDeviceReplies.delete(message);
      else incoming.push(message);
    }
    if (!current()) throw new Error("history_busy");
    const added = readingRoom(id) ? 0 : incoming.reduce((n, m) => n + inboxBubbles(m), 0);
    const count = unreadCount(id, prefs || {}) + added;
    if (added) appState.push({ ...prefs, key: "ui_preferences", unread: { ...prefs?.unread, [id]: count } });
    await save(incoming);
    if (!current()) return;
    if (!added) { host.background?.readSnapshot(id, incoming)?.(); return; }
    const latest = state.featurePreferences;
    state.featurePreferences = { ...latest, unread: { ...latest?.unread, [id]: unreadCount(id, latest) + added } };
    if (readingRoom(id)) saveUnread(id);
    renderCharacters();
  });
}
async function persistThread(thread, { appState = [], replacesId = "" } = {}) {
  if (state.writerReady && !state.writerOwned) return;
  if (thread.historyEpoch !== state.historyEpoch) return;
  const epoch = state.historyEpoch;
  state.threads.set(thread.characterId, thread);
  const metadata = {
    characterId: thread.characterId,
    historyPins: thread.historyPins,
    memorySince: thread.memorySince,
    summary: thread.summary,
    channel: thread.channel,
    turnCount: thread.turnCount,
    summarizedThroughMessageId: thread.summarizedThroughMessageId,
    summarizedThroughTurnCount: thread.summarizedThroughTurnCount,
    summaryRequestId: thread.summaryRequestId,
    summaryCheckpointMessageId: thread.summaryCheckpointMessageId,
    summaryUpdatedAt: thread.summaryUpdatedAt,
    conversationSegmentId: thread.conversationSegmentId,
    localDayKey: thread.localDayKey,
    continuityDecision: thread.continuityDecision,
    pendingTopics: thread.pendingTopics,
    dayChoice: thread.dayChoice || "",
    previousDay: thread.previousDay || null,
    lastActiveAt: thread.lastActiveAt,
    messageCount: Math.max(Number(thread.messageCount || 0), thread.messages.length),
  };
  state.memoryStores.threads.set(thread.characterId, structuredClone(metadata));
  const changes = thread.messages.map((message) => ({ message, signature: JSON.stringify(message), live: newDeviceReplies.has(message) }))
    .filter(({ message, signature }) => state.persistedMessages.get(message.id) !== signature);
  if (replacesId) {
    state.persistedMessages.delete(replacesId);
    state.memoryStores.messages.delete(replacesId);
  }
  for (const { message } of changes) state.memoryStores.messages.set(message.id, structuredClone(message));
  for (const entry of appState) state.memoryStores.app_state.set(entry.key, structuredClone(entry));
  const db = await openDB();
  if (epoch !== state.historyEpoch || thread.historyEpoch !== epoch) return;
  if (!db) {
    if (replacesId) await storeDelete("messages", replacesId);
    await storePut("threads", metadata);
    await Promise.all(changes.map(({ message }) => storePut("messages", message)));
    await Promise.all(appState.map(entry => storePut("app_state", entry)));
  } else {
    try {
      await new Promise((resolve, reject) => {
        const tx = db.transaction(["threads", "messages", ...(appState.length ? ["app_state"] : [])], "readwrite");
        if (replacesId) tx.objectStore("messages").delete(replacesId);
        tx.objectStore("threads").put(metadata);
        for (const { message } of changes) tx.objectStore("messages").put(message);
        for (const entry of appState) tx.objectStore("app_state").put(entry);
        tx.oncomplete = resolve;
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error || new Error("indexeddb_write_aborted"));
      });
    } catch {
      useMemoryStorage();
    }
  }
  if (epoch === state.historyEpoch) for (const { message, signature } of changes) state.persistedMessages.set(message.id, signature);
  thread.messageCount = metadata.messageCount;
  if (epoch === state.historyEpoch) {
    for (const { message, live } of changes) featureEmit("message-saved", message, live);
    for (const entry of appState) if (entry.key.startsWith("operation_usage_v1:")) featureEmit("usage-saved", entry);
  }
}

function surfaceHistory(surface = "timeline") {
  const messages = (currentThread()?.messages || []).filter(message => !state.readyReplyIds.has(message.id));
  return surface === "timeline" ? messages.filter(message => message.communicationChannel === "text") : messages;
}
async function loadOlderMessages(surface = "timeline") {
  const thread = currentThread();
  if (!thread?.messages.length || state.historyPageLoading) return;
  if (thread.channel === "text") flushCommunicatorPresentation(thread.characterId, { render: false });
  const root = $(surface === "timeline" ? "timeline" : "transcript-content");
  const limitKey = `${surface}VisibleLimit`;
  const endKey = `${surface}EndId`;
  const previousMessages = surfaceHistory(surface);
  const windowBefore = historyWindow(previousMessages, state[endKey], state[limitKey]);
  const anchorNode = root.querySelector("[data-message-id]");
  const anchorId = anchorNode?.dataset.messageId;
  const anchorTop = anchorNode?.getBoundingClientRect().top;
  if (windowBefore.start > 0) {
    state[endKey] = previousMessages[Math.max(state[limitKey], windowBefore.end - 40) - 1]?.id || "";
  } else if (thread.hasOlderMessages) {
    state.historyPageLoading = true;
    const loadButton = $(surface === "timeline" ? "load-older-messages" : "transcript-older");
    if (loadButton) loadButton.disabled = true;
    try {
      const oldest = thread.messages.reduce((a, b) => compareMessageCursor(a, b) < 0 ? a : b);
      const older = await loadMessagePage(thread.characterId, { before: oldest, limit: 40 });
      if (thread !== currentThread()) return;
      const known = new Set(thread.messages.map(message => message.id));
      const additions = older.filter(message => !known.has(message.id));
      thread.messages = [...additions, ...thread.messages];
      thread.hasOlderMessages = additions.length > 0 && thread.messages.length < Number(thread.messageCount || 0);
      const nextMessages = surfaceHistory(surface);
      const addedCount = nextMessages.length - previousMessages.length;
      state[limitKey] = Math.min(MAX_VISIBLE_MESSAGES, state[limitKey] + addedCount);
      const nextEnd = Math.min(state[limitKey], windowBefore.end + addedCount);
      state[endKey] = nextEnd < nextMessages.length ? nextMessages[nextEnd - 1]?.id || "" : "";
    } finally {
      state.historyPageLoading = false;
      if (loadButton) loadButton.disabled = false;
    }
  } else return;
  if (surface === "timeline") renderTimeline({ preserveScroll: true });
  else renderTranscript();
  const sameAnchor = [...root.querySelectorAll("[data-message-id]")].find(node => node.dataset.messageId === anchorId);
  if (sameAnchor && anchorTop !== undefined) root.scrollTop += sameAnchor.getBoundingClientRect().top - anchorTop;
}
function loadNewerMessages(surface = "timeline", latest = false) {
  if (currentThread()?.channel === "text") flushCommunicatorPresentation(state.selected, { render: false });
  const messages = surfaceHistory(surface);
  const windowBefore = historyWindow(messages, state[`${surface}EndId`], state[`${surface}VisibleLimit`]);
  const nextEnd = latest ? messages.length : Math.min(messages.length, windowBefore.end + 40);
  state[`${surface}EndId`] = nextEnd === messages.length ? "" : messages[nextEnd - 1]?.id || "";
  if (surface === "timeline") renderTimeline({ forceScroll: latest });
  else renderTranscript();
}

function decodeStatePackage(token) {
  try {
    const encoded = token.split(".", 1)[0].replace(/-/g, "+").replace(/_/g, "/");
    const padded = encoded + "=".repeat((4 - encoded.length % 4) % 4);
    const bytes = Uint8Array.from(atob(padded), (char) => char.charCodeAt(0));
    return JSON.parse(new TextDecoder().decode(bytes));
  } catch { return {}; }
}
function dialogueV2Enabled() {
  return state.config?.capabilities?.dialogue_protocol === DIALOGUE_PROTOCOL
    && ["dialogue_domains_v2", "scene_actions_v2", "session_memory_v2"].some(featureEnabled);
}
function sceneActionsV2Enabled() {
  return dialogueV2Enabled() && featureEnabled("scene_actions_v2")
    && state.config?.capabilities?.scene_action_protocol === SCENE_PROTOCOL;
}
async function loadDialogueRecord(characterId) {
  if (!state.dialogueByCharacter.has(characterId)) {
    let stored = await storeGet("app_state", dialogueRecordKey(characterId));
    // An older v4 client can delete a character without knowing the sidecar key.
    if ((stored?.memories?.length || stored?.sessionContextPackage) && !(await messageCount(characterId))) {
      const snapshot = stored.sceneActionSnapshot;
      const metadata = snapshot ? await storeGet("threads", characterId) : null;
      const reconcilable = snapshot?.endpoint === "/public/v2/scene/action"
        && snapshot.envelope?.protocol === SCENE_PROTOCOL && snapshot.envelope.character_id === characterId
        && metadata?.conversationSegmentId === snapshot.envelope.segment_id;
      // A newly created empty thread can have its first join in flight.
      if (!reconcilable) {
        stored = { ...stored, sessionContextPackage: "", memories: (stored.memories || []).filter(
          item => item.memory?.memory_id?.startsWith("g:")), sceneActionSnapshot: null };
        if (state.writerOwned) await storePut("app_state", stored);
      }
    }
    state.dialogueByCharacter.set(characterId, stored || { key: dialogueRecordKey(characterId), characterId, sessionContextPackage: "", memories: [] });
  }
  return state.dialogueByCharacter.get(characterId);
}
let activityJournal;
const hasActivities = () => Boolean(state.config?.group_chat?.features?.activities || state.config?.local_connected || state.config?.offline_preview);
const openActivities = (options = {}) => hasActivities() && openLazily("/ui/activities.js", async module => {
  activityJournal ||= await import("/modules/activity-journal.js");
  return module.openActivities(host, options);
});
function dialogueCandidates(characterId, text = "") {
  if (!featureEnabled("session_memory_v2")) return [];
  const receipts = featureMemories(state.dialogueByCharacter.get(characterId)?.memories);
  if (activityJournal) receipts.push(...activityJournal.memoriesFor(host, characterId));
  const shared = state.config?.group_chat?.features?.shared_memory === true;
  const since = state.threads.get(characterId)?.memorySince;
  return relevantDialogueReceipts(receipts.filter(({memory:m}) => {
    if (!shared && m?.memory_id?.startsWith("g:")) return false;
    const date = m?.occurred_at || "";
    return !since || (date.length === 10 ? date : Number.isFinite(Date.parse(date)) ? localDayKey(Date.parse(date)) : "") >= since;
  }), text);
}
function dialoguePackage(thread) {
  const token = state.dialogueByCharacter.get(thread.characterId)?.sessionContextPackage || "";
  const context = decodeSidecar(token);
  const binding = decodeStatePackage(state.worldPackage || "").subject_binding;
  if (binding && context.subject_binding && binding !== context.subject_binding) return "";
  return context.segment_id === thread.conversationSegmentId && context.character_id === thread.characterId ? token : "";
}
async function commitDialogueResult(thread, result, owns = () => true, requestId = result.requestId || result.request_id) {
  if (!owns() || !state.writerOwned || thread.historyEpoch !== state.historyEpoch) return false;
  const token = plain(result.sessionContextPackage || result.session_context_package);
  const context = decodeSidecar(token);
  if (!token || token.length > 8192 || context.character_id !== thread.characterId || context.segment_id !== thread.conversationSegmentId) return false;
  const previous = await loadDialogueRecord(thread.characterId);
  if (!owns() || !state.writerOwned || thread.historyEpoch !== state.historyEpoch) return false;
  const before = decodeSidecar(previous.sessionContextPackage);
  // Revisions are local to one signed subject. A fresh, independently
  // verified world can supersede an old visitor's higher scene revision.
  // Never use that exception to accept a late reply from the old subject.
  const expected = decodeStatePackage(state.worldPackage || "").subject_binding;
  const switched = before.subject_binding && context.subject_binding && before.subject_binding !== context.subject_binding;
  if (expected && context.subject_binding && context.subject_binding !== expected || switched && !expected) return false;
  if (!switched && before.segment_id === context.segment_id && (Number(before.scene_epoch) > Number(context.scene_epoch)
    || Number(before.revision) > Number(context.revision)
    || Number(before.revision) === Number(context.revision) && previous.sessionContextPackage !== token)) return false;
  const world = plain(result.statePackage || result.state_package);
  const accepted = world ? await saveWorldPackage(world, { persist: false }) : true;
  if (!accepted || !owns() || thread.historyEpoch !== state.historyEpoch || !state.writerOwned) return false;
  const record = { ...previous, key: dialogueRecordKey(thread.characterId), characterId: thread.characterId,
    sessionContextPackage: token, memories: canRecordNotebook()
      ? featureMemories(mergeDialogueReceipts(previous.memories, result.sessionMemories || result.session_memories || []))
      : previous.memories || [] };
  const appState = [record];
  if (world) { const order = statePackageOrder(world); appState.push({ key: "world", statePackage: world, revision: order.revision, scheduleDate: order.scheduleDate }); }
  await dbPutThread(thread, { appState });
  if (!owns() || thread.historyEpoch !== state.historyEpoch || !state.writerOwned) return false;
  state.dialogueByCharacter.set(thread.characterId, record);
  featureEmit("rendezvous-settled", { requestId,
    status: result.movementStatus?.status || result.movement_status?.status || result.scene_action?.status || "completed",
    rendezvous: signedPendingRendezvous(thread.characterId).value });
  return true;
}
async function retireRejectedDialogueContext(error, thread, envelope, owns) {
  if (!owns() || error?.terminal || error?.errorStage !== "state_validation"
    || ![409, 422].includes(error.httpStatus)) return false;
  const contextErrors = ["session_context_invalid", "session_context_subject_mismatch", "session_context_conflict"];
  const record = await loadDialogueRecord(thread.characterId);
  if (!owns()) return false;
  if (contextErrors.includes(error.message)) {
    // A rejected historical recovery must not retire a newer active scene.
    if ((record.sessionContextPackage || "") !== (envelope?.session_context_package || "")) return false;
    const retired = { ...record, sessionContextPackage: "" };
    state.dialogueByCharacter.set(thread.characterId, retired);
    await storePut("app_state", retired);
    return true;
  }
  if (STATE_PACKAGE_RECOVERY_CODES.has(error.message)
    && state.worldPackage === (envelope?.chat?.state_package || envelope?.state_package)) {
    await clearPersistedWorldPackage();
    return true;
  }
  return false;
}
function statePackageOrder(token) {
  const decoded = typeof token === "string" ? decodeStatePackage(token) : (token || {});
  const scheduleDate = plain(decoded.schedule_date || decoded.world?.schedule_date || decoded.date).match(/^\d{4}-\d{2}-\d{2}$/)?.[0] || "";
  return { scheduleDate, revision: Number(decoded.revision || decoded.world?.revision || 0) };
}
async function saveWorldPackage(token, { persist = true } = {}) {
  const changed = () => {
    state.staleProactiveWorld = false;
    featureEmit("world-changed", { worldPackage: state.worldPackage });
  };
  if (!token) return false;
  const incoming = statePackageOrder(token);
  const current = statePackageOrder(state.worldPackage || "");
  // A slow response from a character the user has already left must not roll the…
  if (state.worldPackage && incoming.scheduleDate && current.scheduleDate && incoming.scheduleDate < current.scheduleDate) return false;
  if (state.worldPackage && incoming.scheduleDate && current.scheduleDate && incoming.scheduleDate > current.scheduleDate) {
    state.worldPackage = token;
    changed();
    if (persist) await storePut("app_state", { key: "world", statePackage: token, revision: incoming.revision, scheduleDate: incoming.scheduleDate });
    return true;
  }
  if (state.worldPackage && incoming.scheduleDate !== current.scheduleDate) {
    // A dated 0.9.2 package supersedes an undated legacy package.
    if (!incoming.scheduleDate) return false;
    state.worldPackage = token;
    changed();
    if (persist) await storePut("app_state", { key: "world", statePackage: token, revision: incoming.revision, scheduleDate: incoming.scheduleDate });
    return true;
  }
  if (state.worldPackage && incoming.revision < current.revision) return false;
  if (state.worldPackage && incoming.revision === current.revision) {
    return token === state.worldPackage;
  }
  state.worldPackage = token;
  changed();
  if (persist) await storePut("app_state", { key: "world", statePackage: token, revision: incoming.revision, scheduleDate: incoming.scheduleDate });
  return true;
}
function statePackageRecoveryError(error) {
  const code = error instanceof Error ? error.message : plain(error);
  return STATE_PACKAGE_RECOVERY_CODES.has(code);
}
async function clearPersistedWorldPackage() {
  state.worldPackage = "";
  state.scene = null;
  state.sceneByCharacter.clear();
  for (const [characterId, record] of state.dialogueByCharacter) {
    const cleaned = { ...record, sessionContextPackage: "" };
    state.dialogueByCharacter.set(characterId, cleaned);
    await storePut("app_state", cleaned);
  }
  await storeDelete("app_state", "world");
  // v3 stored a signed world package inside each thread.
  const threadRecords = await storeAll("threads");
  await Promise.all(threadRecords.map(async (record) => {
    const cleaned = { ...record };
    delete cleaned.statePackage;
    delete cleaned.legacyStatePackage;
    await storePut("threads", cleaned);
  }));
  for (const thread of state.threads.values()) thread.legacyStatePackage = "";
}
async function migrateBrowserState() {
  const preferences = await storeGet("app_state", "preferences");
  state.autoSummaryEnabled = preferences?.autoSummaryEnabled !== false;
  state.dayContinuityPreference = preferences?.dayContinuityPreference === "continue_previous" ? "continue_previous" : "start_today";
  const uiPreferences = await storeGet("app_state", "ui_preferences");
  featurePreferenceEpoch++;
  state.featurePreferences = structuredClone(uiPreferences || {});
  state.pinnedCharacters = new Set(Array.isArray(uiPreferences?.pinnedCharacters) ? uiPreferences.pinnedCharacters.map(plain) : []);
  state.favoriteStickerIds = new Set(Array.isArray(uiPreferences?.favoriteStickerIds) ? uiPreferences.favoriteStickerIds.map(plain) : []);
  state.rendezvousDismissals = new Set(Array.isArray(uiPreferences?.rendezvousDismissals) ? uiPreferences.rendezvousDismissals.map(plain) : []);
  state.recentStickerIds = Array.isArray(uiPreferences?.recentStickerIds) ? uiPreferences.recentStickerIds.map(plain).slice(0, 24) : [];
  state.historyRetentionDays = [30, 90].includes(Number(uiPreferences?.historyRetentionDays)) ? Number(uiPreferences.historyRetentionDays) : 0;
  state.favoriteStickers.clear();
  for (const sticker of Array.isArray(uiPreferences?.favoriteStickers) ? uiPreferences.favoriteStickers : []) {
    if (sticker?.asset_id) state.favoriteStickers.set(plain(sticker.asset_id), sticker);
  }
  const draftRecord = await storeGet("app_state", "drafts");
  state.replyDrafts.clear();
  state.voiceAsk = "";
  state.drafts = new Map(Object.entries(draftRecord?.values || {}).map(([key, value]) => [key, plain(value)]));
  const recovery = await storeGet("app_state", "drafts_recovery_v1");
  if (recovery?.revision && draftRecord?.revision !== recovery.revision) {
    let recovered = false;
    for (const [key, value] of Object.entries(recovery.values || {})) {
      if (plain(value) && !state.drafts.get(key)) { state.drafts.set(key, plain(value)); recovered = true; }
    }
    if (recovered) showBanner("找回了一段没发出去的草稿，看一眼再发。");
  }
  const saved = await storeGet("app_state", "world");
  if (saved?.statePackage) {
    state.worldPackage = saved.statePackage;
    return;
  }
  const records = await storeAll("threads");
  let best = { token: "", revision: -1 };
  for (const record of records) {
    const token = plain(record.statePackage);
    if (!token) continue;
    const revision = Number(decodeStatePackage(token).revision || 0);
    if (revision >= best.revision) best = { token, revision };
  }
  if (best.token) await saveWorldPackage(best.token);
}
async function storageBytes() {
  try {
    const estimate = await navigator.storage?.estimate?.();
    if (Number.isFinite(estimate?.usage)) return estimate.usage;
  } catch { /* storage estimate is optional */ }
  const payload = { threads: await storeAll("threads"), messages: await storeAll("messages"), appState: await storeAll("app_state") };
  return new Blob([JSON.stringify(payload)]).size;
}

async function saveConversationPreferences() {
  await storePut("app_state", {
    key: "preferences",
    autoSummaryEnabled: state.autoSummaryEnabled,
    dayContinuityPreference: state.dayContinuityPreference,
  });
  featureEmit("preferences-changed", {});
}
function queuePreferenceWrite(task) {
  featurePreferenceWrite = featurePreferenceWrite.catch(() => {}).then(task);
  return featurePreferenceWrite;
}
async function saveUiPreferences(patch = {}, durable = false) {
  const epoch = state.historyEpoch, generation = featurePreferenceEpoch;
  const previous = state.featurePreferences;
  const changes = typeof patch === "function" ? patch : structuredClone(patch);
  const ordinary = {
    key: "ui_preferences",
    pinnedCharacters: [...state.pinnedCharacters],
    favoriteStickerIds: [...state.favoriteStickerIds],
    favoriteStickers: [...state.favoriteStickers.values()].slice(0, 120),
    recentStickerIds: state.recentStickerIds.slice(0, 24),
    rendezvousDismissals: [...state.rendezvousDismissals].slice(-120),
    historyRetentionDays: state.historyRetentionDays,
  };
  const merge = prefs => ({ ...prefs, ...(typeof changes === "function" ? changes(prefs) : changes), ...ordinary });
  const record = merge(previous);
  state.featurePreferences = record;
  const write = queuePreferenceWrite(async () => {
    const stored = await storeGet("app_state", "ui_preferences");
    if (epoch !== state.historyEpoch || generation !== featurePreferenceEpoch || !state.writerOwned) {
      if (durable) throw new Error("history_busy");
      return;
    }
    const value = merge(stored);
    await (durable ? saveFeatureState("ui_preferences", value) : storePut("app_state", value));
    if (state.featurePreferences === record && epoch === state.historyEpoch) state.featurePreferences = value;
  });
  try { await write; featureEmit("preferences-changed", {}); }
  catch (error) {
    if (state.featurePreferences === record && epoch === state.historyEpoch && generation === featurePreferenceEpoch) state.featurePreferences = previous;
    throw error;
  }
}

async function pruneExpiredMessages() {
  if (state.writerReady && !state.writerOwned) return;
  if (!state.historyRetentionDays) return;
  const cutoff = Date.now() - state.historyRetentionDays * 86400000;
  cancelBackgroundSummaries();
  state.historyEpoch += 1;
  for (const thread of state.threads.values()) {
    thread.messages = thread.messages.filter((message) => Number(message.createdAt || 0) >= cutoff);
    thread.historyEpoch = state.historyEpoch;
  }
  for (const [key, message] of state.memoryStores.messages) {
    if (Number(message.createdAt || 0) < cutoff) {
      state.memoryStores.messages.delete(key);
      state.persistedMessages.delete(key);
    }
  }
  let counts = new Map();
  const db = await openDB();
  if (db) {
    try { counts = await pruneHistoryDatabase(db, cutoff); }
    catch (error) {
      showBanner("自动清理没有完成，记录都还在。");
      throw error;
    }
  } else {
    for (const message of state.memoryStores.messages.values()) counts.set(message.characterId, (counts.get(message.characterId) || 0) + 1);
  }
  for (const [key, record] of state.memoryStores.threads) state.memoryStores.threads.set(key, { ...record, messageCount: counts.get(key) || 0 });
  for (const thread of state.threads.values()) {
    thread.messageCount = counts.get(thread.characterId) || 0;
    thread.hasOlderMessages = thread.messages.length < thread.messageCount;
  }
  for (const stored of await storeAll("app_state")) {
    if (!plain(stored.key).startsWith("dialogue_context_v1:")) continue;
    const cleaned = { ...stored, memories: (stored.memories || []).filter(receipt => {
      const occurred = Date.parse(receipt.memory?.occurred_at || "");
      return Number.isFinite(occurred) && occurred >= cutoff;
    }) };
    if (cleaned.memories.length !== (stored.memories || []).length) cleaned.sessionContextPackage = "";
    await storePut("app_state", cleaned);
    state.dialogueByCharacter.set(cleaned.characterId, cleaned);
  }
  featureEmit("history-changed");
  if (state.selected) renderAll();
}

function draftKey(characterId = state.selected, channel = currentThread()?.channel || "text", field = "message") {
  return `${plain(characterId)}:${channel === "in_person" ? "in_person" : "text"}:${field}`;
}
let draftWriteQueue = Promise.resolve();
async function persistDrafts() {
  if (state.writerReady && !state.writerOwned) return;
  const values = Object.fromEntries(state.drafts);
  const revision = id();
  for (const key of ["drafts", "drafts_recovery_v1"]) state.memoryStores.app_state.set(key, { key, values: structuredClone(values), revision });
  // Capture each revision now, then write in that same order.
  const write = async () => {
    const db = await openDB();
    if (!db) return;
    try { await writeDraftsDatabase(db, values, revision); }
    catch { useMemoryStorage(); }
  };
  draftWriteQueue = draftWriteQueue.then(write, write);
  await draftWriteQueue;
}
// Do not replace an active field while the OS owns the composition or selection.
const composingFields = new Set();
function editingComposer() {
  const field = document.activeElement;
  return composingFields.size > 0 || Boolean(state.playingActivity || document.querySelector("dialog.activity-sheet[open]") ||
    field?.matches?.("textarea, input") && (field.value || field.id === "action-input") && field.closest(".composer, #composer, .group-composer"));
}
function captureComposerDraft() {
  if (!state.selected) return false;
  // Persistence can update the thread's channel before its visible composer.
  const ownerKey = state.composerDraftKey || draftKey();
  state.drafts.set(ownerKey, $("message-input").value);
  state.drafts.set(ownerKey.replace(/:message$/, ":action"), $("action-input").value);
  return true;
}
async function saveDraftNow() {
  window.clearTimeout(state.draftTimer);
  state.draftTimer = 0;
  if (!captureComposerDraft()) return;
  await persistDrafts();
}
function scheduleDraftSave() {
  captureComposerDraft();
  window.clearTimeout(state.draftTimer);
  state.draftTimer = window.setTimeout(() => { void saveDraftNow(); }, 220);
}
function restoreDraft() {
  if (!state.selected) return;
  const channel = currentThread()?.channel || "text";
  state.composerDraftKey = draftKey(state.selected, channel);
  renderReplyDraft();
  $("message-input").value = state.drafts.get(draftKey(state.selected, channel, "message")) || "";
  $("action-input").value = state.drafts.get(draftKey(state.selected, channel, "action")) || "";
  updateInputCount();
}

function sessionKey() { return "project-snow-public:byok"; }
function retentionPolicy() {
  const policy = state.config?.credential_policy?.retention;
  return policy?.enabled === true && policy.notice_version === "credential-retention-1" && Array.isArray(policy.options) ? policy : null;
}
let savingLine = 0;
function saveCredential() {
  const write = ++savingLine;
  snowFeatureLogic?.proactive?.invalidate();
  if (!state.credential || !state.credentialExpiresAt) return;
  const kept = state.credentialRetention !== "tab" && state.provider !== SUBSCRIPTION_PROVIDER;
  const line = { credential: state.credential, provider: state.provider, model: state.model,
    ...(state.provider === SUBSCRIPTION_PROVIDER ? { reasoningEffort: state.reasoningEffort } : {}), ...(state.provider === RELAY_PROVIDER ? { relayBase: state.relayBase, relayHost: state.relayHost } : {}),
    expiresAt: state.credentialExpiresAt, ...(kept ? { retention: state.credentialRetention } : {}) };
  if (ios.available) {
    localPreferences.removeItem(sessionKey());
    if (kept) {
      tabPreferences.removeItem(sessionKey());
      void ios.saveLine(line).then(ok => {
        if (!ok && write === savingLine && !leavingSpace && state.credential === line.credential) {
          void ios.clearLine();
          toast("这条线路本次可以用，但没有保存到设备。");
        }
      });
      return;
    }
    void ios.clearLine();
  }
  (kept ? localPreferences : tabPreferences).setItem(sessionKey(), JSON.stringify(line));
  (kept ? tabPreferences : localPreferences).removeItem(sessionKey());
}
// 通讯线路只有这两个入口能改：接上一条，或者断开。
function setLine({ credential, provider, model = "", expiresAt, retention = "tab", relayBase = "", relayHost = "", reasoningEffort = "" }) {
  cancelBackgroundSummaries();
  if (credential !== state.credential || provider !== state.provider) {
    state.listedModels = []; state.imageInputModels = [];
  }
  if (credential !== state.credential || provider !== state.provider || model !== state.model) state.lineAnswered = false;
  Object.assign(state, { credential, provider, model, credentialExpiresAt: expiresAt, credentialRetention: retention, relayBase, relayHost, reasoningEffort });
  // Never persist account credentials here.
  if (!credential.startsWith(ACCOUNT_LINE)) saveCredential();
  else { snowFeatureLogic?.proactive?.invalidate(); tabPreferences.removeItem(sessionKey()); localPreferences.removeItem(sessionKey()); if (ios.available) void ios.clearLine(); }
  lineChanged();
}
const ACCOUNT_LINE = "acct1.";
function lineChanged() {
  if (state.credential) {
    for (const [key, action] of state.requestRecoveryByCharacter) if (action === "configure_line") {
      state.requestRecoveryByCharacter.delete(key);
      state.requestStatusByCharacter.delete(key);
      state.requestStatusOwnerByCharacter.delete(key);
    }
    if (state.selected) renderRequestStatus();
  }
  updateComposerAvailability();
  renderHomeSoon();
  featureEmit("line-changed", {});
}
function clearCredential() {
  snowFeatureLogic?.proactive?.invalidate();
  if (ios.available) void ios.clearLine();
  tabPreferences.removeItem(sessionKey());
  localPreferences.removeItem(sessionKey());
  Object.assign(state, { credential: "", credentialExpiresAt: 0, credentialRetention: "tab", model: "", reasoningEffort: "", relayHost: "", listedModels: [], imageInputModels: [], lineAnswered: false });
  lineChanged();
}
function isPreview(config) {
  if (location.port && location.hostname === `snow-preview-${location.port}.localhost`)
    return config?.offline_preview === true && !config.local_connected;
  return ["localhost", "127.0.0.1", "[::1]", "snow-feedback.localhost"].includes(location.hostname)
    && Boolean(config?.offline_preview || config?.local_connected);
}
function missingLine() {
  return state.config?.accounts?.enabled && !state.account?.signed_in ? "请配置 API 或登录恢复已托管的线路。" : "请先配置 API。";
}
// A demo credential cannot authorize notebook writes.
function canRecordNotebook() {
  return !state.changingAccount && (state.account?.signed_in === true ||
    (state.credential !== LOCAL_DEMO_SESSION && state.model !== "snow-local-demo" && configured()));
}
function configured() {
  if (!isPreview(state.config) && (state.credential === LOCAL_DEMO_SESSION || state.model === "snow-local-demo")) return false;
  if (state.credentialExpiresAt && state.credentialExpiresAt <= Date.now()) clearCredential();
  if (state.provider === SUBSCRIPTION_PROVIDER && (state.subscription.status !== "connected" || !subscriptionCombinationSupported(state.model, state.reasoningEffort))) return false;
  return Boolean(state.credential && state.provider && state.model);
}
function createSubscriptionState(overrides = {}) {
  return { status: "disconnected", credential: "", expiresAt: 0, pairingExpiresAt: 0, pairingCode: "", error: "", models: [], protocolVersion: 1, draftModel: "", draftEffort: "", selectionInitialized: false, selectionNotice: "", ...overrides };
}
function subscriptionCombinationSupported(model, effort) {
  return Boolean(state.subscription.models.find((item) => item.id === model)?.reasoning_efforts.includes(effort));
}
function subscriptionReasoningPayload() {
  return state.provider === SUBSCRIPTION_PROVIDER ? { reasoning_effort: state.reasoningEffort } : {};
}
function subscriptionCatalogue(payload) {
  const version = Number(payload.protocol_version || 1);
  if (![1, 2].includes(version)) throw new Error("subscription_protocol_error");
  if (!Array.isArray(payload.models)) {
    if (version === 1 && payload.model === SUBSCRIPTION_MODEL && payload.effort === SUBSCRIPTION_EFFORT) {
      return [{ id: SUBSCRIPTION_MODEL, display_name: "GPT-5.6 Luna", reasoning_efforts: [SUBSCRIPTION_EFFORT], default_reasoning_effort: SUBSCRIPTION_EFFORT }];
    }
    throw new Error("subscription_model_unavailable");
  }
  const seen = new Set();
  return payload.models.flatMap((item) => {
    const model = plain(item?.id).trim();
    const efforts = [...new Set((Array.isArray(item?.reasoning_efforts) ? item.reasoning_efforts : []).filter((effort) => Object.hasOwn(SUBSCRIPTION_EFFORT_LABELS, effort)))];
    if (!model || model.length > 200 || seen.has(model) || !efforts.length) return [];
    if (version === 1 && (model !== SUBSCRIPTION_MODEL || !efforts.includes(SUBSCRIPTION_EFFORT))) return [];
    seen.add(model);
    const allowed = version === 1 ? [SUBSCRIPTION_EFFORT] : efforts;
    return [{ id: model, display_name: plain(item.display_name).trim() || model, reasoning_efforts: allowed,
      default_reasoning_effort: allowed.includes(item.default_reasoning_effort) ? item.default_reasoning_effort : allowed.length === 1 ? allowed[0] : "" }];
  });
}
function updateSubscriptionSelection(payload) {
  const subscription = state.subscription;
  subscription.models = subscriptionCatalogue(payload);
  subscription.protocolVersion = Number(payload.protocol_version || 1);
  if (!subscription.selectionInitialized) {
    subscription.selectionInitialized = true;
    if (state.provider === SUBSCRIPTION_PROVIDER && state.model) {
      subscription.draftModel = state.model;
      subscription.draftEffort = state.reasoningEffort;
    } else {
      const astra = subscription.models.find((item) => item.id === "gpt-6.3-astra");
      const luna = subscription.models.find((item) => item.id === SUBSCRIPTION_MODEL);
      const suggested = astra || luna;
      subscription.draftModel = suggested?.id || "";
      subscription.draftEffort = !astra && luna?.reasoning_efforts.includes(SUBSCRIPTION_EFFORT)
        ? SUBSCRIPTION_EFFORT : suggested?.default_reasoning_effort || "";
      subscription.selectionNotice = suggested ? "" : "请从当前账号的可用型号中选择。";
    }
  }
  if (subscription.draftModel && !subscriptionCombinationSupported(subscription.draftModel, subscription.draftEffort)) {
    if (!subscription.models.some((item) => item.id === subscription.draftModel)) subscription.draftModel = "";
    subscription.draftEffort = "";
    subscription.selectionNotice = "你的订阅能用的型号变了，请重新选一次。不会自动替换。";
  }
}
function subscriptionEnabled() {
  const config = state.config?.subscription;
  return config?.enabled === true && config.model === SUBSCRIPTION_MODEL && config.effort === SUBSCRIPTION_EFFORT
    && [1, 2].includes(config.protocol_version) && state.config?.providers?.some((provider) => provider.provider_id === SUBSCRIPTION_PROVIDER);
}
function storeSubscriptionCredential() {
  const { credential, expiresAt, pairingExpiresAt } = state.subscription;
  if (credential && expiresAt > Date.now()) tabPreferences.setItem(SUBSCRIPTION_SESSION_KEY, JSON.stringify({ credential, expiresAt, pairingExpiresAt }));
  else tabPreferences.removeItem(SUBSCRIPTION_SESSION_KEY);
}
function forgetSubscription(status = "disconnected", error = "") {
  const { draftModel, draftEffort } = state.subscription;
  state.subscription = createSubscriptionState({ status, error, draftModel, draftEffort, selectionInitialized: Boolean(draftModel) });
  tabPreferences.removeItem(SUBSCRIPTION_SESSION_KEY);
  if (state.provider === SUBSCRIPTION_PROVIDER) clearCredential();
}
async function refreshSubscriptionStatus(signal) {
  const pending = state.subscription, session = state.account?.session_id;
  if (!subscriptionEnabled() || !pending.credential) return;
  const payload = await api("/subscription/status", { signal, timeoutMs: 10000, cache: "no-store" });
  if (signal?.aborted || pending !== state.subscription || session !== state.account?.session_id) return;
  signal?.throwIfAborted();
  if (payload.status === "connected") {
    try { updateSubscriptionSelection(payload); }
    catch (error) { forgetSubscription("disconnected", error.message); throw error; }
    const expiresAt = Date.parse(payload.expires_at);
    if (!Number.isFinite(expiresAt) || expiresAt <= Date.now()) throw new Error("subscription_pairing_expired");
    Object.assign(state.subscription, { status: "connected", error: "", pairingCode: "", pairingExpiresAt: 0, expiresAt });
    if (state.provider === SUBSCRIPTION_PROVIDER && state.model && state.credential === pending.credential) {
      state.credentialExpiresAt = expiresAt;
      saveCredential();
    }
    storeSubscriptionCredential();
  } else if (payload.status === "waiting" && (state.subscription.pairingExpiresAt || state.subscription.expiresAt) > Date.now()) {
    Object.assign(state.subscription, { status: "waiting", error: "" });
  } else forgetSubscription("disconnected", payload.status === "waiting" ? "subscription_pairing_expired" : "subscription_not_connected");
  lineChanged();
}

let wardrobe = null;
const wornLook = id => state.config?.wardrobe?.worn_looks === true && wardrobe?.forChat?.(id) || {};
async function loadClothing(config) {
  if (config.wardrobe || config.local_wardrobe) {
    try {
      const { readWardrobe } = await loadOptionalModule("/modules/character-stage/wardrobe-source.mjs");
      return await readWardrobe(config, localPreferences);
    } catch { /* A missing costume catalog does not block the communicator. */ }
  }
  return null;
}
let pendingClothing = null;
// A slow optional catalogue must not hold the entire communicator behind its
// object timeout. Accept a late result only in the same space that started it.
async function initialClothing(config, clothing) {
  const space = accountSpace;
  let timer;
  const late = Symbol();
  const first = await Promise.race([clothing, new Promise(resolve => {
    timer = setTimeout(() => resolve(late), 350);
  })]).finally(() => clearTimeout(timer));
  if (first !== late) return first;
  pendingClothing = clothing;
  void clothing.then(value => {
    if (pendingClothing !== clothing) return;
    pendingClothing = null;
    if (state.config !== config || accountSpace !== space || leavingSpace || state.changingAccount) return;
    if (value) {
      wardrobe = value;
      $("stage-wardrobe").hidden = false;
      if (!homeRoot.hidden || !state.selected) renderCharacters();
      else if (!groupsRuntime?.visible && !state.playingActivity && chatVisible() &&
          currentThread()?.channel === "in_person" && !globalRequestBusy()) renderStage();
    }
    renderHomeSoon();
  });
  return null;
}
let wardrobeRetry = null;
async function retryWardrobe() {
  const config = state.config, space = accountSpace;
  if (wardrobeRetry || leavingSpace || state.changingAccount || homeRoot.hidden ||
      !(config?.wardrobe || config?.local_wardrobe)) return null;
  if (wardrobe) return homeView();
  const job = wardrobeRetry = pendingClothing || loadClothing(config);
  try {
    const restored = await job;
    if (state.config !== config || accountSpace !== space || leavingSpace || state.changingAccount) return null;
    if (!restored) {
      if (!homeRoot.hidden) toast("衣橱暂时没加载成功，点「切换皮肤」可以重试。");
      return null;
    }
    wardrobe = restored;
    $("stage-wardrobe").hidden = false;
    renderHomeSoon();
    return homeRoot.hidden ? null : homeView();
  } finally {
    if (wardrobeRetry === job) wardrobeRetry = null;
  }
}
async function loadConfig(config, clothing = loadClothing(config)) {
  state.config = config;
  wardrobe = await initialClothing(config, clothing);
  $("stage-wardrobe").hidden = !wardrobe;
  syncMotionState();
  syncReadingSize();
  if (localPreferences.getItem("project-snow-public:byok-revoke")) void import("/modules/credential-retention.js").then(module => module.revokeCredential(api, localPreferences));
  const tabStored = tabPreferences.getItem(sessionKey());
  const native = !tabStored && ios.available ? await ios.loadLine() : null;
  const stored = tabStored || (ios.available ? (native && JSON.stringify(native)) : localPreferences.getItem(sessionKey()));
  if (stored) {
    try {
      const saved = JSON.parse(stored);
      if (saved.expiresAt > Date.now() && state.config.providers.some((item) => item.provider_id === saved.provider)) {
        Object.assign(state, { credential: saved.credential, credentialExpiresAt: saved.expiresAt, provider: saved.provider, model: saved.model || "",
          credentialRetention: !tabStored && ["2h", "24h", "3d", "7d", "30d"].includes(saved.retention) ? saved.retention : "tab",
          reasoningEffort: saved.provider === SUBSCRIPTION_PROVIDER ? plain(saved.reasoningEffort) || (saved.model === SUBSCRIPTION_MODEL ? SUBSCRIPTION_EFFORT : "") : "",
          relayBase: plain(saved.relayBase), relayHost: plain(saved.relayHost) });
      } else clearCredential();
    } catch { clearCredential(); }
  }
  try {
    const pending = JSON.parse(tabPreferences.getItem(SUBSCRIPTION_SESSION_KEY) || "null");
    const credential = state.provider === SUBSCRIPTION_PROVIDER ? state.credential : plain(pending?.credential);
    const expiresAt = state.provider === SUBSCRIPTION_PROVIDER ? state.credentialExpiresAt : Number(pending?.expiresAt);
    if (subscriptionEnabled() && credential && expiresAt > Date.now()) {
      state.subscription = createSubscriptionState({ status: "checking", credential, expiresAt, pairingExpiresAt: Number(pending?.pairingExpiresAt) || 0 });
      await refreshSubscriptionStatus();
    } else if (credential && state.provider === SUBSCRIPTION_PROVIDER) forgetSubscription();
  } catch (error) {
    state.subscription.status = "disconnected";
    state.subscription.error = error?.message || "subscription_not_connected";
  }
}
const readAccount = () => dialogueHttp.request("/account", { timeoutMs: 10000, cache: "no-store" });
function leaveAccountSpace(announce = false) {
  if (leavingSpace) return;
  leavingSpace = true;
  if (ios.available) void ios.leave();
  featureEmit("account-changed", { signedIn: false }, true);
  state.changingAccount++;
  document.documentElement.style.visibility = "hidden";
  document.body.inert = true;
  window.projectSnowVoice?.hush?.();
  cancelBackgroundSummaries();
  for (const request of state.chatRequestByCharacter.values()) request.controller.abort();
  if (announce) notifyAccount();
  // Never retarget pending writes, old event handlers or an open IDB connection.
  history.replaceState(null, "", location.pathname + "#home");
  location.reload();
}
async function loadAccount({ signedIn = false, autoSync = false, verifyOnly = false } = {}) {
  if (!state.config?.accounts?.enabled || leavingSpace) return null;
  const before = state.account;
  try {
    const account = await readAccount();
    if (state.account !== before || leavingSpace) return state.account;
    if (accountSpace && !await accountSpace.accepts(account, signedIn)) {
      if (signedIn) accountSpace.resumeSync(account, autoSync ? "enable" : "restore");
      leaveAccountSpace(signedIn);
      return null;
    }
    if (state.account !== before || leavingSpace) return state.account;
    // On focus only verify ownership. Re-issuing the same route/voice credentials
    // looks like an account switch to the composer, playback and activity views.
    if (verifyOnly && before && before.session_id === account?.session_id && before.signed_in === account?.signed_in &&
        before.account?.purge_after_ms === account?.account?.purge_after_ms) {
      if (account.voice_auto?.revision > (before.voice_auto?.revision ?? -1)) {
        before.voice_auto = account.voice_auto;
        featureEmit("voice-choice-changed", {});
      }
      const choices = before.group_speech ||= {};
      let updated = false;
      for (const [room, setting] of Object.entries(account.group_speech || {})) {
        if (setting.revision <= (choices[room]?.revision || 0)) continue;
        choices[room] = setting;
        updated = true;
      }
      if (updated) featureEmit("group-speech-changed", {});
      return before;
    }
    setAccount(account);
    if (signedIn) notifyAccount();
    if (worldOwnerCheck) await worldOwnerCheck;
  } catch (error) {
    if (signedIn || error.message === "record_session_changed") { leaveAccountSpace(signedIn); return null; }
    if (verifyOnly) return null;
  }
  return state.account;
}
let worldOwnerCheck = null;
async function checkWorldOwner(session, world) {
  // Registration normally adopts the visitor. Ask for a fresh, read-only
  // presence to check that binding without sending an old signed scene,
  // moving anyone, changing a conversation or invoking the model.
  const binding = decodeStatePackage(world).subject_binding;
  const character = state.selected || state.characters[0]?.character_id;
  if (!binding || !character) return;
  try {
    const result = await api("/presence/resolve", { method: "POST", timeoutMs: 5000,
      body: JSON.stringify({ request_id: id(), character_id: character, state_package: "" }) });
    const actual = decodeStatePackage(result.state_package).subject_binding;
    if (state.account?.session_id !== session || state.worldPackage !== world || !actual) return;
    if (binding === actual) {
      state.staleProactiveWorld = false;
    } else if (state.writerOwned) {
      // A fresh, independently signed response is authoritative for the new
      // identity. Keep history and frozen reconciliation envelopes intact.
      state.worldPackage = "";
      state.scene = null;
      state.sceneByCharacter.clear();
      await saveWorldPackage(result.state_package);
    }
  } catch { /* An ordinary scene update can also confirm the new owner. */ }
}
function setAccount(account) {
  const sameOwner = state.account?.signed_in && account?.signed_in && state.account.session_id &&
    state.account.session_id === account.session_id;
  const changed = state.account && state.account.session_id !== account?.session_id;
  if (changed) {
    // Signing out also rotates the visitor cookie. Do not reuse the previous subject's
    // signed world or let a pending automatic reply write into another account.
    state.staleProactiveWorld = Boolean(state.worldPackage);
    void snowFeatureLogic?.proactive?.invalidate();
  }
  if (!account?.records?.enabled || state.account?.session_id !== account.session_id) state.cloud = {};
  state.account = account;
  if (ios.available) void ios.session(account, accountSpace?.name);
  if (changed) {
    worldOwnerCheck = null;
    if (state.staleProactiveWorld) {
      const checking = worldOwnerCheck = checkWorldOwner(account?.session_id, state.worldPackage);
      void checking.finally(() => { if (checking === worldOwnerCheck) worldOwnerCheck = null; });
    }
  }
  const line = account?.signed_in && account.line;
  if (line && line.expires_ms > Date.now() && (!configured() || state.credential === LOCAL_DEMO_SESSION || state.credential.startsWith(ACCOUNT_LINE))) {
    // A same-session refresh after connecting can return the exact line
    // already authorized. Reinstalling it would immediately revoke consent.
    if (!sameOwner || state.credential !== line.credential || state.provider !== line.provider ||
        state.model !== line.model || state.credentialExpiresAt !== line.expires_ms ||
        state.credentialRetention !== "tab" || state.reasoningEffort || state.relayBase || state.relayHost)
      setLine({ credential: line.credential, provider: line.provider, model: line.model, expiresAt: line.expires_ms, retention: "tab" });
  } else if (state.credential.startsWith(ACCOUNT_LINE)) clearCredential();
  updateComposerAvailability();
  renderHomeSoon();
  featureEmit("account-changed", { signedIn: Boolean(account?.signed_in) }, Boolean(changed));
}
function recordStatus() {
  if (!state.account?.signed_in) return "";
  if (!state.account.records?.enabled) return "已登录";
  const cloud = state.cloud || {};
  if (cloud.paused) return "本机未同步";
  if (cloud.working) return "正在同步";
  if (cloud.problem) return "同步未完成";
  return cloud.at && !cloud.pending ? "记录已同步" : "等待同步";
}
featureOn("cloud-changed", () => { $("me-note").textContent = recordStatus(); });
function normalizeSticker(sticker) {
  if (!sticker?.asset_id) return null;
  return {
    ...sticker,
    asset_id: plain(sticker.asset_id),
    caption: plain(sticker.caption || "表情"),
    src: plain(sticker.src),
    display_src: plain(sticker.display_src || sticker.displaySrc),
    thumbnail_src: plain(sticker.thumbnail_src || sticker.thumbnailSrc),
    display_animated: Boolean(sticker.display_animated ?? sticker.displayAnimated ?? sticker.animated),
    emotion_tags: Array.isArray(sticker.emotion_tags) ? sticker.emotion_tags.map(plain) : [],
    character_ids: Array.isArray(sticker.character_ids) ? sticker.character_ids.map(plain) : [],
  };
}
function localStickerSectionValues(section = state.stickerSection) {
  const ids = section === "recent" ? state.recentStickerIds : [...state.favoriteStickerIds];
  return ids.map((assetId) => state.stickerCatalog.get(assetId) || state.favoriteStickers.get(assetId)).filter(Boolean);
}
function stickerMatchesLoadedFilter(sticker, picker = state) {
  const query = normalizedSearch(picker.stickerQuery);
  if (query) {
    const tokens = [sticker.caption, sticker.category, ...(sticker.emotion_tags || [])].map(normalizedSearch);
    if (!tokens.some((token) => token.includes(query))) return false;
  }
  if (picker.members && picker.stickerSection === "character") return sticker.character_ids?.some(id => picker.members.includes(id));
  if (picker.stickerSection === "character" && sticker.character_ids?.length && !sticker.character_ids.includes(picker.selected)) return false;
  if (picker.stickerSection === "generic" && sticker.character_ids?.length) return false;
  return true;
}
async function loadStickers({ reset = false, picker = state } = {}) {
  if (["recent", "favorites"].includes(picker.stickerSection)) {
    picker.stickers = localStickerSectionValues(picker.stickerSection).filter(item => stickerMatchesLoadedFilter(item, picker));
    picker.stickerCursor = null;
    picker.stickerHasMore = false;
    featureEmit("stickers-changed", {});
    return picker.stickers;
  }
  if (reset) {
    picker.stickers = [];
    picker.stickerCursor = null;
    picker.stickerHasMore = true;
  }
  if (!picker.stickerHasMore && !reset) return picker.stickers;
  const requestKey = `${picker.stickerSection}:${picker.selected}:${picker.stickerQuery}:${plain(picker.stickerCursor)}`;
  if (picker.stickerLoadPromise) return picker.stickerLoadPromise;
  const params = new URLSearchParams({ limit: "40" });
  if (picker.stickerCursor !== null && picker.stickerCursor !== "") params.set("cursor", plain(picker.stickerCursor));
  if (picker.stickerQuery) params.set("q", picker.stickerQuery);
  if (picker.stickerSection === "character" && picker.members) params.set("member_ids", picker.members.join(","));
  else if (picker.stickerSection === "character" && picker.selected) params.set("character_id", picker.selected);
  if (picker.stickerSection === "generic") params.set("candidate_scope", "generic");
  picker.stickerLoadPromise = (async () => {
    try {
      const payload = await api(`/stickers?${params}`, { headers: {} });
      if (requestKey !== `${picker.stickerSection}:${picker.selected}:${picker.stickerQuery}:${plain(picker.stickerCursor)}`) return picker.stickers;
      const incoming = (Array.isArray(payload.stickers) ? payload.stickers : []).map(normalizeSticker).filter(Boolean);
      for (const sticker of incoming) state.stickerCatalog.set(sticker.asset_id, sticker);
      const seen = new Set(picker.stickers.map((item) => item.asset_id));
      picker.stickers.push(...incoming.filter((item) => !seen.has(item.asset_id) && seen.add(item.asset_id) && stickerMatchesLoadedFilter(item, picker)));
      picker.stickerCursor = payload.next_cursor ?? null;
      picker.stickerHasMore = picker.stickerCursor !== null && picker.stickerCursor !== undefined && picker.stickerCursor !== "";
      return picker.stickers;
    } catch {
      if (!picker.stickers.length) picker.stickerHasMore = false;
      return picker.stickers;
    } finally {
      picker.stickerLoadPromise = null;
      featureEmit("stickers-changed", {});
    }
  })();
  featureEmit("stickers-changed", {});
  return picker.stickerLoadPromise;
}
const LOCAL_DEMO_SESSION = "snow-local-demo-session-credential";
async function authorizeDefaultProactive() {
  if (!state.config?.proactive_messages?.default_enabled || state.featurePreferences?.proactivePreferences?.enabled === false) return;
  try {
    const result = await snowFeatureLogic?.proactive?.enable({ acceptedCostNotice: true, automatic: true, duration: state.credentialRetention });
    if (result && !result.ok) throw Error("proactive_unavailable");
  } catch { /* The next visit asks the server again; the line itself works. */ }
}

function currentCharacter() { return state.characters.find((item) => item.character_id === state.selected) || null; }
function currentThread() { return state.threads.get(state.selected) || null; }
const DAY_FIELDS = ["conversationSegmentId", "memorySince", "summary", "pendingTopics", "summaryRequestId", "summaryCheckpointMessageId",
  "summarizedThroughMessageId", "summarizedThroughTurnCount", "summaryUpdatedAt"];
// 从今天开始：昨天的上下文收起来，当天还没开口前可以再接回去。
function retireDay(thread) {
  state.summaryControllers.get(thread.characterId)?.abort();
  state.summaryControllers.delete(thread.characterId);
  state.summaryInFlight.delete(thread.characterId);
  thread.previousDay = Object.fromEntries(DAY_FIELDS.map(field => [field, structuredClone(thread[field])]));
  thread.memorySince = localDayKey();
  Object.assign(thread, { conversationSegmentId: newConversationSegment(), summary: "", pendingTopics: [], summaryRequestId: "", summaryCheckpointMessageId: "",
    summarizedThroughMessageId: "", summarizedThroughTurnCount: 0, summaryUpdatedAt: 0 });
}
function talkedToday(thread) {
  const today = localDayKey();
  return thread.messages.some(message => message.source === "chat" && localDayKey(message.createdAt) === today);
}
async function ensureContinuityDecision(thread) {
  if (!thread) return true;
  const today = localDayKey();
  if (thread.localDayKey && thread.localDayKey !== today) {
    thread.continuityDecision = thread.dayChoice = state.dayContinuityPreference;
    thread.previousDay = null;
    // Keep the local transcript and world state, but retire yesterday's model context.
    if (thread.continuityDecision === "start_today") retireDay(thread);
  }
  thread.localDayKey = today;
  thread.lastActiveAt = Date.now();
  await dbPutThread(thread);
  return true;
}
async function chooseDay(decision) {
  const thread = currentThread();
  if (!thread || thread.dayChoice === decision || talkedToday(thread) || globalRequestBusy() || !state.writerOwned) return;
  if (decision === "start_today") retireDay(thread);
  else if (thread.previousDay) { Object.assign(thread, structuredClone(thread.previousDay)); thread.previousDay = null; }
  thread.continuityDecision = thread.dayChoice = decision;
  await dbPutThread(thread);
  renderTimeline({ preserveScroll: true });
  try { await resolvePresence(thread.characterId); } catch { /* The next message settles the same choice. */ }
}
// Eye midpoint and scale measured on the 148×148 neutral face sheets. Keep
// framing independent of the full-body stage, costume, and CSS display size.
const FACE_FRAMES = {
  "78aa7ab99154":[71,76,1.10], "d5ecfceba959":[66,82,1.21], // 伊切尔、克罗瑞娜
  "25b23cb64398":[81,63,1.13], "6455a5dcff6a":[70,71,1.12], // 凯茜娅、卜卜
  "41b7444e39cc":[74,73,1.12], "4370a74d6fda":[72,79,1.16], // 奈莉德、妮塔
  "9f5804761c56":[63,84,1.25], "43f05917bfa1":[79,75,1.29], // 安卡希雅、恩雅
  "921f9ef0cc4e":[72,77,1.22], "6862c43d2ac9":[73,88,1.56], // 晴、猫汐尔
  "8d5b5c3912bb":[75,94,1.52], "85b205f6f623":[62,78,1.46], // 琴诺、瑟瑞斯
  "702f4375675b":[72,67,1.53], "cf0569ac6de9":[61,78,1.36], // 米娅、肴
  "447ed3c401c9":[71,77,1.40], "a2ffc5b44d7f":[73,77,1.23], // 胧嫣、芙提雅
  "1b0a6b35719a":[65,80,1.24], "673ba6851b05":[85,93,1.46], // 芬妮、苔丝
  "daab0f4cceb4":[70,79,1.29], "5157b8972632":[65,81,1.22], // 茉莉安、薇蒂雅
  "98322bd505f4":[65,73,1.36], "ca0144ccd81b":[72,71,1.35], // 辰星、里芙
};
function characterAvatar(character) {
  const avatar = CHARACTER_AVATAR_OVERRIDES[character?.character_id] || character?.avatar || null, face = character?.avatar?.face_src;
  if (!face) return avatar;
  const [x,y,scale] = FACE_FRAMES[character.character_id] || [74,70,1];
  const small = wardrobe?.neutralImage(character.character_id, "face");
  return { ...avatar, src:face, thumbnail_src:small || face, portrait_scale:scale, portrait_focus_x:50, portrait_focus_y:50,
    frameX:(74-x)*scale/148, frameY:(70-y)*scale/148 };
}
function portraitStyle(avatar) {
  if (!avatar) return "";
  return ` style="--portrait-focus-x:${Number(avatar.portrait_focus_x || 50)}%;--portrait-focus-y:${Number(avatar.portrait_focus_y || 50)}%;--portrait-scale:${Number(avatar.portrait_scale || 1)};--face-x:${(100*(avatar.frameX || 0)).toFixed(2)}%;--face-y:${(100*(avatar.frameY || 0)).toFixed(2)}%"`;
}
function avatarMarkup(character, { thumbnail = true, priority = false, className = "", contact = false } = {}) {
  const avatar = characterAvatar(character);
  const src = avatar ? (thumbnail ? avatar.thumbnail_src : avatar.src) : "";
  const focus = portraitStyle(avatar);
  const image = src ? `<img ${contact ? "data-contact-src" : imageAttr}="${escapeHtml(src)}" alt="" loading="${priority ? "eager" : "lazy"}" decoding="async"${priority ? " fetchpriority=\"high\"" : ""} />` : "";
  return `<span class="portrait portrait-text ${className}${src && !contact ? " has-image" : ""}"${focus}><span class="portrait-fallback">${escapeHtml(character?.display_name?.slice(0, 1) || "?")}</span>${image}</span>`;
}
function analystAvatarMarkup({ thumbnail = true, priority = false, className = "" } = {}) {
  const avatar = state.config?.analyst_avatar || null;
  const src = avatar ? (thumbnail ? avatar.thumbnail_src : avatar.src) : "";
  const focus = portraitStyle(avatar);
  const image = src ? `<img ${imageAttr}="${escapeHtml(src)}" alt="" loading="${priority ? "eager" : "lazy"}" decoding="async"${priority ? " fetchpriority=\"high\"" : ""} />` : "";
  return `<span class="portrait analyst-portrait ${className}${src ? " has-image" : ""}" role="img" aria-label="我的头像"${focus}><span class="portrait-fallback">${iconMarkup("user")}</span>${image}</span>`;
}
function characterById(characterId) {
  return state.characters.find((item) => item.character_id === characterId) || null;
}
function typingStateFor(characterId = state.selected) {
  return characterId ? state.typingByCharacter.get(characterId) || null : null;
}
function externalRequestBusy() {
  return Boolean(
    featureMemoryWrites.size
    || state.chatRequestByCharacter.size
    || [...state.typingByCharacter.values()].some(pending => !pending.networkDone)
    || state.arrivalPending || state.activityPending
    || state.modeTransitionPending
    || state.selectingLocal || state.presenceResolvePending,
  );
}
function globalRequestBusy() {
  // A stored receipt waiting for reconciliation has no network operation.
  // It fences its own round, not unrelated manual conversations.
  return externalRequestBusy() || groupNetworkBusy || Boolean(historyClearPending);
}
function historyOrBackgroundBusy() {
  return globalRequestBusy() || Boolean(groupsRuntime?.unresolved);
}

// Keep this gate inline: a fresh, disabled installation must not import group code.
let groupSupportNotice = "";
function disposeGroupSupport() {
  try { groupsRuntime?.close(); } catch { /* cleanup must not reject single-chat boot */ }
  groupsRuntime = null;
  renderCharacters();
}
async function inspectLocalGroups(factory = globalThis.indexedDB) {
  const empty = { exists: false, pending: false };
  if (!factory) return empty;
  if (factory.databases) {
    let timer;
    let databases;
    try {
      databases = await Promise.race([
        factory.databases(),
        new Promise((_, reject) => { timer = setTimeout(() => reject(new Error("group_storage_timeout")), 3000); }),
      ]);
    } finally { clearTimeout(timer); }
    if (!databases.some(item => item.name === storageName("project-snow-public-groups"))) return empty;
  }
  return new Promise((resolve, reject) => {
    let request, db, settled = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true; clearTimeout(timer); db?.close();
      if (error) reject(error); else resolve(value);
    };
    const timer = setTimeout(() => finish(new Error("group_storage_timeout")), 3000);
    try { request = factory.open(storageName("project-snow-public-groups")); }
    catch (error) { finish(error); return; }
    // Old browsers without databases(), or a concurrent deletion: never create a DB.
    request.onupgradeneeded = () => { request.transaction.abort(); finish(null, empty); };
    request.onerror = () => finish(request.error);
    request.onblocked = () => finish(new Error("group_storage_blocked"));
    request.onsuccess = () => {
      db = request.result;
      if (settled) { db.close(); return; }
      try {
        const tx = db.transaction(["groups", "group_messages", "group_records", "group_meta"], "readonly");
        let exists = false, pending = false;
        for (const name of ["groups", "group_messages", "group_records"]) {
          const count = tx.objectStore(name).count(); count.onsuccess = () => { exists ||= count.result > 0; };
        }
        const meta = tx.objectStore("group_meta").get("global");
        meta.onsuccess = () => { pending = Boolean(meta.result?.clearPending); };
        tx.oncomplete = () => finish(null, { exists, pending });
        tx.onabort = tx.onerror = () => finish(tx.error || new Error("group_storage_failed"));
      } catch (error) { finish(error); }
    };
  });
}
function failGroupSupport(pending = false) {
  disposeGroupSupport();
  // Keep the durable intent intact until recovery really finishes. Switching
  // storage here is for reads after a failed recovery, never before saving a
  // single-chat draft while releasing its writer lock.
  if (pending) useMemoryStorage();
  groupSupportNotice = pending
    ? "上次清空还没做完，旧记录先不显示，这次聊天也不会保存。请刷新页面。"
    : "群聊暂时用不了，群记录都在，单聊可以继续。请刷新后再试。";
  showBanner(groupSupportNotice);
}
async function changeGroupWriter(owned) {
  if (!groupsRuntime) return;
  try { await groupsRuntime.writerChanged(owned); }
  catch {
    let pending = false;
    if (owned) {
      // A quota/closed-connection error in the optional group DB must not
      // strand the main writer lock. Before reading history, still honor an
      // interrupted cross-database clear; uncertain recovery stays hidden.
      try {
        pending = Boolean((await storeGet("app_state", "groups_clear_pending"))?.pending);
        pending ||= (await inspectLocalGroups()).pending;
      } catch { pending = true; }
    }
    failGroupSupport(pending);
  }
}
async function ensureGroupSupport(config = state.config?.group_chat, { recheck = false } = {}) {
  if (groupsRuntime && !recheck) return true;
  const enabled = config?.protocol === "public-group-chat-v1"
    && config.summary_protocol === "public-group-summary-v1"
    && (config.enabled === true || config.gathering_enabled === true);
  let local = { exists: false, pending: false };
  try {
    const clearMarker = await storeGet("app_state", "groups_clear_pending");
    local.pending = Boolean(clearMarker?.pending);
    // The main app already explained its temporary, non-persistent mode. With
    // groups disabled, probing a blocked IDB getter must not replace that notice.
    if (!groupsRuntime && !enabled && !local.pending && state.storageAvailable === false) {
      groupSupportNotice = "";
      return true;
    }
    const inspected = await inspectLocalGroups();
    local = { exists: inspected.exists, pending: local.pending || inspected.pending };
    if (!groupsRuntime && (enabled || local.exists || local.pending)) await installGroupSupport(config, local.exists || local.pending);
    if (local.pending && !state.writerOwned) throw new Error("history_busy");
    if (local.pending) {
      if (clearMarker?.pending) await groupsRuntime.beginClearAll();
      await groupsRuntime.finishClearAll();
    }
    groupSupportNotice = "";
    return true;
  } catch {
    // An interrupted global clear must never expose pre-clear single-chat history.
    // Leave the durable pending marker intact; retry recovery on the next load.
    failGroupSupport(local.pending);
    return false;
  }
}
let groupConfig = null;
const currentGroupConfig = () => state.config?.group_chat || groupConfig;
const groupDay = () => (currentGroupConfig()?.local_preview && currentGroupConfig()?.review_day) || localDayKey();
// Today's group choice overrides the default.
const groupDayDecision = group => group?.dayChoice?.day === groupDay() ? group.dayChoice.decision : state.dayContinuityPreference;
const groupContext = group => ({ provider: state.provider, model: state.model, ...subscriptionReasoningPayload(),
  credential: configured() ? state.credential : "", state_package: state.worldPackage || "",
  ...(currentGroupConfig()?.day_continuity ? { site_day: groupDay(), local_day_key: groupDay(), continuity_decision: groupDayDecision(group) } : { local_day_key: localDayKey() }),
  natural: hasActivities(),
  v2: currentGroupConfig()?.versions?.includes(2) === true });
// Group rounds use the signed world, including its site day. Refresh only
// before a new gathering turn. A receipt lookup must keep its old snapshot.
async function ensureGatheringWorld(group) {
  if (!currentGroupConfig()?.local_preview) await ensureSiteWorld(group.members[0], groupDay);
}
// A warm or cold Android worker can cross midnight without ever opening the
// stage. Resolving presence only normalises the signed world, never a chat.
async function refreshLetterDay() {
  if (!state.writerOwned || !state.account?.signed_in || state.changingAccount || leavingSpace ||
      !state.storageAvailable || state.staleProactiveWorld || historyOrBackgroundBusy()) return false;
  const session = state.account.session_id;
  try {
    await ensureSiteWorld(state.characters[0]?.character_id, localDayKey);
    return state.writerOwned && !state.changingAccount && !leavingSpace && state.account?.session_id === session
      && !state.staleProactiveWorld && statePackageOrder(state.worldPackage).scheduleDate === localDayKey();
  } catch { return false; }
}
async function ensureSiteWorld(characterId, dayFor) {
  const day = dayFor(), previous = state.worldPackage;
  if (statePackageOrder(previous).scheduleDate === day) return;
  const epoch = state.historyEpoch, session = state.account?.session_id;
  const current = () => state.writerOwned && !state.changingAccount && !leavingSpace && state.historyEpoch === epoch
    && state.account?.session_id === session && dayFor() === day;
  if (!current() || !characterById(characterId)) throw Error("record_session_changed");
  const resolve = token => api("/presence/resolve", { method: "POST", timeoutMs: 5000,
    body: JSON.stringify({ request_id: id(), character_id: characterId, state_package: token || "" }) });
  let response;
  try { response = await resolve(previous); }
  catch (error) {
    if (!previous || !current() || state.worldPackage !== previous || !statePackageRecoveryError(error)) throw error;
    response = await resolve("");
  }
  if (!current()) throw Error("record_session_changed");
  if (state.worldPackage === previous && statePackageOrder(response.state_package).scheduleDate === day) {
    await saveWorldPackage(response.state_package);
  }
  if (!current() || statePackageOrder(state.worldPackage).scheduleDate !== day) throw Error("group_day_changed");
}
async function installGroupSupport(config, requirePersistent = false) {
  const { installGroups } = await import("/ui/groups.js");
  groupConfig = config;
  const feature = key => currentGroupConfig()?.features?.[key] === true;
  const dynamic = () => feature("spine") && state.featurePreferences.dynamicPortraits !== false && !reducedMotion();
  const groupHost = {
    isWriter: () => state.writerOwned,
    persistent: () => state.storageAvailable,
    storageName,
    requirePersistent,
    capability: () => state.config?.group_chat || config,
    characters: () => state.characters,
    busy: externalRequestBusy,
    notice: showBanner,
    clockHeaders: chat => ({
      ...conversationHeaders("", chat.recent_history?.at(-1)?.utterances?.at(-1)?.created_at),
      ...(chat.trigger === "proactive" ? {
        "X-Snow-Group-Interval": String(groupsRuntime?.speech(chat.group_id)?.minutes || 0),
        "X-Snow-Record-Session": state.account?.session_id || "guest"
      } : {})
    }),
    context: groupContext, wornLook, ensureGatheringWorld, feature, day: groupDay, dayDecision: groupDayDecision, ui: () => host,
    viewChanged: ({ sameRoom }) => {
      if (groupsRuntime?.visible) {
        roomIntent++;
        wantedCharacter = "";
        if (!sameRoom) leaveChatVoice();
        state.selectionController?.abort();
      }
      if (groupsRuntime?.visible && covered()) go("chat");
      closeDrawers({ restoreFocus: false });
      if (gatheringOpen()) { disposeSingleSpine(); cancelStageArt({ hide: true }); snowFeatureLogic?.reading.cancel(); }
      syncSurface();
      renderCharacters();
      if (groupsRuntime?.visible) return;
      renderScene();
      markRead(state.selected);
    },
    liveGathering: (id, meeting, participants) => {
      const live = gatheringOpen();
      return live && groupsRuntime?.selectedId === id && live.id === meeting && !live.replay &&
        (!participants || live.participants.length === participants.length && participants.every(cid => live.participants.includes(cid)));
    },
    enterScene: async location => { await loadScenery(); scenery?.move({ key: sceneVisualKey(location), location, activity: "小聚" }, () => {}); },
    sceneControls: value => scenery?.controls(value),
    listChanged: renderCharacters,
    errorText: code => errorMessages[code] ? displayError(new Error(code)) : "",
    stageOptions: () => ({ dynamicEnabled: dynamic(), reducedMotion: reducedMotion(), wardrobe }),
    async historyForMember(id) {
      await loadDialogueRecord(id);
      return { thread: await dbGetThread(id), receipts: featureMemories(state.dialogueByCharacter.get(id)?.memories),
        load: key => storeGet("messages", key), decision: state.dayContinuityPreference };
    },
    rememberRound: async (record,result) => {
      if (!feature("shared_memory") || !state.writerOwned || !canRecordNotebook()) return;
      const chat = record.snapshot.envelope.chat;
      for (const [owner,receipts] of Object.entries(result.member_memories || {})) {
        if (!(chat.participants || chat.members).includes(owner)) continue;
        const previous = await loadDialogueRecord(owner);
        if (!canRecordNotebook()) return;
        const next = {...previous,memories:featureMemories(mergeDialogueReceipts(previous.memories, receipts))};
        await saveFeatureState(next.key,next); state.dialogueByCharacter.set(owner,next);
      }
    },
    clearGroupMemory: async groupId => {
      for (const record of await storeAll("app_state")) {
        if (!record.key.startsWith("dialogue_context_v1:")) continue;
        const memories = (record.memories || []).filter(r => !(r.memory.memory_id.startsWith("g:") && r.memory.segment_id === groupId));
        if (memories.length === (record.memories || []).length) continue;
        const next = {...record,memories,sessionContextPackage:""};
        await saveFeatureState(record.key,next); state.dialogueByCharacter.set(record.characterId,next);
      }
    },
    here: analystLocation,
    prepareStatic: async (characterId, signal, expressionState = "neutral") => {
      const character = characterById(characterId);
      const look = wardrobe?.current(characterId);
      if (look) {
        try {
          const image = await verifiedExpressionImage(wardrobe.image(look), look.still.sha256, signal);
          return { ...image, lookId: look.id };
        }
        catch (error) { if (signal.aborted) throw error; }
      }
      try {
        const manifest = await loadExpressionManifest(character, signal);
        const { prepared } = await prepareStagePresentation((manifest.expressions[expressionState] || manifest.expressions.neutral).presentation, signal);
        return prepared;
      } catch (error) {
        if (signal.aborted) throw error;
        return { src: characterAvatar(character)?.src || "", avatar: true, dispose() {} };
      }
    },
    clearSingle: assertGroupCurrent => clearSingleHistorySafely(assertGroupCurrent, { requirePersistent }),
    withNetwork: async action => {
      if (externalRequestBusy() || groupNetworkBusy) throw new Error("subject_generation_busy");
      groupNetworkBusy = true; updateComposerAvailability();
      try { return await action(); }
      finally { groupNetworkBusy = false; updateComposerAvailability(); }
    },
  };
  groupsRuntime = await installGroups(groupHost);
  renderHomeSoon(); // The home offers 发起小聚 and 新建群聊 once groups are here.
}
function presentationFor(characterId = state.selected) {
  return characterId ? state.presentationByCharacter.get(characterId) || null : null;
}
function cancelPresentationQueue(characterId = state.selected, requestId = "", { render = true } = {}) {
  const ready = state.completedPresentationByCharacter.get(characterId);
  if (ready && (!requestId || ready.requestId === requestId)) {
    state.readyReplyIds.delete(ready.messageId);
    ready.controller.abort();
    state.completedPresentationByCharacter.delete(characterId);
  }
  const queue = presentationFor(characterId);
  if (!queue) {
    cancelStageMotion(characterId);
    return false;
  }
  if (requestId && queue.requestId !== requestId) return false;
  queue.cancelled = true;
  queue.controller?.abort();
  queue.resolveDone?.(false);
  if (queue.timer) window.clearTimeout(queue.timer);
  cancelStageMotion(characterId);
  state.presentationByCharacter.delete(characterId);
  if (queue.kind === "communicator" && queue.requestId && typingStateFor(characterId)?.networkDone)
    clearTypingState(characterId, queue.requestId);
  if (render && characterId === state.selected) {
    window.clearTimeout(state.typewriter.timer);
    state.typewriter = { key: "", timer: 0, fullText: "", displayedText: "" };
    renderTimeline();
    renderStage();
  }
  return true;
}
function naturalSpeechParts(value) {
  const text = plain(value).trim();
  if (!text) return [];
  const parts = [];
  let start = 0;
  const closers = new Set(["”", "’", "」", "』", "】", "》", "）", ")"]);
  for (let index = 0; index < text.length; index += 1) {
    const character = text[index];
    let boundary = /[。！？!?]/.test(character);
    if (character === "…" && text[index + 1] === "…") {
      index += 1;
      boundary = true;
    }
    if (!boundary) continue;
    while (index + 1 < text.length && closers.has(text[index + 1])) index += 1;
    const part = text.slice(start, index + 1).trim();
    if (part) parts.push(part);
    start = index + 1;
  }
  const rest = text.slice(start).trim();
  if (rest) parts.push(rest);
  if (parts.length < 2) return parts.length ? parts : [text];
  const merged = [];
  for (let index = 0; index < parts.length; index += 1) {
    const part = parts[index];
    if ([...part].length < 8 && index + 1 < parts.length) {
      parts[index + 1] = `${part}${parts[index + 1]}`;
    } else if ([...part].length < 8 && merged.length) {
      merged[merged.length - 1] += part;
    } else {
      merged.push(part);
    }
  }
  return merged;
}
function expandedPresentationBlocks(sourceBlocks) {
  const blocks = [];
  for (const block of sourceBlocks || []) {
    if (!block) continue;
    if (block.type === "sticker") {
      blocks.push({ ...block });
      continue;
    }
    const paragraphs = plain(block.text).split(/(?:\r?\n){2,}/).map((text) => text.trim()).filter(Boolean);
    for (const paragraph of paragraphs.length ? paragraphs : [plain(block.text).trim()]) {
      const parts = ["message", "speech"].includes(block.type) ? naturalSpeechParts(paragraph) : [paragraph];
      for (const text of parts) {
        if (text) blocks.push({ type: block.type, text });
      }
    }
  }
  return blocks;
}
function deriveDisplayBlocks(sourceBlocks, channel = "text") {
  const blocks = expandedPresentationBlocks(sourceBlocks);
  while (blocks.length > 4) {
    let mergeAt = -1;
    let shortest = Number.POSITIVE_INFINITY;
    for (let index = 0; index < blocks.length - 1; index += 1) {
      const left = blocks[index];
      const right = blocks[index + 1];
      if (left.type === "sticker" || right.type === "sticker" || left.type !== right.type) continue;
      const length = [...plain(left.text)].length + [...plain(right.text)].length;
      if (length < shortest) { shortest = length; mergeAt = index; }
    }
    if (mergeAt < 0) break;
    const left = blocks[mergeAt];
    const right = blocks[mergeAt + 1];
    const separator = left.type === right.type && channel === "text" ? "" : "\n";
    blocks.splice(mergeAt, 2, { type: left.type, text: `${plain(left.text)}${separator}${plain(right.text)}`.trim() });
  }
  return blocks;
}
function presentationBlocks(message) {
  if (message?.committedBlocks?.length) return message.contentBlocks || [];
  if (message?.communicationChannel === "in_person") {
    return message?.contentBlocks?.length ? message.contentBlocks : message?.displayBlocks || [];
  }
  return deriveDisplayBlocks(message?.displayBlocks?.length ? message.displayBlocks : message?.contentBlocks, message?.communicationChannel || "text");
}
function inPersonSurfaceText(blocks, type) {
  const values = (blocks || []).map((block, index) => ({
    index,
    type: block?.type,
    text: plain(block?.text).trim(),
  })).filter((block) => block.type === type && block.text);
  if (type === "action") return values.map((block) => block.text).join("\n");
  let previous = null;
  return values.reduce((combined, block) => {
    if (!previous) {
      previous = block;
      return block.text;
    }
    let separator = "\n";
    if (/\s$/.test(combined) || /^\s/.test(block.text)) separator = "";
    else if (block.index === previous.index + 1) {
      if (/[。！？…]$/.test(previous.text)) separator = /^[A-Za-z0-9]/.test(block.text) ? " " : "";
      else if (/[.!?]$/.test(previous.text)) separator = " ";
      else if (/[A-Za-z0-9][,;:]?$/.test(previous.text) && /^[A-Za-z0-9]/.test(block.text)) separator = " ";
    }
    previous = block;
    return `${combined}${separator}${block.text}`;
  }, "");
}
function visibleBlocksFor(message) {
  const queue = message ? presentationFor(message.characterId || state.selected) : null;
  if (queue && queue.messageId === message?.id) return queue.blocks.slice(0, queue.visibleCount);
  const ready = state.completedPresentationByCharacter.get(message?.characterId);
  if (ready && ready.messageId === message?.id) return presentationBlocks(message).slice(0, ready.visibleCount);
  const streaming = state.streamingPresentationByCharacter.get(message?.characterId);
  if (streaming && streaming.requestId === message?.requestId) return presentationBlocks(message).slice(0, streaming.visibleCount);
  if (message?.communicationChannel === "in_person") {
    return message?.contentBlocks?.length ? message.contentBlocks : message?.displayBlocks || [];
  }
  return message?.displayBlocks?.length ? message.displayBlocks : message?.contentBlocks || [];
}
function speechTypewriterKey(message) {
  return [
    plain(message?.characterId),
    plain(message?.requestId),
    plain(message?.id),
    "complete-speech",
  ].join(":");
}
function timelineTypingMarkup(characterId = state.selected) {
  const pending = typingStateFor(characterId);
  if (pending?.channel !== "text" || !["typing", "segment"].includes(pending.phase)) return "";
  const queue = presentationFor(characterId);
  if (queue?.skip || replyTiming(pending.requestId)?.skip) return "";
  const request = currentThread()?.messages.find(item => item.requestId === pending.requestId && item.role === "user");
  if (request?.replyAs === "voice" && queue?.visibleCount) return "";
  return typingIndicatorMarkup(characterById(characterId), { voice: request?.replyAs === "voice" });
}
function stickerDisplaySource(block) {
  return plain(block?.displaySrc || block?.display_src || block?.thumbnailSrc || block?.thumbnail_src || block?.src);
}
async function preloadStickerBlock(block, timeoutMs = 900, signal = undefined) {
  const src = stickerDisplaySource(block);
  if (!src) return;
  const loading = new Promise((resolve) => {
    const image = new Image();
    image.onload = async () => {
      try { if (image.decode) await image.decode(); } catch { /* decoded fallback remains usable */ }
      resolve();
    };
    image.onerror = resolve;
    void setImage(image, src);
  });
  await Promise.race([loading, abortableDelay(timeoutMs, signal)]);
}
// The visibility cursor never holds a network or database transaction open.
function skipCommunicatorPacing(characterId, timing) {
  if (characterId !== state.selected || currentThread()?.channel !== "text" || timing?.skip) return true;
  return hasActivities() ? !chatVisible() || groupsRuntime?.visible : Boolean(timing?.recovery || quietPresentation());
}
function flushCommunicatorPresentation(characterId = state.selected, { render = true } = {}) {
  const pending = typingStateFor(characterId);
  const timing = pending?.channel === "text" ? replyTiming(pending.requestId) : null;
  if (timing) timing.skip = true;
  const queue = presentationFor(characterId);
  if (queue?.kind !== "communicator") return false;
  queue.skip = true;
  queue.visibleCount = queue.blocks.length;
  const streaming = state.streamingPresentationByCharacter.get(characterId);
  if (streaming?.requestId === queue.requestId) streaming.visibleCount = streaming.receivedCount;
  if (render && characterId === state.selected) renderTimeline();
  void driveCommunicatorReply(queue);
  return true;
}
function enqueueCommunicatorReply(characterId, requestId, message, { terminal = false, start = true } = {}) {
  let queue = presentationFor(characterId);
  if (queue?.kind !== "communicator" || queue.requestId !== requestId) {
    cancelPresentationQueue(characterId, "", { render: false });
    let resolveDone;
    const done = new Promise(resolve => { resolveDone = resolve; });
    queue = { kind: "communicator", characterId, requestId, messageId: message.id,
      blocks: [], visibleCount: hasActivities() ? replyTiming(requestId)?.replayedCount || 0 : 0, terminal: false, running: false, cancelled: false, version: 0,
      controller: new AbortController(), skip: false, artificialSpent: 0, lastDeliveredAt: 0,
      done, resolveDone };
    state.presentationByCharacter.set(characterId, queue);
  }
  const timing = replyTiming(requestId);
  queue.blocks = presentationBlocks(message);
  queue.version += 1;
  queue.messageId = message.id;
  queue.terminal ||= terminal;
  queue.skip ||= skipCommunicatorPacing(characterId, timing);
  if (queue.skip) {
    if (timing) timing.skip = true;
    queue.visibleCount = queue.blocks.length;
  }
  // Let the terminal handler finish its scene/status bookkeeping before a…
  if (start) void Promise.resolve().then(() => driveCommunicatorReply(queue));
  syncFastForward();
  return queue;
}
async function driveCommunicatorReply(queue) {
  if (queue.running || queue.cancelled || presentationFor(queue.characterId) !== queue) return;
  queue.running = true;
  const owns = () => !queue.cancelled && presentationFor(queue.characterId) === queue
    && ownsTypingState(queue.characterId, queue.requestId);
  try {
    while (owns() && queue.visibleCount < queue.blocks.length) {
      const timing = replyTiming(queue.requestId);
      queue.skip ||= skipCommunicatorPacing(queue.characterId, timing);
      if (queue.skip) {
        if (timing) timing.skip = true;
        queue.visibleCount = queue.blocks.length;
        break;
      }
      const index = queue.visibleCount;
      const began = performance.now();
      const prior = index === 0 ? timing?.sentAt ?? began : queue.lastDeliveredAt || began;
      const elapsedBefore = Math.max(0, began - prior);
      const spentBefore = queue.artificialSpent;
      let plannedVersion = -1;
      let plannedWait = 0;
      if (index > 0 || timing?.feedbackAllowed || (hasActivities() && !timing?.voice)) updateTypingPhase(queue.characterId, queue.requestId, "segment");
      while (owns() && !queue.skip && !skipCommunicatorPacing(queue.characterId, timing)) {
        // Replan remaining whole bubbles when more confirmed blocks arrive.
        if (plannedVersion !== queue.version) {
          if (hasActivities() && !timing?.voice) {
            plannedWait = typingDelay(queue.blocks[index], queue.requestId, index);
          } else if (hasActivities()) {
            const gap = reducedMotion() ? 125 : Math.min(420, 170 + plain(queue.blocks[index - 1]?.text).length * 5);
            plannedWait = index ? Math.max(0, gap - elapsedBefore) : 0;
          } else {
            plannedWait = communicatorDelayPlan(queue.blocks.slice(index).map(block => plain(block.text)),
              queue.requestId, index, elapsedBefore, spentBefore, queue.terminal)[0] || 0;
          }
          plannedVersion = queue.version;
        }
        const remaining = plannedWait - (performance.now() - began);
        if (remaining <= 0) break;
        await abortableDelay(Math.min(32, remaining), queue.controller.signal);
      }
      const added = Math.min(COMMUNICATOR_TIMING.artificialBudget - queue.artificialSpent,
        Math.max(0, performance.now() - began));
      queue.artificialSpent += added;
      if (timing) { timing.naturalWaitMs += added; timing.segmentSpent = queue.artificialSpent; }
      if (!owns()) return;
      queue.skip ||= skipCommunicatorPacing(queue.characterId, timing);
      if (queue.skip && timing) timing.skip = true;
      queue.visibleCount = queue.skip ? queue.blocks.length : index + 1;
      queue.lastDeliveredAt = performance.now();
      if (timing) { timing.presented = true; timing.lastBodyPaintAt = queue.lastDeliveredAt; }
      updateTypingPhase(queue.characterId, queue.requestId, queue.visibleCount < queue.blocks.length || !queue.terminal ? "segment" : "presenting");
    }
    if (owns() && queue.terminal && queue.visibleCount === queue.blocks.length) {
      state.presentationByCharacter.delete(queue.characterId);
      clearTypingState(queue.characterId, queue.requestId);
      queue.resolveDone(true);
    }
  } catch (error) {
    if (error?.name !== "AbortError" && presentationFor(queue.characterId) === queue) {
      queue.visibleCount = queue.blocks.length;
      queue.skip = true;
      if (replyTiming(queue.requestId)) replyTiming(queue.requestId).skip = true;
      if (queue.terminal) {
        state.presentationByCharacter.delete(queue.characterId);
        clearTypingState(queue.characterId, queue.requestId);
        queue.resolveDone(false);
      }
    }
  } finally {
    queue.running = false;
    syncFastForward();
    if (queue.characterId === state.selected) renderTimeline();
  }
}
async function presentAssistantTurn(characterId, requestId, message, { visibleCount = 0 } = {}) {
  if (featureEnabled("chat_latency_v2") && message.communicationChannel === "text") {
    return enqueueCommunicatorReply(characterId, requestId, message, { terminal: true }).done;
  }
  if (!ownsTypingState(characterId, requestId)) return false;
  const blocks = presentationBlocks(message);
  const inPerson = message.communicationChannel === "in_person";
  cancelPresentationQueue(characterId, "", { render: false });
  if (!blocks.length || !ownsTypingState(characterId, requestId)) return false;
  const queue = {
    characterId,
    requestId,
    messageId: message.id,
    blocks,
    visibleCount: inPerson ? blocks.length : Math.max(1, Math.min(blocks.length, visibleCount)),
    timer: 0,
    cancelled: false,
    controller: new AbortController(),
    skip: false,
  };
  const ownsPresentation = () => !queue.cancelled && state.presentationByCharacter.get(characterId) === queue
    && (!typingStateFor(characterId) || ownsTypingState(characterId, requestId));
  const revealCounts = blocks.length <= 4
    ? blocks.map((_block, index) => index + 1)
    : [1, 2, 3, blocks.length];
  state.presentationByCharacter.set(characterId, queue);
  if (inPerson && characterId === state.selected && ownsChatVoice(typingStateFor(characterId)?.visit) && $("chat-app").dataset.channel === "in_person"
      && message.status === "sent" && inPersonSurfaceText(blocks, "speech")) {
    queue.waitingForSound = true;
    const track = window.projectSnowVoice?.stage(message, true);
    if (track?.waiting) {
      renderStage();
      const stop = () => track.skip();
      queue.controller.signal.addEventListener("abort", stop, { once: true });
      await track.ready;
      queue.controller.signal.removeEventListener("abort", stop);
    }
    queue.waitingForSound = false;
    if (!ownsPresentation()) return false;
  }
  updateTypingPhase(characterId, requestId, "presenting");
  syncFastForward();
  if (characterId === state.selected) {
    renderTimeline();
    renderStage();
  }
  try {
    if (inPerson) {
      const completeSpeech = inPersonSurfaceText(blocks, "speech");
      if (characterId === state.selected && completeSpeech && !(snowFeatureLogic?.reading.owns(speechTypewriterKey(message)))) {
        await waitForTypewriterCompletion(
          speechTypewriterKey(message),
          completeSpeech,
          queue.controller.signal,
        );
      }
    } else {
      const metrics = replyTiming(requestId);
      let spent = metrics?.segmentSpent || 0;
      for (let step = 1; step < revealCounts.length && queue.visibleCount < blocks.length; step += 1) {
        if (!ownsPresentation()) return false;
        const previousCount = revealCounts[step - 1];
        const visibleCount = revealCounts[step];
        if (visibleCount <= queue.visibleCount) continue;
        const revealed = blocks.slice(previousCount, visibleCount);
        const hasSticker = revealed.some((item) => item.type === "sticker");
        const previousTextLength = [...plain(blocks[Math.max(0, previousCount - 1)]?.text)].length;
        const totalWait = featureEnabled("chat_latency_v2") ? segmentWait(previousTextLength, spent, quietPresentation() || queue.skip) : hasSticker
          ? requestDelay(requestId, `sticker:${step}`, 2200, 3000)
          : Math.max(2800, Math.min(4200, 2200 + previousTextLength * 35));
        const readingWait = featureEnabled("chat_latency_v2") ? 0 : Math.min(totalWait, requestDelay(requestId, `reading:${step}`, 800, 1400));
        updateTypingPhase(characterId, requestId, "reading");
        if (!reducedMotion()) await abortableDelay(readingWait, queue.controller.signal);
        if (!ownsPresentation()) return false;
        updateTypingPhase(characterId, requestId, "segment");
        const preload = hasSticker
          ? Promise.all(revealed.filter((item) => item.type === "sticker").map((item) => preloadStickerBlock(item, 1200, queue.controller.signal)))
          : Promise.resolve();
        if (featureEnabled("chat_latency_v2")) {
          // Artwork decoding never holds back already available text.
          void preload.catch(() => {});
          const began = performance.now();
          const wait = Math.max(0, totalWait - (metrics?.lastBodyPaintAt ? began - metrics.lastBodyPaintAt : 0));
          while (!queue.skip && !quietPresentation() && performance.now() - began < wait) {
            await abortableDelay(Math.min(32, wait - (performance.now() - began)), queue.controller.signal);
          }
          if (metrics) metrics.naturalWaitMs += performance.now() - began;
          spent += totalWait;
          if (metrics) metrics.segmentSpent = spent;
        } else if (!reducedMotion()) await Promise.all([abortableDelay(totalWait - readingWait, queue.controller.signal), preload]);
        else await preload;
        if (!ownsPresentation()) return false;
        queue.visibleCount = queue.skip ? blocks.length : visibleCount;
        if (metrics) metrics.lastBodyPaintAt = performance.now();
        updateTypingPhase(characterId, requestId, "presenting");
        if (characterId === state.selected) {
          renderTimeline();
          renderStage();
        }
      }
    }
  } catch (error) {
    if (error?.name === "AbortError") return false;
    throw error;
  }
  if (characterId === state.selected) {
    renderTimeline();
    renderStage();
  }
  if (state.presentationByCharacter.get(characterId) === queue) {
    state.presentationByCharacter.delete(characterId);
  }
  syncFastForward();
  if (characterId === state.selected) {
    renderTimeline();
    renderStage();
  }
  return true;
}
function ownsTypingState(characterId, requestId) {
  const pending = typingStateFor(characterId);
  return Boolean(pending && pending.requestId === requestId);
}
function typingIndicatorMarkup(character, { includeAvatar = true, voice = false } = {}) {
  return `<span class="typing-indicator${voice ? " with-speech" : ""}" role="status" aria-busy="true">${includeAvatar ? avatarMarkup(character, { priority: true }) : ""}<span class="typing-dots" aria-hidden="true"><i></i><i></i><i></i></span><span class="${voice ? "speaking-status" : "sr-only"}">${escapeHtml(character?.display_name || "她")}${voice ? "正在说话中…" : "正在输入"}</span></span>`;
}
function renderRequestStatus() {
  const target = $("request-status"), thread = currentThread(), channel = thread?.channel || "text";
  const pendingState = typingStateFor(), pending = pendingState?.channel === channel ? pendingState : null;
  const statusKey = requestStatusKey(state.selected, channel), owner = state.requestStatusOwnerByCharacter.get(statusKey);
  const belongsToSegment = !owner?.segmentId || owner.segmentId === thread?.conversationSegmentId;
  const text = belongsToSegment ? state.requestStatusByCharacter.get(statusKey) || "" : "";
  target.setAttribute("aria-busy", pending ? "true" : "false");
  target.textContent = text;
  const recovery = belongsToSegment ? state.requestRecoveryByCharacter.get(statusKey) : "";
  const add = (label, className, run) => target.append(" ", h(`button.btn.sm.${className}`, { disabled: globalRequestBusy(), onclick: run }, label));
  if (recovery === "configure_line") add("配置 API", "request-recovery", () => void openConnect());
  if (recovery === "refresh_scene") add("重新读取", "request-recovery", async () => {
    if (globalRequestBusy()) return;
    try {
      await resolvePresence();
      state.requestRecoveryByCharacter.delete(statusKey);
      setRequestStatus(state.selected, "");
    } catch (error) { setRequestStatus(state.selected, `没有读到：${displayError(error)}`, "", "refresh_scene"); }
  });
  // The face-to-face surface has no timeline, so its failures are offered here.
  if (!pending && channel === "in_person") {
    const failed = [...(thread?.messages || [])].reverse().find((message) => message.role === "user" && message.communicationChannel === channel
      && (!thread.conversationSegmentId || message.conversationSegmentId === thread.conversationSegmentId));
    if (failed?.status === "failed") {
      add(retryLabel(failed), "request-retry", () => retryMessage(failed.id));
      target.lastElementChild.dataset.retryMessage = failed.id;
      if (LINE_PROBLEMS.has(failed.errorCode)) add("重新接通", "request-connect", () => void openConnect());
    }
  }
  if (!pending && recovery === "recover_arrival") add("看看她的回应", "request-recovery", () => recoverPresenceArrival(state.selected));
  syncFastForward();
}
function requestStatusKey(characterId, channel = currentThread()?.channel || "text") {
  return `${characterId}:${channel === "in_person" ? "in_person" : "text"}`;
}
function setRequestStatus(characterId, message, requestId = "", recoveryAction = "") {
  if (!characterId) return;
  if (requestId && !ownsTypingState(characterId, requestId)) return;
  const thread = state.threads.get(characterId);
  const requestMessage = requestId ? thread?.messages.find(item => item.requestId === requestId) : null;
  const channel = requestMessage?.communicationChannel || typingStateFor(characterId)?.channel || thread?.channel || "text";
  const key = requestStatusKey(characterId, channel);
  if (message) {
    state.requestStatusByCharacter.set(key, plain(message));
    state.requestStatusOwnerByCharacter.set(key, { requestId, segmentId: requestMessage?.conversationSegmentId || thread?.conversationSegmentId || "" });
  } else {
    state.requestStatusByCharacter.delete(key);
    state.requestStatusOwnerByCharacter.delete(key);
  }
  if (recoveryAction) state.requestRecoveryByCharacter.set(key, recoveryAction);
  else state.requestRecoveryByCharacter.delete(key);
  if (characterId === state.selected) renderRequestStatus();
}
function setTypingState({ characterId, requestId, channel, phase = "typing", visit = chatVisit }) {
  if (!characterId || !requestId) return;
  if (characterId === state.selected && ownsChatVoice(visit)) window.projectSnowVoice?.hush();
  const current = typingStateFor(characterId);
  if (current && current.requestId !== requestId) {
    cancelPresentationQueue(characterId, current.requestId);
  }
  const typing = new TypingIndicatorState({ characterId, requestId, channel, phase });
  typing.visit = visit;
  state.typingByCharacter.set(characterId, typing);
  if ($("stop-waiting")) $("stop-waiting").disabled = false;
  if (characterId === state.selected) {
    renderRequestStatus();
    if (channel === "text") renderTimeline();
    if (channel === "in_person") renderStage();
  }
  updateComposerAvailability();
}
function updateTypingPhase(characterId, requestId, phase) {
  const current = typingStateFor(characterId);
  if (!current || current.requestId !== requestId) return;
  current.phase = phase;
  state.typingByCharacter.set(characterId, current);
  if (characterId === state.selected) {
    renderRequestStatus();
    if (current.channel === "text") { renderTimeline(); renderCharacters(); }
    if (current.channel === "in_person") renderStage();
  }
}
function clearTypingState(characterId, requestId) {
  const current = typingStateFor(characterId);
  if (!current || (requestId && current.requestId !== requestId)) return;
  state.typingByCharacter.delete(characterId);
  if (characterId === state.selected) {
    renderRequestStatus();
    if (current.channel === "text") { renderTimeline(); renderCharacters(); }
    if (current.channel === "in_person") renderStage();
  }
  updateComposerAvailability();
}
function bindAvatarImages(root = document) {
  root.querySelectorAll(".portrait img").forEach((image) => {
    image.closest(".snow-empty-avatar")?.classList.toggle("has-image", image.complete && image.naturalWidth > 0);
    if (image.dataset.bound) return;
    image.dataset.bound = "1";
    image.addEventListener("error", () => {
      image.closest(".portrait")?.classList.remove("has-image");
      image.remove();
    }, { once: true });
    image.addEventListener("load", () => image.closest(".portrait")?.classList.add("has-image"), { once: true });
  });
  root.querySelectorAll(".content-sticker img").forEach((image) => {
    if (image.dataset.bound) return;
    image.dataset.bound = "1";
    image.addEventListener("error", () => image.remove(), { once: true });
  });
  bindStickerImages(root);
}
const activeStickerGifs = new Set();
let stickerObserver = null;
function refreshAnimatedStickers() {
  activeStickerGifs.clear();
  const limit = quietPresentation() || document.documentElement.dataset.motionLevel === "light" ? 0 : 3;
  for (const image of document.querySelectorAll('.content-sticker img[data-animated="true"]')) {
    const animate = image.dataset.visible === "true" && activeStickerGifs.size < limit;
    const source = animate ? image.dataset.animatedSrc : image.dataset.staticSrc;
    if (source && image.getAttribute("src") !== source) void setImage(image, source);
    if (animate) activeStickerGifs.add(image);
  }
}
function bindStickerImages(root = document) {
  const images = [...root.querySelectorAll('.content-sticker img[data-animated="true"]')];
  for (const image of activeStickerGifs) {
    if (!document.contains(image)) activeStickerGifs.delete(image);
  }
  if (!images.length || !("IntersectionObserver" in window)) return;
  if (!stickerObserver) {
    stickerObserver = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        const image = entry.target;
        image.dataset.visible = entry.isIntersecting ? "true" : "false";
      }
      refreshAnimatedStickers();
    }, { rootMargin: "120px 0px" });
  }
  images.forEach((image) => {
    if (image.dataset.stickerObserved) return;
    image.dataset.stickerObserved = "true";
    stickerObserver.observe(image);
  });
}
// The saved reply may already contain the entire turn. Sidebars and search
// share the timeline cursor, without changing the durable signed message.
function releasedMessage(message) {
  if (message.role !== "assistant") return message;
  if (state.readyReplyIds.has(message.id)) return null;
  const queue = presentationFor(message.characterId);
  if (queue?.messageId === message.id && queue.waitingForSound) return null;
  const contentBlocks = visibleBlocksFor(message);
  if (!contentBlocks.length) return message.contentBlocks?.length ? null : message;
  return { ...message, contentBlocks, content: renderBlocksText(contentBlocks) };
}
function lastLine(message) {
  if (!message) return "";
  if (message.role === "assistant" && message.replyAs === "voice") return "〔语音消息〕";
  const last = message.role === "assistant" && message.communicationChannel === "text" ? message.contentBlocks?.at(-1) : null;
  const sticker = last ? (last.type === "sticker" ? last : null) : message.contentBlocks?.find(item => item.type === "sticker");
  const body = last ? last.text : message.content;
  const text = body ? body.replace(/\s+/g, " ").slice(0, 60) : sticker ? `〔${sticker.caption || "表情"}〕` : "";
  return text && message.role === "user" ? `我：${text}` : text;
}
function conversationRows() {
  const people = state.characters.map((character, order) => {
    const characterId = character.character_id, thread = state.threads.get(characterId);
    let last;
    for (let index = (thread?.messages?.length || 0) - 1; index >= 0; index--) {
      const message = thread.messages[index];
      if (message.role !== "user" && message.status !== "sent" && presentationFor(characterId)?.messageId !== message.id) continue;
      last = releasedMessage(message);
      if (last) break;
    }
    return { kind: "character", id: characterId, name: character.display_name, character, order, at: last?.createdAt || 0, place: presenceOf(characterId).location, text: lastLine(last) || presenceOf(characterId).activity,
      unread: unreadCount(characterId), pinned: state.pinnedCharacters.has(characterId), tokens: [character.display_name, ...(character.aliases || []),
        ...(character.search_tokens || []), ...(LOCAL_PINYIN_TOKENS[characterId] || [])] };
  });
  const groups = (groupsRuntime?.rows?.() || []).map((row, order) => ({ ...row, kind: "group", order, tokens: [row.name, ...row.members.map(member => characterById(member)?.display_name || "")] }));
  return [...groups, ...people].sort((a, b) => Number(b.pinned) - Number(a.pinned) || b.at - a.at || a.order - b.order);
}
// A desktop rail remains beside home and settings. Yield the first paint
// and portrait fetch before observing that rail. On phones it is covered.
let contactObserver, railReady = false;
function contactListVisible() {
  const { view, channel } = $("chat-app").dataset;
  if (document.hidden) return false;
  if (channel === "in_person") return communicatorOpen();
  return view === "list" || !PHONE.matches && (view === "chat" || railReady);
}
function syncContactPhotos() {
  contactObserver?.disconnect();
  const list = $("character-list");
  if (!list || !contactListVisible()) return;
  const reveal = image => {
    if (!list.contains(image) || image.hasAttribute("src")) return;
    const src = image.dataset.contactSrc;
    if (!ios.available) { image.src = src; return; }
    if (image.dataset.fetching === src) return;
    image.dataset.fetching = src;
    void ios.image(src).then(local => {
      if (image.dataset.fetching !== src || !list.contains(image) || image.dataset.contactSrc !== src) return;
      delete image.dataset.fetching;
      image.src = local || src;
    });
  };
  if ("IntersectionObserver" in window) contactObserver ??= new IntersectionObserver(entries => {
    for (const entry of entries) if (entry.isIntersecting && contactListVisible()) {
      contactObserver.unobserve(entry.target); reveal(entry.target);
    }
  }, { root: list, rootMargin: "42px" });
  for (const image of list.querySelectorAll("img[data-contact-src]:not([src])")) {
    if (contactObserver) contactObserver.observe(image);
    else reveal(image);
  }
}
// 对话露在外面时才标出正在聊的人或群；回到首页、设置或手机的列表页就不标。
const rowOpen = ({ group, character }) => !covered() && (group ? groupsRuntime?.selectedId === group : character === state.selected && !groupsRuntime?.visible);
// A row with unchanged words is kept as it is, so its mark is set here and not in the markup.
function markOpenRow() {
  for (const row of document.querySelectorAll("#character-list .row-main")) row.setAttribute("aria-current", rowOpen(row.dataset));
}
function rowMarkup(row) {
  const current = rowOpen({ [row.kind]: row.id });
  const picture = row.kind === "group"
    ? `<span class="trio">${row.members.slice(0, 3).map(member => avatarMarkup(characterById(member), { contact: true })).join("")}</span>`
    : row.unread ? `<span class="ring">${avatarMarkup(row.character, { priority: current, contact: true })}</span>` : avatarMarkup(row.character, { priority: current, contact: true });
  const mark = row.kind === "character" ? ` data-snow-character="${escapeHtml(row.id)}"` : "";
  const key = row.kind === "group" ? `data-group="${escapeHtml(row.id)}"` : `data-character="${escapeHtml(row.id)}"`;
  return `<div class="row${row.at ? "" : " quiet"}" role="listitem" data-ui-key="${row.kind}-${escapeHtml(row.id)}"${mark}><button class="row-main" type="button" ${key}>${picture}<span class="row-copy"><span class="row-top"><b>${escapeHtml(row.name)}</b>${row.at ? `<time>${escapeHtml(shortTime(row.at))}</time>` : row.place ? `<small>${escapeHtml(row.place)}</small>` : ""}</span><span class="row-last">${row.pinned ? iconMarkup("pinned") : ""}${row.muted ? iconMarkup("mute") : ""}<span>${escapeHtml(row.text)}</span></span></span>${row.unread ? `<span class="badge" aria-label="${row.unread} 条未读">${row.unread > 99 ? "99+" : row.unread}</span>` : ""}</button></div>`;
}
let searchRun = 0;
function renderCharacters() {
  if (letterWorker) return;
  renderHomeSoon(); // It shows the same names, places and unread counts.
  const list = $("character-list"), query = normalizedSearch($("character-search").value), rows = conversationRows();
  let shown = rows;
  if (query) {
    const exact = rows.filter(row => row.tokens.some(token => normalizedSearch(token) === query));
    shown = exact.length ? exact : rows.filter(row => row.tokens.some(token => normalizedSearch(token).includes(query)));
  }
  reconcileMarkup(list, shown.map(rowMarkup).join("") || (state.characters.length && !query ? "" : query ? '<p class="rows-note">没有叫这个名字的角色或群。</p>' : ""));
  markOpenRow();
  bindAvatarImages(list);
  syncContactPhotos();
  const dot = document.querySelector(".tab-dot");
  if (dot) {
    const total = rows.reduce((n, row) => n + (row.muted ? 0 : row.unread || 0), 0);
    dot.hidden = !total;
    dot.textContent = !total ? "" : total > 99 ? "99+" : String(total);
    dot.setAttribute("aria-hidden", "true");
    dot.parentElement.setAttribute("aria-description", total + " 条未读");
  }
  const run = ++searchRun;
  if (query.length >= 2) window.setTimeout(() => { if (run === searchRun) void searchMessages(query, run); }, 220);
}
async function searchMessages(query, run) {
  const { findMessages } = await import("/ui/search.js");
  const hits = await findMessages(query, { single: async () => (await storeAll("messages")).map(normalizeMessage).map(releasedMessage).filter(Boolean), groups: () => groupsRuntime?.search($("character-search").value.trim()) || [] });
  if (run !== searchRun || !hits.length) return;
  $("character-list").append(h("p.rows-note", {}, "聊天内容"), ...hits.map(hit => {
    const owner = hit.groupId ? null : characterById(hit.characterId);
    return h("div.row", { role: "listitem" }, h("button.row-main", { onclick: () => void (hit.groupId ? openGroup(hit.groupId, hit.messageId) : showMessage(hit.messageId)) },
      h("span.row-copy", {}, h("span.row-top", {}, h("b", {}, owner?.display_name || hit.title), h("time", {}, shortTime(hit.at))),
        h("span.row-hit", {}, hit.before, h("mark", {}, hit.match), hit.after))));
  }));
}
async function openGroup(groupId, messageId = "") {
  showCommunicator(false, { focus: false });
  if (!groupsRuntime) return;
  wantedCharacter = "";
  ++roomIntent;
  const opened = groupsRuntime.openGroup(groupId, messageId);
  if (route().view !== "chat") go("chat");
  return opened;
}
function rowMenu(button) {
  const characterId = button.dataset.character, groupId = button.dataset.group;
  if (groupId) return groupsRuntime?.rowMenu?.(groupId, button);
  const pinned = state.pinnedCharacters.has(characterId);
  menu(button, [
    { label: pinned ? "取消置顶" : "置顶", icon: "pinned", run: () => void togglePinned(characterId) },
    unreadCount(characterId) ? { label: "标为已读", icon: "check", run: () => saveUnread(characterId) } : null,
    { label: "资料卡", icon: "id", run: async () => { if (await openCharacter(characterId)) openDrawer("info-panel"); } },
  ]);
}
async function togglePinned(characterId) {
  if (state.pinnedCharacters.has(characterId)) state.pinnedCharacters.delete(characterId); else state.pinnedCharacters.add(characterId);
  renderCharacters();
  await saveUiPreferences();
}
function renderHeader() {
  const character = currentCharacter();
  if (!character) return;
  const where = presenceOf(character.character_id);
  $("chat-title").textContent = `和${character.display_name}的聊天`;
  reconcileMarkup($("active-character"), `${avatarMarkup(character, { priority: true })}<span class="who"><b>${escapeHtml(character.display_name)}</b><small>${escapeHtml(presenceText(character.character_id) || "正在联系")}</small></span>`);
  bindAvatarImages($("active-character"));
  $("active-character").setAttribute("aria-label", `${character.display_name}，打开资料卡`);
  $("where-she-is").textContent = where.location ? `在${where.location}` : "还不知道她在哪";
  fillAvatar($("stage-header-avatar"), character, { thumbnail: true, priority: true });
  $("stage-character-name").textContent = character.display_name;
  if (gatheringOpen()) return;
  $("stage-speaker").textContent = character.display_name;
  delete $("stage-dialogue").dataset.snowCharacter;
}
async function loadCharacters({ select = true } = {}) {
  const payload = await takeBootRequest("/characters");
  state.characters = payload.characters || [];
  // An unclaimed, pre-upgrade history may outlive an anonymous visitor cookie.
  // Check its scene in parallel with the local reads, keeping messages, drafts
  // and in-flight recovery snapshots intact even when the subject changed.
  const verifyLegacy = select && accountSpace?.legacy && state.config?.accounts?.enabled && state.worldPackage
    ? checkWorldOwner(state.account?.session_id, state.worldPackage) : null;
  await Promise.all([verifyLegacy, ...state.characters.map((character) => dbGetThread(character.character_id, 1))]);
  await restoreInterruptedChatRequests();
  renderCharacters();
  if (select) {
    void loadOptionalModule("/ui/news.js").then(module => module.startHomeServices(host)).catch(() => {});
    if (!configured() && localPreferences.getItem(WELCOME_KEY) !== "seen")
      void openLazily("/ui/connect.js", module => module.openWelcome(host));
  }
  const remembered = state.characters.find(item => item.character_id === plain(state.featurePreferences?.lastCharacterId));
  const initial = remembered || state.characters[0];
  // Somebody may already have been clicked while the page was starting.
  if (select && !state.selected && !wantedCharacter && initial) await selectCharacter(initial.character_id);
  renderCharacters();
}
function sceneKeyForLocation(location) {
  return sceneVisualKey(location);
}
function cachedSceneForCharacter(characterId) {
  const decoded = decodeStatePackage(state.worldPackage || "");
  const presence = decoded.presence || decoded.world?.presence || {};
  const item = presence[characterId] || {};
  const analystLocation = decoded.analyst_location || decoded.world?.analyst_location || null;
  const location = item.location || null;
  if (!location) return null;
  return {
    analyst_location: analystLocation,
    character_location: location,
    character_activity: item.activity || "正在这里",
    visual_key: sceneKeyForLocation(location),
    co_located: Boolean(analystLocation && analystLocation === location),
    state_scope: item.state_scope || "session_simulation",
  };
}
function fillAvatar(node, character, { thumbnail = true, priority = false } = {}) {
  if (!node || !character) return;
  const temporary = document.createElement("div");
  temporary.innerHTML = avatarMarkup(character, { thumbnail, priority });
  const source = temporary.firstElementChild;
  node.className = `${source.className} ${node.id === "stage-header-avatar" ? "" : ""}`.trim();
  node.style.cssText = source.getAttribute("style") || "";
  node.innerHTML = source.innerHTML;
  delete node.dataset.stagePortraitKey;
  delete node.dataset.expressionCharacterId;
  delete node.dataset.expressionState;
  bindAvatarImages(node.parentElement || node);
}
function expressionStateForMessage(message) {
  return normalizeExpressionState(
    message?.expressionState ?? message?.expression_state,
    message?.communicationChannel || message?.communication_channel || "in_person",
  );
}
function expressionManifestUrlForCharacter(character) {
  const advertised = plain(character?.expression_manifest_url || character?.expressionManifestUrl).trim();
  const candidate = advertised || (character?.character_id === MIA_CHARACTER_ID ? MIA_BUNDLED_EXPRESSION_MANIFEST : "");
  if (!candidate) return "";
  try {
    const parsed = new URL(candidate, window.location.origin);
    if (parsed.origin !== window.location.origin) return "";
    return `${parsed.pathname}${parsed.search}`;
  } catch {
    return "";
  }
}
function expressionAssetUrl(value, manifestUrl) {
  const candidate = plain(value).trim();
  if (!candidate) return "";
  try {
    const manifestAbsolute = new URL(manifestUrl, window.location.origin);
    const expressionMarker = manifestAbsolute.pathname.indexOf("/expressions/");
    const packageBase = expressionMarker >= 0
      ? new URL(`${manifestAbsolute.pathname.slice(0, expressionMarker + 1)}`, window.location.origin)
      : manifestAbsolute;
    const parsed = new URL(candidate, candidate.startsWith("expressions/") ? packageBase : manifestAbsolute);
    if (parsed.origin !== window.location.origin) return "";
    return `${parsed.pathname}${parsed.search}`;
  } catch {
    return "";
  }
}
function expressionHash(value) {
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value) ? value : "";
}
function expressionManifestHashes(character, manifestUrl) {
  if (manifestUrl === MIA_BUNDLED_EXPRESSION_MANIFEST && character?.character_id === MIA_CHARACTER_ID) {
    return MIA_BUNDLED_EXPRESSION_MANIFEST_HASHES;
  }
  return [expressionHash(character?.expression_manifest_sha256 || character?.expressionManifestSha256)];
}
async function verifiedExpressionBytes(url, expectedHashes, maximum, signal) {
  const hashes = Array.isArray(expectedHashes) ? expectedHashes : [expectedHashes];
  if (!hashes.length || hashes.some(value => !expressionHash(value))) throw new Error("expression_digest_missing");
  const target = new URL(url, window.location.origin);
  if (target.origin !== window.location.origin || target.username || target.password) throw new Error("expression_asset_invalid");
  if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
  const cacheKey = `${target.href}:${hashes.join(":")}`;
  const cached = state.expressionBytesCache.get(cacheKey);
  if (cached) {
    if (cached.byteLength > maximum) throw new Error("expression_asset_too_large");
    state.expressionBytesCache.delete(cacheKey);
    state.expressionBytesCache.set(cacheKey, cached);
    return cached;
  }
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.addEventListener("abort", abort, { once: true });
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; abort(); }, EXPRESSION_FETCH_TIMEOUT_MS);
  const verify = async response => {
    if (!response.ok || Number(response.headers.get("content-length")) > maximum || !response.body) throw new Error("expression_asset_unavailable");
    const reader = response.body.getReader();
    const chunks = [];
    let total = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        total += value.byteLength;
        if (total > maximum) throw new Error("expression_asset_too_large");
        chunks.push(value);
      }
    } catch (error) {
      void reader.cancel().catch(() => {});
      throw error;
    } finally { reader.releaseLock(); }
    const bytes = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
    const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), value => value.toString(16).padStart(2, "0")).join("");
    if (controller.signal.aborted) throw new DOMException("Aborted", "AbortError");
    if (!hashes.includes(digest)) throw new Error("expression_asset_hash_mismatch");
    return bytes;
  };
  try {
    const local = ios.available && await ios.expression(url, verify, controller.signal);
    if (controller.signal.aborted) throw new DOMException("Aborted", "AbortError");
    const bytes = local || await verify(await fetch(target.href, {
      signal: controller.signal, credentials: "same-origin", redirect: "error", cache: "force-cache",
    }));
    state.expressionBytesCache.set(cacheKey, bytes);
    let retained = [...state.expressionBytesCache.values()].reduce((size, value) => size + value.byteLength, 0);
    while (state.expressionBytesCache.size > 32 || retained > EXPRESSION_IMAGE_MAX_BYTES) {
      const oldestKey = state.expressionBytesCache.keys().next().value;
      retained -= state.expressionBytesCache.get(oldestKey).byteLength;
      state.expressionBytesCache.delete(oldestKey);
    }
    return bytes;
  } catch (error) {
    if (timedOut && !signal?.aborted) throw new Error("expression_asset_timeout");
    throw error;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  }
}
function expressionImageDataUrl(bytes, mediaType, signal) {
  // Production CSP permits data: images.
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    let settled = false;
    let timer = null;
    const finish = (callback, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
      reader.onload = null;
      reader.onerror = null;
      reader.onabort = null;
      if (reader.readyState === FileReader.LOADING) reader.abort();
      callback(value);
    };
    const abort = () => finish(reject, new DOMException("Aborted", "AbortError"));
    reader.onload = () => {
      const src = reader.result;
      if (typeof src !== "string" || !src.startsWith(`data:${mediaType};base64,`)) {
        finish(reject, new Error("expression_image_encoding_failed"));
      } else finish(resolve, src);
    };
    reader.onerror = () => finish(reject, new Error("expression_image_encoding_failed"));
    reader.onabort = abort;
    if (signal?.aborted) return abort();
    signal?.addEventListener("abort", abort, { once: true });
    timer = setTimeout(() => finish(reject, new Error("expression_image_encoding_timeout")), EXPRESSION_DECODE_TIMEOUT_MS);
    try { reader.readAsDataURL(new Blob([bytes], { type: mediaType })); }
    catch (error) { finish(reject, error); }
  });
}
async function verifiedExpressionImage(assetPath, sha256, signal) {
  const bytes = await verifiedExpressionBytes(assetPath, sha256, EXPRESSION_IMAGE_MAX_BYTES, signal);
  if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
  const png = bytes[0] === 137 && bytes[1] === 80 && bytes[2] === 78 && bytes[3] === 71;
  const webp = new TextDecoder().decode(bytes.subarray(0, 4)) === "RIFF" && new TextDecoder().decode(bytes.subarray(8, 12)) === "WEBP";
  if (!png && !webp) throw new Error("expression_image_invalid");
  const src = await expressionImageDataUrl(bytes, png ? "image/png" : "image/webp", signal);
  const image = await preloadImage(src, signal);
  return { src, image, dispose: () => image.removeAttribute("src") };
}
function normalizePresentationLayers(presentation, manifestUrl) {
  const canvas = presentation.canvas;
  const validSize = (size) => size && Number.isInteger(size.width) && Number.isInteger(size.height)
    && size.width > 0 && size.height > 0 && size.width <= 4096 && size.height <= 4096;
  if (!validSize(canvas) || !Array.isArray(presentation.layers)
    || presentation.layers.length < 1 || presentation.layers.length > 8) return null;
  let pixels = 0;
  const layers = [];
  for (const layer of presentation.layers) {
    const size = layer?.dimensions;
    const position = layer?.position;
    const assetPath = expressionAssetUrl(layer?.asset_path, manifestUrl);
    const sha256 = expressionHash(layer?.asset_sha256);
    if (!assetPath || !sha256 || !validSize(size) || layer.composite !== "source-over"
      || !position || !Number.isInteger(position.x) || !Number.isInteger(position.y)
      || position.x < 0 || position.y < 0
      || position.x + size.width > canvas.width || position.y + size.height > canvas.height) return null;
    pixels += size.width * size.height;
    if (pixels > canvas.width * canvas.height * 4) return null;
    layers.push({ assetPath, sha256, width: size.width, height: size.height, x: position.x, y: position.y });
  }
  return { canvas: { width: canvas.width, height: canvas.height }, layers };
}
function normalizeExpressionManifest(payload, character, manifestUrl) {
  if (!payload || typeof payload !== "object" || plain(payload.character_id) !== plain(character?.character_id)) throw new Error("expression_manifest_invalid");
  const rawExpressions = payload.expressions && typeof payload.expressions === "object" ? payload.expressions : {};
  const rawPresentations = payload.presentations && typeof payload.presentations === "object" ? payload.presentations : {};
  if (Number(payload.expression_state_count || 0) !== EXPRESSION_STATES.size) throw new Error("expression_manifest_invalid");
  const expressions = {};
  const performances = {};
  const presentations = {};
  const rawLayout = payload.stage_layout && typeof payload.stage_layout === "object"
    ? payload.stage_layout
    : payload.layout && typeof payload.layout === "object"
      ? payload.layout
      : {};
  const normalizeLayout = (value = rawLayout) => {
    const source = value && typeof value === "object" ? value : rawLayout;
    const requestedScale = Number(source.scale ?? source.stage_scale ?? rawLayout.scale ?? rawLayout.stage_scale ?? 1);
    const requestedFocusX = Number(source.focus_x ?? source.horizontal_focus ?? rawLayout.focus_x ?? rawLayout.horizontal_focus ?? 50);
    return {
      scale: Number.isFinite(requestedScale) ? Math.min(1.4, Math.max(.7, requestedScale)) : 1,
      focusX: Number.isFinite(requestedFocusX) ? Math.min(100, Math.max(0, requestedFocusX)) : 50,
    };
  };
  const performanceContract = payload.performance_contract;
  const rawPerformances = performanceContract?.schema_version === "project-snow-character-performance-1"
    && performanceContract.character_scoped === true && performanceContract.base_expression_states_unchanged === true
    && payload.performances && typeof payload.performances === "object" ? payload.performances : {};
  const performanceEntries = Object.entries(rawPerformances);
  const validPerformances = performanceEntries.length <= 6
    && payload.performance_count === performanceEntries.length ? performanceEntries.filter(([cue, item]) =>
      normalizePerformanceId(cue, "in_person") === cue && item?.presentation_id === `performance.${cue}`
      && EXPRESSION_STATES.has(item?.fallback_expression)) : [];
  const rows = [...[...EXPRESSION_STATES].map((key) => [key, rawExpressions[key], false]),
    ...validPerformances.map(([key, item]) => [key, item, true])];
  for (const [expressionState, item, isPerformance] of rows) {
    const legacyStageAssetPath = expressionAssetUrl(item?.stage_asset_path, manifestUrl);
    const faceAssetPath = expressionAssetUrl(item?.face_asset_path, manifestUrl);
    const legacyStageSha256 = expressionHash(item?.stage_asset_sha256);
    if (!legacyStageAssetPath || !faceAssetPath || !legacyStageSha256) throw new Error("expression_manifest_invalid");
    const presentationId = plain(item?.presentation_id).trim() || `legacy.expression.${expressionState}`;
    const declaredPresentation = rawPresentations[presentationId] && typeof rawPresentations[presentationId] === "object"
      ? rawPresentations[presentationId]
      : {};
    const declaredRenderStrategy = plain(declaredPresentation.render_strategy || item?.render_strategy || "single_sprite").trim();
    const nativeLayers = declaredRenderStrategy === "layered_sprite"
      ? normalizePresentationLayers(declaredPresentation, manifestUrl) : null;
    // Incomplete or unsupported presentations use the approved flattened asset.
    const supported = ACTIVE_STAGE_RENDER_STRATEGIES.has(declaredRenderStrategy)
      && (declaredRenderStrategy !== "layered_sprite" || Boolean(nativeLayers));
    const renderStrategy = supported
      ? declaredRenderStrategy
      : "single_sprite";
    const presentationStageAssetPath = expressionAssetUrl(declaredPresentation.stage_asset_path, manifestUrl);
    const stageAssetPath = supported
      ? presentationStageAssetPath || legacyStageAssetPath
      : legacyStageAssetPath;
    const stageAssetSha256 = supported && presentationStageAssetPath
      ? expressionHash(declaredPresentation.stage_asset_sha256) : legacyStageSha256;
    if (!stageAssetSha256) throw new Error("expression_manifest_invalid");
    const presentation = {
      id: presentationId,
      renderStrategy,
      declaredRenderStrategy,
      stageAssetPath,
      stageAssetSha256,
      ...(nativeLayers && supported ? nativeLayers : {}),
      layout: normalizeLayout(declaredPresentation.stage_layout || item?.stage_layout || rawLayout),
      usesLegacyFallback: !supported,
    };
    presentations[presentationId] = presentation;
    const entry = {
      stageAssetPath,
      stageAssetSha256,
      faceAssetPath,
      presentationId,
      renderStrategy,
      presentation,
    };
    if (isPerformance) performances[expressionState] = { ...entry, fallbackExpression: item.fallback_expression };
    else expressions[expressionState] = entry;
  }
  return {
    characterId: plain(character.character_id),
    manifestUrl,
    expressions,
    performances,
    presentations,
    layout: normalizeLayout(rawLayout),
  };
}
async function loadExpressionManifest(character, signal) {
  const releaseCharacter = stageReleaseCharacterForExpressions(character);
  if (releaseCharacter) {
    const expressions = {};
    for (const [key, asset] of Object.entries(releaseCharacter.states)) {
      expressions[key] = { presentation: {
        id: `release.expression.${key}`,
        stageAssetPath: asset.url,
        stageAssetSha256: asset.sha256,
        verifiedAsset: asset,
        renderStrategy: "single_sprite",
        declaredRenderStrategy: "single_sprite",
        layout: { scale: 1, focusX: 50 },
      } };
    }
    return { expressions, performances: {}, fromStageRelease: true };
  }
  const manifestUrl = expressionManifestUrlForCharacter(character);
  try { return await fetchExpressionManifest(character, manifestUrl, signal); }
  catch (error) {
    if (error?.name === "AbortError" || signal?.aborted || character?.character_id !== MIA_CHARACTER_ID
      || manifestUrl === MIA_BUNDLED_EXPRESSION_MANIFEST) throw error;
    const bundled = await fetchExpressionManifest(character, MIA_BUNDLED_EXPRESSION_MANIFEST, signal);
    return { expressions: { neutral: bundled.expressions.neutral }, performances: {} };
  }
}
function stageReleaseCharacterForExpressions(character) {
  // A character-scoped release is authoritative when the server advertises it.
  if (plain(character?.expression_manifest_url || character?.expressionManifestUrl).trim()) return null;
  return state.stageRelease?.characters.find(item => item.character_id === character?.character_id) || null;
}
async function fetchExpressionManifest(character, manifestUrl, signal) {
  if (!manifestUrl) throw new Error("expression_manifest_unavailable");
  const expectedHashes = expressionManifestHashes(character, manifestUrl);
  const cacheKey = `${plain(character.character_id)}:${manifestUrl}:${expectedHashes.join(":")}`;
  const cached = state.expressionManifestCache.get(cacheKey);
  if (cached) return cached;
  const bytes = await verifiedExpressionBytes(manifestUrl, expectedHashes, 2 * 1024 * 1024, signal);
  const manifest = normalizeExpressionManifest(JSON.parse(new TextDecoder().decode(bytes)), character, manifestUrl);
  state.expressionManifestCache.set(cacheKey, manifest);
  return manifest;
}
function preloadImage(src, signal) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    let settled = false;
    let timer = null;
    image.decoding = "async";
    const finish = (callback, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
      image.onload = null;
      image.onerror = null;
      callback(value);
    };
    const abort = () => {
      image.src = "";
      finish(reject, new DOMException("Aborted", "AbortError"));
    };
    const decoded = async () => {
      try {
        if (image.decode) await image.decode();
        finish(resolve, image);
      } catch {
        finish(reject, new Error("image_decode_failed"));
      }
    };
    image.onload = decoded;
    image.onerror = () => finish(reject, new Error("image_load_failed"));
    if (signal?.aborted) return abort();
    signal?.addEventListener("abort", abort, { once: true });
    timer = setTimeout(() => {
      finish(reject, new Error("image_decode_timeout"));
      image.src = "";
    }, EXPRESSION_DECODE_TIMEOUT_MS);
    image.src = src;
    if (image.complete && image.naturalWidth > 0) void decoded();
  });
}
const STAGE_PRESENTATION_RENDERERS = Object.freeze({
  single_sprite: Object.freeze({
    async preload(presentation, signal) {
      const prepared = await verifiedExpressionImage(presentation.stageAssetPath, presentation.stageAssetSha256, signal);
      return { ...prepared, renderStrategy: "single_sprite" };
    },
    commit(node, _presentation, prepared) {
      if (!prepared?.src) throw new Error("expression_surface_unavailable");
      node.src = prepared.src;
    },
  }),
  layered_sprite: Object.freeze({
    async preload(presentation, signal) {
      const layers = [];
      const controller = new AbortController();
      const abort = () => controller.abort();
      if (signal?.aborted) abort();
      signal?.addEventListener("abort", abort, { once: true });
      const loading = presentation.layers.map(async (layer, index) => {
        layers[index] = await verifiedExpressionImage(layer.assetPath, layer.sha256, controller.signal);
      });
      try {
        // Download and decode independent layers together, retaining manifest order for…
        await Promise.all(loading);
        if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
        const canvas = document.createElement("canvas");
        canvas.width = presentation.canvas.width;
        canvas.height = presentation.canvas.height;
        const context = canvas.getContext("2d");
        if (!context) throw new Error("layer_composition_unavailable");
        context.imageSmoothingEnabled = false;
        for (const [index, layer] of presentation.layers.entries()) {
          const image = layers[index].image;
          if (image.naturalWidth !== layer.width || image.naturalHeight !== layer.height) {
            throw new Error("layer_dimensions_mismatch");
          }
          // Native pixels only: no per-layer scaling, warping, or partial DOM commit.
          context.drawImage(image, layer.x, layer.y);
        }
        const src = canvas.toDataURL("image/png");
        const image = await preloadImage(src, signal);
        return { src, image, renderStrategy: "layered_sprite", dispose: () => image.removeAttribute("src") };
      } finally {
        abort();
        await Promise.allSettled(loading);
        signal?.removeEventListener("abort", abort);
        for (const layer of layers) layer?.dispose();
      }
    },
    commit(node, _presentation, prepared) {
      node.src = prepared.src;
    },
  }),
});
function stagePresentationRenderer(presentation) {
  return STAGE_PRESENTATION_RENDERERS[presentation?.renderStrategy]
    || STAGE_PRESENTATION_RENDERERS.single_sprite;
}
async function prepareStagePresentation(presentation, signal) {
  if (!presentation?.stageAssetPath) throw new Error("expression_manifest_invalid");
  const renderer = stagePresentationRenderer(presentation);
  try {
    const prepared = await renderer.preload(presentation, signal);
    return { renderer, prepared };
  } catch (error) {
    if (error?.name === "AbortError" || signal?.aborted || presentation.renderStrategy !== "layered_sprite") throw error;
    const fallback = STAGE_PRESENTATION_RENDERERS.single_sprite;
    const prepared = await fallback.preload(presentation, signal);
    return { renderer: fallback, prepared };
  }
}
function trimStagePresentationCache() {
  const cache = state.stagePresentationCache;
  let bytes = [...cache.values()].reduce((total, entry) => total + (entry.bytes || 0), 0);
  for (const [key, entry] of cache) {
    if (cache.size <= STAGE_PRESENTATION_CACHE_LIMIT && bytes <= EXPRESSION_IMAGE_MAX_BYTES) break;
    if (!entry.value || entry.waiters) continue;
    cache.delete(key);
    bytes -= entry.bytes;
    entry.value.prepared.dispose?.();
  }
}
function clearStagePresentationCache() {
  for (const entry of state.stagePresentationCache.values()) {
    entry.controller.abort();
    entry.value?.prepared.dispose?.();
  }
  state.stagePresentationCache.clear();
}
function preloadStagePresentation(presentation, signal) {
  if (signal?.aborted) return Promise.reject(new DOMException("Aborted", "AbortError"));
  // Include every pixel/composition input, so a changed digest or layer position…
  const key = JSON.stringify([presentation?.renderStrategy, presentation?.stageAssetPath,
    presentation?.stageAssetSha256, presentation?.canvas, presentation?.layers]);
  const cache = state.stagePresentationCache;
  let entry = cache.get(key);
  if (!entry) {
    entry = { controller: new AbortController(), waiters: 0, value: null, bytes: 0, promise: null };
    cache.set(key, entry);
    entry.promise = prepareStagePresentation(presentation, entry.controller.signal).then((value) => {
      if (entry.controller.signal.aborted) {
        value.prepared.dispose?.();
        throw new DOMException("Aborted", "AbortError");
      }
      entry.value = value;
      const { src, image } = value.prepared;
      entry.bytes = src.length * 2 + (image?.naturalWidth || 0) * (image?.naturalHeight || 0) * 4;
      // A transient layered failure must be retried later, not cached forever as a…
      if (value.prepared.renderStrategy !== presentation.renderStrategy) cache.delete(key);
      return value;
    }).catch((error) => {
      if (cache.get(key) === entry) cache.delete(key);
      throw error;
    });
  } else {
    cache.delete(key);
    cache.set(key, entry);
  }
  entry.waiters += 1;
  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (callback, value) => {
      if (settled) return;
      settled = true;
      signal?.removeEventListener("abort", abort);
      entry.waiters -= 1;
      if (!entry.value && !entry.waiters) {
        entry.controller.abort();
        if (cache.get(key) === entry) cache.delete(key);
      }
      callback(value);
      trimStagePresentationCache();
      if (entry.value && !entry.waiters && cache.get(key) !== entry) entry.value.prepared.dispose?.();
    };
    const abort = () => finish(reject, new DOMException("Aborted", "AbortError"));
    signal?.addEventListener("abort", abort, { once: true });
    entry.promise.then((value) => {
      // The cache owns decoded images; disposing one visible consumer must not clear a…
      finish(resolve, { renderer: value.renderer, prepared: { ...value.prepared, dispose: () => {} } });
    }, (error) => finish(reject, error));
  });
}
// P8: first-screen budget.
const firstScreenWaiters = new Set();
let firstScreenSettled = false;
function deferUntilFirstScreenSettled(run, signal) {
  let done = false;
  const go = () => {
    if (done) return;
    done = true;
    firstScreenWaiters.delete(go);
    if (!signal?.aborted) run();
  };
  if (firstScreenSettled) { go(); return go; }
  firstScreenWaiters.add(go);
  signal?.addEventListener("abort", () => { done = true; firstScreenWaiters.delete(go); }, { once: true });
  return go;
}
function settleFirstScreen() {
  const finish = () => {
    if (firstScreenSettled) return;
    firstScreenSettled = true;
    for (const go of [...firstScreenWaiters]) go();
  };
  const idle = () => (typeof window.requestIdleCallback === "function"
    ? window.requestIdleCallback(finish, { timeout: 1500 })
    : window.setTimeout(finish, 300));
  if (document.readyState === "complete") idle();
  else window.addEventListener("load", idle, { once: true });
  window.setTimeout(finish, 6000);
}
async function warmCharacterStage(character, expressionState = "neutral", performanceId = "", signal) {
  if (!character || (!expressionManifestUrlForCharacter(character) && !stageReleaseCharacterForExpressions(character))) return false;
  try {
    const manifest = await loadExpressionManifest(character, signal);
    const cue = manifest.performances[normalizePerformanceId(performanceId, "in_person")];
    const presentation = cue?.presentation
      || manifest.expressions[normalizeExpressionState(expressionState, "in_person")]?.presentation
      || manifest.expressions.neutral?.presentation;
    await preloadStagePresentation(presentation, signal);
    return true;
  } catch { return false; /* Foreground rendering keeps its verified fallback path. */ }
}
function hideStageCharacterArt(node) {
  if (!node) return;
  state.stageEnterAnimation?.cancel();
  cancelStageArtTransition(node);
  node.hidden = true;
  node.removeAttribute("src");
  state.stageArtSurface?.dispose?.();
  state.stageArtSurface = null;
  node.style.removeProperty("--stage-character-scale");
  node.style.removeProperty("--stage-character-focus-x");
  delete node.dataset.stageArtKey;
  delete node.dataset.stageArtFailedKey;
  delete node.dataset.stageArtFailedAt;
  delete node.dataset.expressionState;
  delete node.dataset.expressionCharacterId;
  delete node.dataset.presentationId;
  delete node.dataset.performanceId;
  delete node.dataset.renderStrategy;
  delete node.dataset.declaredRenderStrategy;
}
function cancelStageArtTransition(node = $("stage-character-art")) {
  const transition = state.stageArtTransition;
  state.stageArtTransition = null;
  for (const animation of transition?.animations || []) animation.cancel();
  transition?.outgoing?.remove();
  transition?.dispose?.();
  if (node) {
    node.style.removeProperty("opacity");
    delete node.dataset.stageArtTransition;
  }
}
function crossfadeStageCharacterArt(node, duration = 280) {
  cancelStageArtTransition(node);
  if (
    !node?.parentNode
    || node.hidden
    || !node.getAttribute("src")
    || typeof node.animate !== "function"
    || reducedMotion()
    || document.hidden
  ) return null;
  const outgoing = node.cloneNode(false);
  outgoing.removeAttribute("id");
  outgoing.classList.add("stage-character-art-outgoing");
  outgoing.hidden = false;
  delete outgoing.dataset.stageArtTransition;
  delete outgoing.dataset.stageMotion;
  delete outgoing.dataset.stageMotionKey;
  delete outgoing.dataset.stageMotionPlayCount;
  node.parentNode.insertBefore(outgoing, node);
  node.style.opacity = "1";
  node.dataset.stageArtTransition = "incoming";
  const options = {
    duration,
    easing: "cubic-bezier(0.22, 0.61, 0.36, 1)",
    fill: "both",
  };
  outgoing.style.opacity = "1";
  const transition = {
    outgoing,
    dispose: state.stageArtSurface?.dispose,
    animations: [
      outgoing.animate([{ opacity: 1 }, { opacity: 1 }], options),
      node.animate([{ opacity: 0 }, { opacity: 1 }], options),
    ],
  };
  state.stageArtTransition = transition;
  state.stageArtSurface = null;
  void Promise.allSettled(transition.animations.map((animation) => animation.finished)).then(() => {
    if (state.stageArtTransition !== transition) return;
    state.stageArtTransition = null;
    for (const animation of transition.animations) animation.cancel();
    outgoing.remove();
    transition.dispose?.();
    node.style.removeProperty("opacity");
    delete node.dataset.stageArtTransition;
  });
  return transition;
}
function playStageEnter(node) {
  if (!node || node.hidden || typeof node.animate !== "function") return false;
  const tier = stageMotionTier();
  if (tier === "off" || document.hidden) return false;
  state.stageEnterAnimation?.cancel();
  const frames = tier === "light"
    ? [{ opacity: 0 }, { opacity: 1 }]
    : [{ opacity: 0, transform: "translateY(12px)" }, { opacity: 1, transform: "translateY(0)" }];
  const animation = node.animate(frames, {
    duration: 420, composite: "add",
    easing: "cubic-bezier(0.34, 1.32, 0.5, 1)", // --ease-settle
    fill: "both",
  });
  state.stageEnterAnimation = animation;
  node.dataset.stageEnter = tier;
  animation.finished.catch(() => {}).finally(() => {
    if (state.stageEnterAnimation === animation) {
      state.stageEnterAnimation = null;
      delete node.dataset.stageEnter;
    }
    // fill:both leaves the final frame latched; clear it so breathing/motion own…
    try { animation.cancel(); } catch {}
  });
  return true;
}
function cancelStageArt({ hide = false } = {}) {  state.stageArtRequestSequence += 1;
  state.stageArtController?.abort();
  state.stageArtController = null;
  state.stageArtPending = null;
  cancelStageArtTransition();
  if (hide) hideStageCharacterArt($("stage-character-art"));
}
async function updateStageCharacterArt(node, character, expressionState, performanceId = "") {
  if (!node) return false;
  const characterId = plain(character?.character_id);
  const manifestUrl = expressionManifestUrlForCharacter(character);
  const releaseCharacter = stageReleaseCharacterForExpressions(character);
  const requestedState = normalizeExpressionState(expressionState, "in_person");
  const requestedPerformance = normalizePerformanceId(performanceId, "in_person");
  const look = wardrobe?.current(characterId);
  const sourceKey = look ? look.still.sha256 : releaseCharacter ? `stage-release:${state.stageRelease.version}`
    : manifestUrl ? `${manifestUrl}:${expressionManifestHashes(character, manifestUrl).join(":")}` : "";
  const stageArtKey = look ? `${characterId}:${sourceKey}` : `${characterId}:${requestedState}:${requestedPerformance}:${sourceKey}`;
  // Returning to the already displayed surface still supersedes an in-flight decode.
  if (state.stageArtPending && state.stageArtPending.key !== stageArtKey) cancelStageArt();
  if (node.dataset.stageArtKey === stageArtKey && node.getAttribute("src") && !node.hidden) return true;
  if (!characterId || !sourceKey) {
    cancelStageArt({ hide: true });
    return false;
  }
  const failedAt = Number(node.dataset.stageArtFailedAt || 0);
  if (node.dataset.stageArtFailedKey === stageArtKey && Date.now() - failedAt < 5000) return false;
  if (state.stageArtPending?.key === stageArtKey) return state.stageArtPending.promise;
  const requestSequence = ++state.stageArtRequestSequence;
  state.stageArtController?.abort();
  const controller = new AbortController();
  state.stageArtController = controller;
  let timedOut = false;
  const deadline = setTimeout(() => { timedOut = true; controller.abort(); }, EXPRESSION_UPDATE_TIMEOUT_MS);
  const pending = { key: stageArtKey, controller, promise: null };
  const operation = (async () => {
    if (look) {
      try {
        const still = await verifiedExpressionImage(wardrobe.image(look), look.still.sha256, controller.signal);
        if (requestSequence !== state.stageArtRequestSequence || currentCharacter()?.character_id !== characterId) {
          still.dispose();
          return false;
        }
        cancelStageArtTransition(node);
        const previous = state.stageArtSurface;
        state.stageArtSurface = still;
        node.src = still.src;
        previous?.dispose?.();
        Object.assign(node.dataset, { stageArtKey, expressionState: "neutral", expressionCharacterId: characterId,
          presentationId: look.id, performanceId: "", renderStrategy: "single_sprite", declaredRenderStrategy: "single_sprite" });
        node.style.removeProperty("--stage-character-scale");
        node.style.removeProperty("--stage-character-focus-x");
        node.hidden = false;
        return true;
      } catch (error) {
        if (controller.signal.aborted || requestSequence !== state.stageArtRequestSequence) return false;
        // A missing local derivative must not take the original portrait down with it.
      }
    }
    let manifest;
    try {
      manifest = await loadExpressionManifest(character, controller.signal);
    } catch (error) {
      if (error?.name === "AbortError" || requestSequence !== state.stageArtRequestSequence) return false;
      if (currentCharacter()?.character_id === characterId) {
        hideStageCharacterArt(node);
        node.dataset.stageArtFailedKey = stageArtKey;
        node.dataset.stageArtFailedAt = String(Date.now());
      }
      return false;
    }
    const performance = manifest.performances[requestedPerformance];
    const baseStates = [...new Set([...(performance ? [performance.fallbackExpression] : []), requestedState, "neutral"])];
    const candidates = [
      ...(performance ? [{ state: requestedState, presentation: performance.presentation, performanceId: requestedPerformance }] : []),
      ...baseStates.map((candidate) => ({ state: candidate, presentation: manifest.expressions[candidate]?.presentation, performanceId: "" })),
    ];
    let loadedState = "";
    let loadedPresentation = null;
    let loadedRenderer = null;
    let loadedSurface = null;
    let loadedPerformance = "";
    for (const candidate of candidates) {
      try {
        const presentation = candidate.presentation;
        if (!presentation) continue;
        const { renderer, prepared } = await preloadStagePresentation(presentation, controller.signal);
        loadedState = candidate.state;
        loadedPerformance = candidate.performanceId;
        loadedPresentation = presentation;
        loadedRenderer = renderer;
        loadedSurface = prepared;
        break;
      } catch (error) {
        if (error?.name === "AbortError") return false;
        // The neutral derivative is the final fallback below.
      }
    }
    if (!loadedState && manifest.fromStageRelease && characterId === MIA_CHARACTER_ID && !controller.signal.aborted) {
      // The bundled approved neutral remains available if the optional release fails…
      try {
        const bundled = await fetchExpressionManifest(character, MIA_BUNDLED_EXPRESSION_MANIFEST, controller.signal);
        const presentation = bundled.expressions.neutral.presentation;
        const { renderer, prepared } = await preloadStagePresentation(presentation, controller.signal);
        loadedState = "neutral";
        loadedPresentation = presentation;
        loadedRenderer = renderer;
        loadedSurface = prepared;
      } catch (error) {
        if (error?.name === "AbortError") return false;
      }
    }
    if (requestSequence !== state.stageArtRequestSequence || currentCharacter()?.character_id !== characterId) {
      loadedSurface?.dispose?.();
      return false;
    }
    if (!loadedState || !loadedPresentation || !loadedRenderer) {
      hideStageCharacterArt(node);
      node.dataset.stageArtFailedKey = stageArtKey;
      node.dataset.stageArtFailedAt = String(Date.now());
      return false;
    }
    const previousCharacterId = plain(node.dataset.expressionCharacterId);
    // Late stills remain decoded for a context loss, without replaying their entrance.
    const dynamic = $("scene-stage").dataset.spineReady === "true";
    const shouldCrossfade = !dynamic && previousCharacterId === characterId
      && node.getAttribute("src") !== loadedSurface.src
      && !node.hidden
      && Boolean(node.getAttribute("src"));
    const outgoingTransition = shouldCrossfade
      ? crossfadeStageCharacterArt(node, 160) : null;
    const firstAppearance = !outgoingTransition && (node.hidden || !node.getAttribute("src"));
    const previousSurface = state.stageArtSurface;
    loadedRenderer.commit(node, loadedPresentation, loadedSurface);
    state.stageArtSurface = loadedSurface;
    previousSurface?.dispose?.();
    node.dataset.stageArtKey = stageArtKey;
    node.dataset.expressionState = loadedState;
    node.dataset.expressionCharacterId = characterId;
    node.dataset.presentationId = loadedPresentation.id;
    node.dataset.performanceId = loadedPerformance;
    node.dataset.renderStrategy = loadedSurface.renderStrategy;
    node.dataset.declaredRenderStrategy = loadedPresentation.declaredRenderStrategy;
    node.style.setProperty("--stage-character-scale", String(loadedPresentation.layout.scale));
    node.style.setProperty("--stage-character-focus-x", `${loadedPresentation.layout.focusX}%`);
    delete node.dataset.stageArtFailedKey;
    delete node.dataset.stageArtFailedAt;
    node.hidden = false;
    if (!outgoingTransition) cancelStageArtTransition(node);
    if (firstAppearance && !dynamic) playStageEnter(node);
    return true;
  })();
  pending.promise = operation;
  state.stageArtPending = pending;
  try {
    return await operation;
  } finally {
    clearTimeout(deadline);
    if (timedOut && requestSequence === state.stageArtRequestSequence) {
      hideStageCharacterArt(node);
      node.dataset.stageArtFailedKey = stageArtKey;
      node.dataset.stageArtFailedAt = String(Date.now());
    }
    if (state.stageArtPending === pending) state.stageArtPending = null;
    if (state.stageArtController === controller) state.stageArtController = null;
  }
}

function cancelStageMotion(characterId = "") {
  if (characterId && state.stageMotionCharacterId && state.stageMotionCharacterId !== characterId) return false;
  state.stageMotionRequestSequence += 1;
  const animation = state.stageMotionAnimation;
  state.stageMotionAnimation = null;
  state.stageMotionCharacterId = "";
  animation?.cancel();
  const node = $("stage-character-art");
  if (node) delete node.dataset.stageMotion;
  return Boolean(animation);
}
function stageMotionFrames(stageMotion) {
  if (stageMotion === "lean_in") return {
    duration: 1700, easing: "cubic-bezier(0.22, 0.61, 0.36, 1)",
    frames: [
      { transform: "translateY(0) scale(1)", offset: 0 },
      { transform: "translateY(-1.1%) scale(1.035)", offset: 0.32 },
      { transform: "translateY(-1.1%) scale(1.035)", offset: 0.68 },
      { transform: "translateY(0) scale(1)", offset: 1 },
    ],
  };
  if (stageMotion === "tremble") return {
    duration: 760, easing: "cubic-bezier(0.22, 0.61, 0.36, 1)",
    frames: [
      { transform: "translateX(0)", offset: 0 },
      { transform: "translateX(-5px)", offset: 0.1 },
      { transform: "translateX(4.4px)", offset: 0.22 },
      { transform: "translateX(-3.4px)", offset: 0.34 },
      { transform: "translateX(2.5px)", offset: 0.46 },
      { transform: "translateX(-1.6px)", offset: 0.58 },
      { transform: "translateX(0.9px)", offset: 0.72 },
      { transform: "translateX(-0.4px)", offset: 0.86 },
      { transform: "translateX(0)", offset: 1 },
    ],
  };
  if (stageMotion === "recoil") return {
    duration: 1000, easing: "cubic-bezier(0.34, 1.32, 0.5, 1)",
    frames: [
      { transform: "translate(0, 0) scale(1)", offset: 0 },
      { transform: "translate(-0.8%, 1.2%) scale(0.982)", offset: 0.26 },
      { transform: "translate(0, 0) scale(1)", offset: 1 },
    ],
  };
  if (stageMotion === "startle") return {
    duration: 760, easing: "cubic-bezier(0.34, 1.32, 0.5, 1)",
    frames: [
      { transform: "translateY(0)", offset: 0 },
      { transform: "translateY(-2.2%)", offset: 0.16 },
      { transform: "translateY(0.35%)", offset: 0.38 },
      { transform: "translateY(-0.5%)", offset: 0.6 },
      { transform: "translateY(0)", offset: 1 },
    ],
  };
  return null;
}
function playStageMotion(node, message, presentation, requestSequence = state.stageMotionRequestSequence) {
  const stageMotion = normalizeStageMotion(message?.stageMotion, message?.communicationChannel);
  if (!node || !presentation || presentation.cancelled || stageMotion === "none") return false;
  if (requestSequence !== state.stageMotionRequestSequence) return false;
  if (message?.id !== presentation.messageId) return false;
  if (presentation.activity ? activeGameLine !== message || state.playingActivity !== presentation.activity :
      message?.id !== latestInPersonMessage("assistant")?.id) return false;
  if (message?.characterId !== state.selected || node.hidden || !node.getAttribute("src")) return false;
  const releaseCharacter = stageReleaseCharacterForExpressions(currentCharacter());
  if (releaseCharacter && !releaseCharacter.motions.includes(stageMotion)) return false;
  const playKey = `${plain(message.id)}:${stageMotion}`;
  if (state.playedStageMotionKeys.has(playKey)) return false;
  state.playedStageMotionKeys.add(playKey);
  while (state.playedStageMotionKeys.size > 500) {
    state.playedStageMotionKeys.delete(state.playedStageMotionKeys.values().next().value);
  }
  node.dataset.stageMotionKey = playKey;
  node.dataset.stageMotion = reducedMotion() ? "suppressed" : stageMotion;
  if (document.hidden || reducedMotion() || typeof node.animate !== "function") return false;
  if (stageMotionTier() === "light") { node.dataset.stageMotion = "suppressed"; return false; }
  const definition = stageMotionFrames(stageMotion);
  if (!definition) return false;
  state.stageMotionAnimation?.cancel();
  const animation = node.animate(definition.frames, {
    duration: definition.duration,
    easing: definition.easing, composite: "add",
    iterations: 1,
  });
  state.stageMotionAnimation = animation;
  state.stageMotionCharacterId = message.characterId;
  node.dataset.stageMotionPlayCount = String(Number(node.dataset.stageMotionPlayCount || 0) + 1);
  animation.finished.catch(() => {}).finally(() => {
    if (state.stageMotionAnimation !== animation) return;
    state.stageMotionAnimation = null;
    state.stageMotionCharacterId = "";
    delete node.dataset.stageMotion;
  });
  return true;
}
async function resolvePresenceAttempt(characterId, signal, stateRecoveryAttempt = 0) {
  if (dialogueV2Enabled()) {
    const thread = await dbGetThread(characterId);
    await ensureContinuityDecision(thread);
    const result = await performSceneAction("resolve", characterId, signal);
    if (characterId === state.selected && state.writerOwned) await setChannel(thread.channel, false, thread);
    return result;
  }
  try {
    const result = await api("/presence/resolve", { method: "POST", signal, body: JSON.stringify({ request_id: id(), character_id: characterId, state_package: state.worldPackage || "" }) });
    await saveWorldPackage(result.state_package);
    state.sceneByCharacter.set(characterId, result.scene_state || {});
    if (characterId === state.selected) {
      state.scene = result.scene_state;
      renderScene();
    }
    return result;
  } catch (error) {
    if (stateRecoveryAttempt < 1 && statePackageRecoveryError(error) && !signal?.aborted) {
      await clearPersistedWorldPackage();
      return resolvePresenceAttempt(characterId, signal, stateRecoveryAttempt + 1);
    }
    throw error;
  }
}

const interruptedRequests = [];
async function restoreInterruptedChatRequests() {
  for (const thread of state.threads.values()) {
    let changed = false;
    for (const message of thread.messages || []) {
      if (message.role !== "user") continue;
      if (message.requestId && message.requestSnapshot && typeof message.requestSnapshot === "object") {
        state.retrySnapshots.set(message.id, {
          requestId: message.requestId,
          payload: structuredClone(message.requestSnapshot),
        });
      }
      if (message.status === "pending") {
        message.status = "failed";
        message.errorCode = "stream_disconnected";
        interruptedRequests.push(message);
        changed = true;
      }
    }
    if (changed) await dbPutThread(thread);
  }
}
async function resolvePresence(characterId = state.selected, signal = undefined) {
  if (!characterId) return null;
  state.presenceResolvePending += 1;
  updateComposerAvailability();
  try {
    return await resolvePresenceAttempt(characterId, signal);
  } finally {
    state.presenceResolvePending = Math.max(0, state.presenceResolvePending - 1);
    updateComposerAvailability();
    void flushDeferredPresenceRefresh();
  }
}
async function flushDeferredPresenceRefresh() {
  const characterId = state.deferredPresenceCharacter;
  if (
    !characterId
    || characterId !== state.selected
    || state.deferredPresenceRunning
    || globalRequestBusy()
  ) return;
  state.deferredPresenceCharacter = "";
  state.deferredPresenceRunning = true;
  setRequestStatus(characterId, "正在看她在哪里……");
  try {
    await resolvePresence(characterId, state.selectionController?.signal);
    if (characterId === state.selected) setRequestStatus(characterId, "");
  } catch (error) {
    if (error?.name !== "AbortError" && characterId === state.selected) {
      setRequestStatus(characterId, `没有读到：${displayError(error)}`, "", "refresh_scene");
    }
  } finally {
    state.deferredPresenceRunning = false;
    updateComposerAvailability();
    if (state.deferredPresenceCharacter && state.deferredPresenceCharacter !== characterId) {
      void flushDeferredPresenceRefresh();
    }
  }
}
async function runModeTransition(operation, title = "正在打开通讯器") {
  if (globalRequestBusy()) return null;
  state.modeTransitionPending = true;
  updateComposerAvailability();
  const owner = ++state.modeTransitionSequence, controller = new AbortController(), characterId = state.selected;
  state.modeTransitionController = controller;
  setRequestStatus(characterId, title);
  try {
    // Begin network work on the click, independently of the visual transition.
    return await operation(controller.signal);
  } finally {
    if (state.modeTransitionSequence === owner) {
      state.modeTransitionPending = false;
      state.modeTransitionController = null;
      setRequestStatus(characterId, "");
      updateComposerAvailability();
    }
  }
}
function cancelModeTransition() {
  surfaceMotion.cancel();
  state.modeTransitionController?.abort();
  state.modeTransitionController = null;
  state.modeTransitionSequence += 1;
  state.modeTransitionPending = false;
  updateComposerAvailability();
}
let pendingSelectionRead = null;
/** Load somebody's conversation. Going there is openCharacter; a reload behind an open group must not leave the group. */
async function selectCharacter(characterId, { fromCloud = false } = {}) {
  if (!characterId || characterId === state.selected && !state.selectionController) return;
  // Another person's chat slides in, instead of the words changing under the reader.
  const swap = $("text-surface");
  swap.classList.remove("swapping");
  void swap.offsetWidth;
  swap.classList.add("swapping");
  if (!groupsRuntime?.visible && characterId !== state.selected) leaveChatVoice();
  flushCommunicatorPresentation(state.selected, { render: false });
  closeImmersivePopovers({ restoreFocus: false });
  cancelSnowScenePresentation();
  cancelBackgroundSummaries();
  // Capture the old draft now. Persist it while showing the next chat.
  const draftWrite = state.selected && saveDraftNow();
  const sequence = ++state.selectionSequence;
  state.selectingLocal = sequence;
  // Abort leaves the server reservation active. Allow a brief grace period. Latest selection wins.
  const previousRead = pendingSelectionRead;
  state.selectionController?.abort();
  cancelModeTransition();
  state.selectionController = new AbortController();
  const controller = state.selectionController;
  state.stageWarmController?.abort();
  state.stageWarmController = controller;
  // Boot restores a hidden thread. Preload only the visible costume.
  const visibleStage = () => chatVisible() && route().view === "chat" && !groupsRuntime?.visible && !wardrobe?.current(characterId);
  const warmNeutral = () => {
    if (visibleStage()) void warmCharacterStage(characterById(characterId), "neutral", "", controller.signal);
  };
  const connection = navigator.connection;
  const constrainedNetwork = Boolean(connection?.saveData || /(^|-)(2g|3g)$/.test(connection?.effectiveType || ""));
  const flushNeutralWarm = deferUntilFirstScreenSettled(() => { if (!constrainedNetwork) warmNeutral(); }, controller.signal);
  const previousId = state.selected;
  cancelPresentationQueue(previousId);
  if (previousId && previousId !== characterId) cancelStageArt({hide:true});
  const active = () => sequence === state.selectionSequence && !controller.signal.aborted;
  const showLocal = () => {
    state.selected = characterId;
    featureEmit("selected-changed", { selected: characterId });
    if (state.featurePreferences?.lastCharacterId !== characterId) void saveUiPreferences({ lastCharacterId: characterId }).catch(() => {});
    state.timelineVisibleLimit = 60;
    state.timelineEndId = "";
    state.transcriptEndId = "";
    state.selectedSticker = null;
    state.actionComposerOpen = false;
    if (state.stickerSection === "character") {
      state.stickers = [];
      state.stickerCursor = null;
      state.stickerHasMore = true;
    }
    window.clearTimeout(state.typewriter.timer);
    state.typewriter = { key: "", timer: 0, fullText: "", displayedText: "" };
    state.scene = state.sceneByCharacter.get(characterId) || cachedSceneForCharacter(characterId) || null;
    $("chat-app").dataset.snowCharacter = characterId;
    restoreDraft();
    syncSurface();
    renderScene();
    renderTimeline();
    renderTranscript();
    renderRequestStatus();
    updateComposerAvailability();
  };
  try {
    const cached = state.threads.get(characterId);
    if (cached) showLocal();
    const [thread] = await Promise.all([dbGetThread(characterId), draftWrite]);
    if (!active()) return;
    if (!cached) showLocal();
    else if (thread.messages.length > 1) renderTimeline();
    if (thread.channel === "in_person") { flushNeutralWarm(); if (constrainedNetwork) warmNeutral(); }
    if (dialogueV2Enabled()) await loadDialogueRecord(characterId);
    if (sequence !== state.selectionSequence) return;
    const previousReply = [...thread.messages].reverse().find(message => message.role === "assistant" && message.communicationChannel === "in_person");
    if (visibleStage() && previousReply && (expressionStateForMessage(previousReply) !== "neutral" || previousReply.performanceId)) {
      void warmCharacterStage(characterById(characterId), expressionStateForMessage(previousReply), previousReply.performanceId, controller.signal);
    }
    // Cloud restore must stay read-only to avoid cross-device revision echoes.
    if (!fromCloud) {
      if (!(await ensureContinuityDecision(thread)) || !active()) return;
      if (previousRead) await Promise.race([previousRead.catch(() => {}), delay(300)]);
    }
    if (!active()) return;
    state.selectingLocal = 0;

    let preparedScene = state.sceneByCharacter.get(characterId) || cachedSceneForCharacter(characterId) || null;
    let preparedPackage = "";
    let recoveredState = false, readDeclined = false, needsLine = false;
    if (fromCloud || !state.writerOwned) {
      preparedScene = cachedSceneForCharacter(characterId);
    } else if (globalRequestBusy()) {
      state.deferredPresenceCharacter = characterId;
    } else {
      state.presenceResolvePending += 1;
      updateComposerAvailability();
      const lookup = pendingSelectionRead = preparePresenceCandidate(characterId, controller.signal);
      try {
        const candidate = await lookup;
        if (sequence !== state.selectionSequence || controller.signal.aborted) return;
        preparedScene = candidate.result.scene_state || preparedScene;
        preparedPackage = plain(candidate.result.state_package);
        recoveredState = candidate.recoveredState;
      } catch (error) {
        needsLine = !configured() && ["session_context_conflict", "session_context_subject_mismatch", "session_context_invalid", "state_subject_mismatch", "state_invalid", "credential_invalid"].includes(error?.message);
        if (!needsLine && !error?.sceneReadDeclined) throw error;
        // Keep local history usable. Missing presence cannot trigger an arrival.
        readDeclined = true;
      } finally {
        if (pendingSelectionRead === lookup) pendingSelectionRead = null;
        state.presenceResolvePending = Math.max(0, state.presenceResolvePending - 1);
        updateComposerAvailability();
      }
    }

    if (sequence !== state.selectionSequence || controller.signal.aborted) return;
    if (recoveredState) await clearPersistedWorldPackage();
    if (preparedPackage && !(await saveWorldPackage(preparedPackage))) {
      preparedScene = cachedSceneForCharacter(characterId);
    }
    if (sequence !== state.selectionSequence || controller.signal.aborted) return;

    if (preparedScene) state.sceneByCharacter.set(characterId, preparedScene);
    state.scene = preparedScene;
    renderScene();
    if (globalRequestBusy() && !preparedPackage) {
      await setChannel("text", false, thread);
    } else if (dialogueV2Enabled()) {
      // Opening somebody's messages never walks over to her; that is what 去见她 is for.
      await setChannel(thread.channel === "in_person" && preparedScene?.co_located ? "in_person" : "text", false, thread);
    } else {
      await setChannel(thread.channel || "text", false, thread);
    }
    renderAll();
    updateComposerAvailability();
    if (readDeclined && state.selected === characterId) {
      if (needsLine) setRequestStatus(characterId, missingLine(), "", "configure_line");
      else setRequestStatus(characterId, "已打开聊天记录，暂时没有更新她的位置。", "", "refresh_scene");
    } else if (!fromCloud && sceneActionsV2Enabled() && state.selected === characterId) {
      await recoverPresenceArrival(characterId);
    }
  } catch (error) {
    if (error?.name === "AbortError" || sequence !== state.selectionSequence) return;
    showBanner(displayError(error));
  } finally {
    if (state.selectionSequence === sequence && state.selectionController === controller) {
      state.selectingLocal = 0;
      state.selectionController = null;
      updateComposerAvailability();
    }
  }
}

function blockHtml(block) {
  if (block.type === "sticker") {
    const fullSrc = block.src || block.thumbnailSrc || block.thumbnail_src || "";
    const staticSrc = block.thumbnailSrc || block.thumbnail_src || fullSrc;
    const displaySrc = block.displaySrc || block.display_src || "";
    const animatedSrc = displaySrc || fullSrc;
    const displayAnimated = Boolean(block.displayAnimated ?? block.display_animated ?? block.animated);
    const animateOnScreen = Boolean(displayAnimated && animatedSrc && animatedSrc !== staticSrc);
    const initialSrc = animateOnScreen ? staticSrc : (displaySrc || fullSrc || staticSrc);
    const media = initialSrc
      ? `<img ${imageAttr}="${escapeHtml(initialSrc)}" alt="${escapeHtml(block.caption || "表情")}" loading="lazy" decoding="async"${animateOnScreen ? ` data-animated="true" data-animated-src="${escapeHtml(animatedSrc)}" data-static-src="${escapeHtml(staticSrc)}"` : ""} />`
      : "";
    return `<div class="content-sticker"><span>${media}</span><small>${escapeHtml(block.caption || "表情")}</small></div>`;
  }
  const className = block.type === "action" ? "content-action" : block.type === "speech" ? "content-speech" : "content-message";
  return `<div class="${className}">${escapeHtml(block.text)}</div>`;
}
function timelineNearBottom() {
  const timeline = $("timeline");
  return !timeline || timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 72;
}
let timelineScrollSnapshot = null;
function rememberTimelineViewport() {
  const timeline = $("timeline");
  if (!timeline || $("text-surface").hidden) return;
  const top = timeline.getBoundingClientRect().top;
  const anchor = [...timeline.querySelectorAll("[data-message-id]")].find(node => node.getBoundingClientRect().bottom > top);
  timelineScrollSnapshot = { characterId: state.selected, top: timeline.scrollTop, nearBottom: timelineNearBottom(), width: timeline.clientWidth, height: timeline.clientHeight,
    anchorId: anchor?.dataset.messageId || "", anchorOffset: anchor ? anchor.getBoundingClientRect().top - top : null };
}
const timelineResizeObserver = new ResizeObserver(() => {
  const timeline = $("timeline");
  const snapshot = timelineScrollSnapshot;
  if (!snapshot || snapshot.characterId !== state.selected || $("text-surface").hidden) return;
  if (snapshot.nearBottom && !state.timelineEndId) timeline.scrollTop = timeline.scrollHeight;
  else {
    const anchor = [...timeline.querySelectorAll("[data-message-id]")].find(node => node.dataset.messageId === snapshot.anchorId);
    timeline.scrollTop = snapshot.top;
    if (anchor && snapshot.anchorOffset !== null) timeline.scrollTop += anchor.getBoundingClientRect().top - timeline.getBoundingClientRect().top - snapshot.anchorOffset;
  }
  rememberTimelineViewport();
});
function observeTimelineViewport() {
  timelineResizeObserver.disconnect();
  timelineResizeObserver.observe($("timeline"));
  $("timeline").querySelectorAll(".message-body").forEach(node => timelineResizeObserver.observe(node));
  rememberTimelineViewport();
}

async function preparePresenceCandidate(characterId, signal, stateRecoveryAttempt = 0, statePackage = state.worldPackage || "") {
  if (dialogueV2Enabled()) return { result: await performSceneAction("resolve", characterId, signal), recoveredState: false };
  try {
    const result = await api("/presence/resolve", { method: "POST", signal, body: JSON.stringify({ request_id: id(), character_id: characterId, state_package: statePackage }) });
    return { result, recoveredState: stateRecoveryAttempt > 0 };
  } catch (error) {
    if (stateRecoveryAttempt < 1 && statePackageRecoveryError(error) && !signal?.aborted) {
      return preparePresenceCandidate(characterId, signal, stateRecoveryAttempt + 1, "");
    }
    throw error;
  }
}
function signedPendingRendezvous(characterId = state.selected) {
  const decoded = decodeStatePackage(state.worldPackage || "");
  const container = decoded.pending_rendezvous ?? decoded.world?.pending_rendezvous;
  const authoritative = Object.hasOwn(decoded, "pending_rendezvous")
    || Object.hasOwn(decoded.world || {}, "pending_rendezvous");
  if (!container || typeof container !== "object" || Array.isArray(container)) return { authoritative, value: null };
  const value = container[characterId];
  return { authoritative: true, value: value && typeof value === "object" ? value : null };
}
function renderCurrentRendezvous() {
  const root = $("current-rendezvous"), thread = currentThread(), inPerson = thread?.channel === "in_person", notice = $("joint-movement-notice");
  if (!inPerson || notice.dataset.characterId !== state.selected) {
    notice.hidden = true;
    window.clearTimeout(state.jointMovementNoticeTimer);
  }
  const parent = inPerson ? $("scene-invitation-anchor") : $("text-surface");
  if (root.parentElement !== parent) {
    if (inPerson) parent.prepend(root); else parent.insertBefore(root, $("timeline"));
  }
  const pending = sceneActionsV2Enabled() ? signedPendingRendezvous().value : null;
  const context = sceneActionsV2Enabled() && thread ? decodeSidecar(dialoguePackage(thread)) : {}, active = context.active_invitation;
  const invitation = active && ["accepted", "deferred", "proposed", "clarify"].includes(active.status) && !alreadyCompletedJointInvitation(active, context) ? active : null;
  const key = plain(pending?.rendezvous_id || invitation?.invitation_id);
  root.hidden = !key || (!inPerson && state.rendezvousDismissals.has(key) && !pending);
  if (root.hidden) { state.invitationPopoverKey = ""; root.replaceChildren(); return; }
  const location = pending?.location_name || (state.config?.movement_catalog || []).find(item => item.location_id === invitation?.location_id)?.display_name || "地点还没定";
  const reminder = snowFeatureLogic?.reminders.active().find(item => item.characterId === state.selected && item.rendezvousId === pending?.rendezvous_id);
  const title = pending ? `约定 · ${location}` : `${({ accepted: "约好了", deferred: "改天再说", proposed: "等她答应", clarify: "还没说定" })[invitation.status]} · ${location}`;
  const detail = pending ? reminder ? `${clock(reminder.remindAt)} 提醒你` : "她在那儿等你" : invitation.time_scope === "future" ? "时间还没定" : "";
  const busy = globalRequestBusy() || !state.writerOwned;
  const act = (label, kind, run, style = "btn sm") => h(`button.${style.replaceAll(" ", ".")}`, { disabled: busy && kind !== "hide", dataset: { currentRendezvous: kind }, onclick: run }, label);
  const actions = h("div.rendezvous-actions", {},
    pending && act("赴约", "go", () => void arriveInPerson(), "btn sm primary"),
    pending && act(reminder ? "改时间" : "提醒我", "remind", () => void openLazily("/ui/together.js", module => module.openReminder(host, { ...pending, location_name: location }, reminder))),
    act("取消", "cancel", async () => {
      if (globalRequestBusy() || !state.writerOwned || !await ask({ title: "取消这个约定？", note: `${location}那边不用去了。`, action: "取消约定", danger: true, cancel: "再想想" })) return;
      const characterId = state.selected;
      try {
        await runModeTransition(signal => performSceneAction("cancel_rendezvous", characterId, signal, { rendezvousId: key }), "正在取消……");
        renderCurrentRendezvous();
      } catch (error) { showBanner(displayError(error)); }
    }),
    !pending && act("收起", "hide", async () => { state.rendezvousDismissals.add(key); renderCurrentRendezvous(); await saveUiPreferences(); }));
  root.replaceChildren(icon("clock"), h("div", {}, h("b", {}, title), detail && h("small", {}, detail)), actions);
}
function alreadyCompletedJointInvitation(invitation, context) {
  // Older signed contexts kept an accepted-now invitation after applying its…
  const overlay = context?.scene_overlay;
  const decoded = decodeSidecar(state.worldPackage || "");
  const world = decoded.world || decoded;
  const location = plain(overlay?.character_location);
  return Boolean(invitation?.status === "accepted" && invitation.time_scope === "now"
    && overlay?.source_event_id && invitation.invitation_id === `invite:${overlay.source_event_id}`
    && invitation.location_id && invitation.location_id === overlay.location_id
    && overlay.communication_channel === "in_person" && !overlay.pending_rendezvous
    && location && overlay.analyst_location === location
    && world.analyst_location === location && world.presence?.[context.character_id]?.location === location);
}
function showJointMovementNotice({ characterId, requestId, locationName }) {
  const root = $("joint-movement-notice");
  if (!root || !requestId || characterId !== state.selected || currentThread()?.channel !== "in_person"
    || state.jointMovementNoticeIds.has(requestId)) return;
  state.jointMovementNoticeIds.add(requestId);
  if (state.jointMovementNoticeIds.size > 80) state.jointMovementNoticeIds.delete(state.jointMovementNoticeIds.values().next().value);
  window.clearTimeout(state.jointMovementNoticeTimer);
  root.dataset.characterId = characterId;
  root.textContent = `已一起到达${plain(locationName || "约定地点")}`;
  root.hidden = false;
  state.jointMovementNoticeTimer = window.setTimeout(() => { root.hidden = true; }, 4000);
}
function closeActionPopover({ restoreFocus = false } = {}) {
  const wasOpen = state.actionComposerOpen;
  state.actionComposerOpen = false;
  $("analyst-action-field").hidden = true;
  $("toggle-action").setAttribute("aria-expanded", "false");
  if (wasOpen && restoreFocus) $("toggle-action").focus({ preventScroll: true });
}
function closeImmersivePopovers({ restoreFocus = false } = {}) {
  const actionOpen = state.actionComposerOpen;
  const invitationOpen = Boolean(state.invitationPopoverKey);
  closeActionPopover({ restoreFocus });
  state.invitationPopoverKey = "";
  if (invitationOpen) {
    renderCurrentRendezvous();
    if (restoreFocus && !actionOpen) $("current-rendezvous").querySelector('[data-current-rendezvous="open"]')?.focus({ preventScroll: true });
  }
}
function dayCardMarkup(thread) {
  const character = characterById(thread.characterId), today = localDayKey(), choice = thread.dayChoice || state.dayContinuityPreference;
  const before = [...thread.messages].reverse().find(message => message.communicationChannel === "text" && message.content && localDayKey(message.createdAt) < today);
  const ago = before ? daysBetween(localDayKey(before.createdAt), today) : 0;
  const where = presenceText(thread.characterId);
  const options = [["start_today", "从今天开始"], ["continue_previous", ago > 1 ? "接着上次聊" : "接着昨天聊"]];
  const pick = talkedToday(thread) ? "" : `<div class="day-choice"><span class="seg" role="radiogroup" aria-label="新的一天怎么聊">${options.map(([key, label]) =>
    `<button type="button" role="radio" data-day="${key}" aria-checked="${key === choice}">${label}</button>`).join("")}</span>${choice === state.dayContinuityPreference ? "" : '<button type="button" class="link" data-day-default>以后都这样</button>'}</div>`;
  return `<section class="day-card" data-ui-key="day-card" aria-label="新的一天">${polaroidMarkup(character)}<div><h3>新的一天 · ${escapeHtml(dateLabel(today, { weekday: true }))}</h3>${where ? `<p>她今天${escapeHtml(where)}。</p>` : ""}${before ? `<p>${ago > 1 ? "上次" : "昨天"}聊到：${escapeHtml(lastLine(before).replace(/^我：/, "").slice(0, 34))}${before.content.length > 34 ? "……" : ""}</p>` : ""}${pick}</div></section>`;
}
function polaroidMarkup(character, caption = "") {
  const picture = characterAvatar(character);
  const preview = wardrobe?.neutralImage(character?.character_id, "face");
  return `<span class="pola" data-snow-character="${escapeHtml(character?.character_id || "")}" aria-hidden="true"><span class="pic"${portraitStyle(picture)}>${picture ? `<img ${imageAttr}="${escapeHtml(preview || picture.src || picture.thumbnail_src)}" alt="" loading="lazy" decoding="async" />` : ""}</span>${caption ? `<span class="cap">${escapeHtml(caption)}</span>` : ""}</span>`;
}
// 她记进手账的那几轮，回复下面有一行小字。
function notebookRequests(characterId) {
  return new Set(featureMemories(state.dialogueByCharacter.get(characterId)?.memories).map(receipt => receipt?.memory)
    .filter(memory => memory && !memory.memory_id?.startsWith("g:") && memory.kind !== "communicator_topic").map(memory => memory.source_request_id));
}
// 出错时给能点的办法，不只是一句话。
const LINE_PROBLEMS = new Set(["credential_invalid", "line_expired", "provider_credential_rejected", "subscription_not_connected", "subscription_disconnected", "subscription_login_required"]);
const MODEL_PROBLEMS = new Set(["provider_model_unavailable", "provider_parameter_rejected", "provider_request_failed", "subscription_model_unavailable", "subscription_effort_unavailable"]);
const UNANSWERED = new Set(["stream_disconnected", "provider_timeout", "provider_network_error", "upstream_invalid_response", "role_guard_rejected", "generation_interrupted",
  "provider_stream_incomplete", "provider_invalid_response", "provider_response_too_large", "provider_unavailable", "provider_request_failed"]);
function retryLabel(message) {
  if (message.imageAttached && (!message.requestSnapshot || ["chat_offline", "request_result_unavailable"].includes(message.errorCode))) return "重新选图";
  if (message.errorCode === "request_result_unavailable") return "再发一次";
  if (message.errorCode !== "chat_offline" && message.requestSnapshot) return "查询原结果";
  return "重试";
}
function troubleMarkup(message) {
  const code = message.errorCode, retry = `<button type="button" class="btn sm" data-retry-message="${escapeHtml(message.id)}"${globalRequestBusy() ? " disabled" : ""}>${retryLabel(message)}</button>`;
  if (code === "request_result_unavailable") return `<div class="trouble"><span><b>没有收到回复。</b> 原结果暂时查不到，未自动重发。</span><span class="fix">${retry}</span></div>`;
  if (code === "subscription_result_unknown") return '<div class="trouble"><span>还不确定有没有生成，先看看你的个人连接器，别重复发送。</span></div>';
  const provider = state.config?.providers?.find(item => item.provider_id === state.provider), console_ = safeExternalUrl(provider?.console_url);
  const fixes = LINE_PROBLEMS.has(code) ? ['<button type="button" class="btn sm primary" data-fix="connect">重新接通</button>', retry]
    : code === "provider_quota_exhausted" ? [ios.available ? '<button type="button" class="btn sm primary" data-fix="quota">查看额度说明</button>' : console_ ? `<a class="btn sm primary" href="${escapeHtml(console_)}" target="_blank" rel="noreferrer">去厂商充值</a>` : "", '<button type="button" class="btn sm" data-fix="connect">换一条线路</button>', retry]
    : MODEL_PROBLEMS.has(code) ? ['<button type="button" class="btn sm primary" data-fix="model">换一个型号</button>', retry]
    : [retry];
  return `<div class="trouble"><span><b>${code === "request_cancelled" ? "已经停止。" : UNANSWERED.has(code) ? "没有收到回复。" : "没有发出去。"}</b> ${escapeHtml(displayError(new Error(code || "chat_failed")))}</span><span class="fix">${fixes.join("")}</span></div>`;
}
function timelineMarkup(thread, messages, hasEarlier, hasNewer) {
  const character = currentCharacter(), today = localDayKey(), notes = notebookRequests(thread.characterId), parts = [];
  // Respect an explicit voice reply when playable.
  const voiced = new Set(window.projectSnowVoice?.note ? thread.messages.filter(item => item.role === "user" && item.replyAs === "voice").map(item => item.requestId) : []);
  // 日期和钟点按访客自己的时间显示；「新的一天」按网站的换天时刻，也就是香港零点。
  let day = "", shown = "", previous = 0;
  for (const [index, message] of messages.entries()) {
    const key = localDayKey(message.createdAt), own = ownDay(message.createdAt);
    if (key === today && day !== today && (day || hasEarlier)) { parts.push(dayCardMarkup(thread)); shown = own; previous = 0; }
    if (own !== shown) {
      parts.push(`<div class="day-mark" data-ui-key="day:${own}">${escapeHtml(own === ownDay() ? "今天" : dayLabel(message.createdAt, { weekday: true }))}</div>`);
      previous = 0;
    }
    day = key;
    shown = own;
    if (message.createdAt - previous > 5 * 60000) parts.push(`<div class="message-time" data-ui-key="time:${escapeHtml(message.id)}">${escapeHtml(clock(message.createdAt))}</div>`);
    previous = message.createdAt;
    const user = message.role === "user", presenting = !user && presentationFor()?.messageId === message.id, latest = index === messages.length - 1;
    const blocks = user ? message.contentBlocks : visibleBlocksFor(message);
    if (presenting && !blocks.length) continue; // Nothing of it is out yet: the typing dots speak for her.
    const foot = [user && message.imageAttached ? "本轮附图 · 未保留原图" : "", message.partial ? "没说完，先留着收到的部分" : "", state.featurePreferences?.usagePreferences?.showUsage === true && !user ? usageText(message) : ""].filter(Boolean).map(escapeHtml).join(" · ");
    const note = !user && message.communicationChannel === "text" && (message.replyAs === "voice" || voiced.has(message.requestId)) && window.projectSnowVoice?.note?.(message, { presenting }) || "";
    const body = note || blocks.map(blockHtml).join("");
    parts.push(`<article class="message ${message.role} ${message.status}${key < today && (thread.dayChoice || state.dayContinuityPreference) === "start_today" ? " earlier-day" : ""}" data-message-id="${escapeHtml(message.id)}"><div class="message-avatar">${user ? analystAvatarMarkup({ priority: latest }) : avatarMarkup(character, { priority: latest })}</div><div class="message-body"><div class="message-content-stack${note ? " voice" : ""}">${body}</div>${user || presenting ? "" : window.projectSnowVoice?.bar(message) || ""}${foot ? `<div class="message-foot">${foot}</div>` : ""}${user && message.status === "failed" ? troubleMarkup(message) : ""}</div>${user || presenting ? "" : window.projectSnowVoice?.button(message) || ""}${presenting || !blocks.length ? "" : `<button type="button" class="ib message-do" data-message-menu="${escapeHtml(message.id)}" aria-label="${user ? "我的" : escapeHtml(character?.display_name || "她") + "的"}这条消息：更多操作" aria-haspopup="menu">${iconMarkup("more")}</button>`}</article>`);
    if (!user && message.requestId && notes.has(message.requestId) && !presenting) {
      void loadHandwriting();
      parts.push(`<button type="button" class="jot" data-ui-key="jot:${escapeHtml(message.id)}" data-notebook>${iconMarkup("pen")}${escapeHtml(character?.display_name || "她")}翻开手账，记了一笔</button>`);
    }
  }
  if (!hasNewer && day && day < today) parts.push(dayCardMarkup(thread));
  return parts.join("");
}
function usageText(message) {
  const usage = message?.usage, total = Number(usage?.total_tokens ?? 0), calls = Number(usage?.provider_calls ?? 0);
  return [calls > 0 ? `${calls} 次调用` : "", total > 0 ? `${total} tokens` : ""].filter(Boolean).join(" · ");
}
function emptyTimelineMarkup() {
  const character = currentCharacter();
  if (!character) return "";
  const name = escapeHtml(character.display_name), where = presenceText(character.character_id);
  return `<div class="greet">${polaroidMarkup(character, where || character.display_name)}<p>还没有和${name}聊过。打个招呼吧。</p><div class="starters"><button type="button" class="chip" data-starter-prompt="今天过得怎么样？">问问近况</button><button type="button" class="chip" data-starter-prompt="现在忙吗？">现在忙吗</button><button type="button" class="chip" data-starter-prompt="要不要一起喝杯茶？">约她喝茶</button></div></div>`;
}
async function onTimelineClick(event) {
  const target = event.target.closest?.("button");
  if (!target) return;
  const data = target.dataset;
  if (data.retryMessage) void retryMessage(data.retryMessage);
  else if (data.messageMenu) void messageMenu(target, data.messageMenu);
  else if (data.selectVoice) window.projectSnowVoice?.choose(data.selectVoice);
  else if (data.hear) window.projectSnowVoice?.toggle(currentThread()?.messages.find(message => message.id === target.closest("[data-message-id]").dataset.messageId));
  else if (data.transcript) void window.projectSnowVoice?.transcript(currentThread()?.messages.find(item => item.id === data.transcript));
  else if (data.fix === "connect") void openConnect();
  else if (data.fix === "quota" && ios.available) void openLazily("/ui/line.js", module => module.lineHelp(host, state.provider, "quota"));
  else if (data.fix === "model") go("page", "line");
  else if (data.day) void chooseDay(data.day);
  else if ("dayDefault" in data) {
    state.dayContinuityPreference = currentThread()?.dayChoice || "start_today";
    await saveConversationPreferences();
    renderTimeline({ preserveScroll: true });
    toast("以后每天都这样开始，设置里可以改");
  } else if ("notebook" in data) openDrawer("info-panel");
  else if (data.starterPrompt) {
    $("message-input").value = data.starterPrompt;
    updateInputCount();
    scheduleDraftSave();
    $("message-input").focus();
  } else if (target.id === "load-older-messages") void loadOlderMessages();
  else if (target.id === "load-newer-messages") loadNewerMessages();
}
// Keep the excerpt in its chat until accepted. v1 sends plain text only.
function replyDraft() {
  return currentThread()?.channel === "text" ? state.replyDrafts.get(draftKey()) : null;
}
function replyPrefix() {
  const draft = replyDraft();
  return draft ? `「引用${draft.name}：${draft.text}」\n${draft.tag ? "@" + draft.name + " " : ""}` : "";
}
function renderReplyDraft() {
  const chips = $("reply-chips"), draft = replyDraft(), owner = draftKey();
  chips.replaceChildren();
  chips.hidden = !draft;
  if (!draft) return;
  const chip = (label, name, remove) => h("button.chip.on", { "aria-label": "去掉" + name, title: label, onclick: () => {
    if (owner !== draftKey() || draft !== replyDraft()) return;
    remove();
    renderReplyDraft();
    updateInputCount();
    $("message-input").focus({ preventScroll: true });
  } }, h("span", {}, label), icon("x"));
  if (draft.tag) chips.append(chip("@" + draft.name, draft.name, () => { draft.tag = false; }));
  chips.append(chip("引用 " + draft.name + "：" + draft.text, "引用", () => state.replyDrafts.delete(owner)));
}
async function messageMenu(anchor, messageId) {
  const message = currentThread()?.messages.find(item => item.id === messageId);
  if (!message) return;
  const text = renderBlocksText(message.contentBlocks), mine = message.role === "user";
  const owner = draftKey();
  const logic = mine ? null : await ensureMemoryLogic().catch(() => null);
  if (owner !== draftKey() || groupsRuntime?.visible || !anchor.isConnected) return;
  const line = logic && favoriteRef(message), kept = line && logic.favorites.has(line);
  menu(anchor, [
    !mine && ["letter", "proactive_reminder"].includes(message.source) && currentThread().channel === "text" &&
      { label: "去找她", icon: "pin", run: () => owner === draftKey() && void visitCharacter(message.characterId) },
    text && currentThread()?.channel === "text" && { label: "引用", icon: "msg", run: () => {
      if (owner !== draftKey() || groupsRuntime?.visible) return;
      const excerpt = Array.from(text.replace(/\s+/g, " ").trim()).slice(0, 200).join("");
      state.replyDrafts.set(owner, { name: mine ? "我" : currentCharacter()?.display_name || "她", text: excerpt, tag: !mine });
      renderReplyDraft();
      updateInputCount();
      $("message-input").focus({ preventScroll: true });
    } },
    text && { label: "复制", icon: "copy", run: async () => { try { await navigator.clipboard.writeText(text); toast("已复制"); } catch { toast("浏览器不让复制，请手动选中"); } } },
    line && { label: kept ? "取消收藏" : "收藏", icon: "star", run: async () => toast(await logic.favorites.toggle(line) ? "已放进收藏夹" : kept ? "已取消收藏" : "这句暂时收藏不了") },
    mine ? null : { label: "反馈", icon: "note", run: () => void openFeedback(message.id) },
  ]);
}
// 收藏的是一整句台词，最长 240 字。
function favoriteRef(message) {
  const index = message.contentBlocks.findIndex(item => ["message", "speech"].includes(item.type) && item.text);
  if (index < 0) return null;
  const text = message.contentBlocks[index].text, start = text.length - text.trimStart().length;
  let end = text.trimEnd().length;
  if (Array.from(text.slice(start, end)).length > 240) end = start + Array.from(text.slice(start)).slice(0, 240).join("").length;
  return { messageId: message.id, blockIndex: index, start, end };
}
async function showMessage(messageId) {
  const target = await storeGet("messages", messageId);
  if (!target) { toast("原来的那条已经不在了"); return false; }
  if (!await openCharacter(target.characterId)) return false;
  if (target.communicationChannel === "in_person" || currentThread()?.channel === "in_person") return openFeatureTranscript({ messageId });
  const thread = currentThread(), messages = await loadMessagePage(target.characterId, { limit: Number.MAX_SAFE_INTEGER });
  thread.messages = [...new Map([...messages, ...thread.messages].map(message => [message.id, message])).values()].sort(compareMessageCursor);
  const shown = surfaceHistory(), index = shown.findIndex(message => message.id === messageId);
  state.timelineVisibleLimit = 60;
  state.timelineEndId = index + 20 < shown.length - 1 ? shown[index + 20].id : "";
  renderTimeline({ preserveScroll: true });
  pointOut([...$("timeline").querySelectorAll("[data-message-id]")].find(node => node.dataset.messageId === messageId));
  return true;
}
function pointOut(node) {
  if (!node) return;
  node.scrollIntoView({ block: "center" });
  node.classList.add("is-target");
  window.setTimeout(() => node.classList.remove("is-target"), 2600);
}
function renderTimeline({ forceScroll = false, preserveScroll = false } = {}) {
  renderCurrentRendezvous();
  // Render the saved window when the communicator becomes visible.
  if (featureEnabled("motion_v2") && $("text-surface").hidden) return;
  const thread = currentThread();
  const allMessages = surfaceHistory();
  const window = historyWindow(allMessages, state.timelineEndId, state.timelineVisibleLimit);
  const messages = window.messages;
  const timeline = $("timeline");
  timeline.style.overflowAnchor = "none";
  // Automatic anchoring is immediate.
  timeline.style.scrollBehavior = "auto";
  const viewport = timelineScrollSnapshot?.characterId === state.selected ? timelineScrollSnapshot : null;
  const wasNearBottom = viewport ? viewport.nearBottom : timelineNearBottom();
  const previousTop = viewport?.top ?? timeline.scrollTop;
  const timelineTop = timeline.getBoundingClientRect().top;
  const anchorNode = [...timeline.querySelectorAll("[data-message-id]")].find(node => node.getBoundingClientRect().bottom > timelineTop);
  const anchorId = viewport?.anchorId || anchorNode?.dataset.messageId;
  const anchorOffset = viewport?.anchorOffset ?? (anchorNode ? anchorNode.getBoundingClientRect().top - timelineTop : null);
  const previousCount = Number(timeline.dataset.messageCount || 0);
  const older = thread?.hasOlderMessages || window.start > 0 ? '<button id="load-older-messages" class="btn sm load-more" type="button">更早的消息</button>' : "";
  const newer = window.hasNewer ? '<button id="load-newer-messages" class="btn sm load-more" type="button">更新的消息</button>' : "";
  if (!messages.length) {
    reconcileMarkup(timeline, older + timelineTypingMarkup() + emptyTimelineMarkup());
    timeline.dataset.messageCount = "0";
    bindAvatarImages(timeline);
    observeTimelineViewport();
    return;
  }
  reconcileMarkup(timeline, older + timelineMarkup(thread, messages, Boolean(older), window.hasNewer) + newer + (window.hasNewer ? "" : timelineTypingMarkup()));
  timeline.dataset.messageCount = String(messages.length);
  bindAvatarImages(timeline);
  for (const message of messages) {
    if (state.seenMessageEntries.has(message) || state.paintedMessageIds.has(message.id)) continue;
    markMessageEntrySeen(message);
    // Historical rows and background arrivals must not animate on re-render.
    if (!featureEnabled("motion_v2") || quietPresentation() || message.createdAtEstimated || Date.now() - message.createdAt > 3000 || !wasNearBottom) continue;
    const node = [...timeline.querySelectorAll("[data-message-id]")].find(item => item.dataset.messageId === message.id);
    if (!node) continue;
    node.classList.add("is-new");
  }
  const newMessages = allMessages.length > previousCount;
  timeline.dataset.messageCount = String(allMessages.length);
  if (window.hasNewer) $("new-replies").hidden = false;
  if (!preserveScroll && (forceScroll || wasNearBottom || previousCount === 0)) {
    timeline.scrollTop = timeline.scrollHeight;
    $("new-replies").hidden = !window.hasNewer;
  } else if (!preserveScroll) {
    // Keep the same historical row at the same viewport position when reply bubbles…
    const anchor = [...timeline.querySelectorAll("[data-message-id]")].find(node => node.dataset.messageId === anchorId);
    timeline.scrollTop = previousTop;
    if (anchor && anchorOffset !== null) timeline.scrollTop += anchor.getBoundingClientRect().top - timeline.getBoundingClientRect().top - anchorOffset;
    if (newMessages && messages[messages.length - 1]?.role === "assistant") $("new-replies").hidden = false;
  }
  sampleVisibleReplyPaints();
  observeTimelineViewport();
  const latestAssistant = [...messages].reverse().find((message) => message.role === "assistant" && message.status === "sent" && !presentationFor()?.messageId);
  if (latestAssistant && timeline.dataset.announcedMessageId !== latestAssistant.id) {
    timeline.dataset.announcedMessageId = latestAssistant.id;
    $("conversation-announcer").textContent = `${currentCharacter()?.display_name || "角色"}有新回复`;
  }
}
function latestInPersonMessage(role = "") {
  const thread = currentThread();
  return [...(thread?.messages || [])].reverse().find((message) => !state.readyReplyIds.has(message.id)
    && (!thread.conversationSegmentId || message.conversationSegmentId === thread.conversationSegmentId)
    && message.communicationChannel === "in_person" && (message.status !== "failed" || message.partial) && (!role || message.role === role)) || null;
}
function typewriterCompleted(key, value) {
  const announcement = value
    ? `${currentCharacter()?.display_name || "角色"}：${value}`
    : "";
  return Boolean(
    key
    && state.typewriter.key === key
    && state.typewriter.fullText === ""
    && state.typewriter.displayedText === value
    && $("stage-speech")?.textContent === value
    && $("stage-announcer")?.dataset.key === key
    && (!value || $("stage-announcer")?.textContent === announcement)
  );
}
function waitForTypewriterCompletion(key, text, signal) {
  if (snowFeatureLogic?.reading.owns(key)) return snowFeatureLogic.reading.wait(key, signal);
  const value = plain(text);
  if (signal?.aborted) return Promise.reject(new DOMException("Aborted", "AbortError"));
  if (typewriterCompleted(key, value)) return Promise.resolve(true);
  return new Promise((resolve, reject) => {
    const complete = () => {
      if (!typewriterCompleted(key, value)) return;
      cleanup();
      resolve(true);
    };
    const abort = () => {
      cleanup();
      reject(new DOMException("Aborted", "AbortError"));
    };
    const cleanup = () => {
      document.removeEventListener("project-snow:typewriter-complete", complete);
      signal?.removeEventListener("abort", abort);
    };
    document.addEventListener("project-snow:typewriter-complete", complete);
    signal?.addEventListener("abort", abort, { once: true });
    complete();
  });
}
function finishTypewriter(key, value) {
  if (state.typewriter.key !== key) return false;
  window.clearTimeout(state.typewriter.timer);
  state.typewriter.timer = 0;
  state.typewriter.displayedText = value;
  state.typewriter.fullText = "";
  const speechNode = $("stage-speech");
  speechNode.classList.remove("is-typing");
  speechNode.classList.remove("is-revealing");
  speechNode.setAttribute("aria-busy", "false");
  speechNode.textContent = value;
  if (value) recordReplyPaint(latestInPersonMessage("assistant")?.requestId, speechNode);
  const announcement = value
    ? `${currentCharacter()?.display_name || "角色"}：${value}`
    : "";
  if (
    value
    && (
      $("stage-announcer").dataset.key !== key
      || $("stage-announcer").textContent !== announcement
    )
  ) {
    $("stage-announcer").dataset.key = key;
    $("stage-announcer").textContent = announcement;
  }
  document.dispatchEvent(new Event("project-snow:typewriter-complete"));
  syncFastForward();
  return true;
}
function renderTypewriter(text, key, animate = true) {
  const value = plain(text);
  const speechNode = $("stage-speech");
  if (
    state.typewriter.key === key
    && (state.typewriter.fullText === value || state.typewriter.displayedText === value)
  ) {
    if (state.typewriter.fullText === value && state.typewriter.timer) {
      if (!animate || reducedMotion()) {
        finishTypewriter(key, value);
        return;
      }
      speechNode.classList.remove("is-typing");
      speechNode.classList.add("is-revealing");
      speechNode.setAttribute("aria-busy", "true");
      if (speechNode.textContent !== state.typewriter.displayedText) speechNode.textContent = state.typewriter.displayedText;
      return;
    }
    if (typewriterCompleted(key, value)) return;
    if (state.typewriter.displayedText === value) {
      finishTypewriter(key, value);
      return;
    }
  }
  const previousKey = state.typewriter.key;
  const previousDisplayed = state.typewriter.displayedText;
  window.clearTimeout(state.typewriter.timer);
  state.typewriter.key = key;
  state.typewriter.fullText = value;
  state.typewriter.displayedText = "";
  if (!animate || !value || quietPresentation()) {
    finishTypewriter(key, value);
    return;
  }
  const prefix = previousKey === key && value.startsWith(previousDisplayed)
    ? previousDisplayed
    : "";
  const characters = graphemeSegments(value);
  let index = graphemeSegments(prefix).length;
  let displayed = prefix;
  const plan = typewriterRevealPlan(characters, index);
  let planIndex = 0;
  speechNode.classList.remove("is-typing");
  speechNode.classList.add("is-revealing");
  speechNode.setAttribute("aria-busy", "true");
  speechNode.textContent = prefix;
  const revealNext = () => {
    if (state.typewriter.key !== key || state.typewriter.fullText !== value) return;
    state.typewriter.timer = 0;
    const step = plan.steps[planIndex];
    if (!step) {
      finishTypewriter(key, value);
      return;
    }
    displayed += characters.slice(index, step.end).join("");
    index = step.end;
    planIndex += 1;
    speechNode.textContent = displayed;
    state.typewriter.displayedText = displayed;
    if (displayed) recordReplyPaint(latestInPersonMessage("assistant")?.requestId, speechNode);
    if (index >= characters.length) {
      finishTypewriter(key, value);
      return;
    }
    state.typewriter.timer = window.setTimeout(
      revealNext,
      step.delayAfter,
    );
  };
  state.typewriter.timer = window.setTimeout(revealNext, featureEnabled("chat_latency_v2") ? 0 : plan.initialDelay);
  syncFastForward();
}
// null returns mouth control to text.
function setMouth(requestId, speaking) {
  if (singleSpine?.latest?.requestId !== requestId) return;
  singleSpine.externalSpeaking = speaking;
  singleSpine.syncSpeaking?.();
}
let singleSpine = null;
// Ignore class mutations until the wake frame.
featureOn("phone-visibility", () => { if (singleSpine) singleSpine.speaking = null; });
let approachingSpine = null;
function prepareVisitPortrait(cid) {
  if (!state.config?.group_chat?.features?.spine || state.featurePreferences.dynamicPortraits === false ||
      reducedMotion() || !characterById(cid)) return () => {};
  if (singleSpine?.cid === cid && singleSpine.outfit === wardrobe?.current(cid)?.id) return () => {};
  const epoch = state.historyEpoch, rack = wardrobe;
  if (approachingSpine?.cid === cid && approachingSpine.epoch === epoch && approachingSpine.rack === rack) return () => {};
  approachingSpine?.cancel();
  const trip = approachingSpine = {cid, epoch, rack, ready:null, cancel() {
    if (approachingSpine !== trip) return;
    approachingSpine = null;
    trip.ready?.discard();
  }};
  void import("/modules/character-stage/product.mjs").then(module => {
    if (approachingSpine !== trip || singleSpine?.cid === cid || state.historyEpoch !== epoch ||
        rack !== wardrobe || reducedMotion() || state.featurePreferences.dynamicPortraits === false) return;
    trip.ready = module.prepareSingleStage({characterId:cid, wardrobe:rack});
  }).catch(trip.cancel);
  return trip.cancel;
}

function disposeSingleSpine() {
  const prior = singleSpine; singleSpine = null;
  prior?.stage?.dispose(); prior?.observer?.disconnect(); prior?.host.remove();
  delete $("scene-stage").dataset.spineReady;
}
function syncSingleSpine(character, message, expressionState, live) {
  const enabled = state.config?.group_chat?.features?.spine && state.featurePreferences.dynamicPortraits !== false &&
    !reducedMotion() && character && !groupsRuntime?.visible && $("chat-app").dataset.channel === "in_person";
  if (!enabled) { if (singleSpine) disposeSingleSpine(); return; }
  const cid = character.character_id;
  const outfit = wardrobe?.current(cid)?.id;
  if (singleSpine?.cid !== cid || singleSpine?.outfit !== outfit) {
    if (singleSpine) cancelStageArt({ hide: true });
    disposeSingleSpine();
    const host = document.createElement("div"); host.className = "single-spine"; host.setAttribute("aria-hidden","true");
    $("scene-stage").append(host);
    const slot = singleSpine = {cid, outfit, host};
    // Load stage bounds and still visibility before drawing.
    void Promise.all([import("/modules/character-stage/product.mjs"), loadStyles("/ui/scene.css"),
      loadStyles("/modules/character-stage/solo.css")]).then(async ([module]) => {
      if (singleSpine !== slot) return;
      const trip = approachingSpine;
      const prepared = trip?.cid === cid && trip.epoch === state.historyEpoch ? trip.ready : null;
      const stage = await module.mountSingleStage(host,{characterId:cid, wardrobe, prepared,
        mobile:matchMedia("(max-width: 600px), (pointer: coarse)").matches,
        onStatus: status => {
          if (singleSpine !== slot) return;
          const ready = status.renderer === "dynamic";
          if (ready) {
            state.stageEnterAnimation?.cancel();
            cancelStageArtTransition();
          }
          $("scene-stage").dataset.spineReady = String(ready);
        }});
      if (singleSpine !== slot) { stage.dispose(); return; }
      slot.stage = stage;
      const speechNode = $("stage-speech");
      slot.syncSpeaking = changes => {
        if (phoneSuspended || slot !== singleSpine || covered() || groupsRuntime?.visible ||
            changes && slot.speaking === null) return;
        const active = !document.hidden && !!(slot.externalSpeaking ?? (slot.live && speechNode.classList.contains("is-revealing")));
        if (active === slot.speaking) return;
        slot.speaking = active;
        stage.setSpeaking(active);
      };
      slot.observer = new MutationObserver(slot.syncSpeaking);
      slot.observer.observe(speechNode, {attributes:true, attributeFilter:["class"]});
      if (slot.latest) stage.present(slot.latest);
      slot.syncSpeaking();
    }).catch(() => { if (singleSpine === slot) $("scene-stage").dataset.spineReady = "false"; });
  }
  // Saved text must not claim a pending live cue.
  const waiting = message?.requestId && message.requestId !== singleSpine.latest?.requestId &&
    typingStateFor(cid)?.requestId === message.requestId;
  if (message?.status === "pending" || (!live && waiting)) return;
  if (message?.requestId !== singleSpine.latest?.requestId || live) singleSpine.live = Boolean(live);
  // A scene and its greeting may share a request ID.
  const stageId = message?.source === "scene_action" ? "scene:" + message.requestId : message?.requestId;
  const value = {requestId:stageId || "entry", utteranceIndex:0, expressionState,
    stageMotion:message?.stageMotion || "none", live:Boolean(live)};
  if (singleSpine.latest?.requestId !== value.requestId) {
    delete singleSpine.speaking;
    singleSpine.externalSpeaking = window.projectSnowVoice?.following?.(value.requestId) ? false : null;
  }
  // Keep live cues across repaints.
  if (!singleSpine.stage && !live && singleSpine.latest?.requestId === value.requestId &&
      singleSpine.latest.live && window.projectSnowVoice?.following?.(value.requestId)) return;
  singleSpine.latest = value; singleSpine.stage?.present(value);
}
// An activity temporarily borrows the portrait without changing chat history.
let activeGameLine = null;
function gameSpeaker(gameId, line, live = false) {
  if (!gameId || gameId !== state.playingActivity || groupsRuntime?.visible ||
      !line || line.characterId !== state.selected || currentThread()?.channel !== "in_person") return;
  const message = { ...line, communicationChannel: "in_person", status: "sent",
    stageMotion: line.performance?.stage_motion || "none", expressionState: line.performance?.expression_state || "neutral" };
  const stillHere = () => activeGameLine === message && gameId === state.playingActivity &&
    message.characterId === state.selected && !groupsRuntime?.visible && currentThread()?.channel === "in_person";
  activeGameLine = message;
  const actor = currentCharacter(), art = $("stage-character-art"), expression = expressionStateForMessage(message);
  syncSingleSpine(actor, message, expression, live);
  const seq = state.stageMotionRequestSequence;
  void updateStageCharacterArt(art, actor, expression, "").then(ready => {
    if (!ready || !stillHere()) return;
    applyStageActorAnchor(art);
    if (live) playStageMotion(art, message, {messageId:message.id, activity:gameId}, seq);
  }).catch(() => {});
  return {
    setSpeaking(speaking) { if (stillHere()) setMouth(message.requestId, speaking); },
    stop() {
      if (activeGameLine !== message) return;
      setMouth(message.requestId, false);
      activeGameLine = null;
      cancelStageMotion();
    }
  };
}
function renderStage() {
  if (gatheringOpen() || (activeGameLine && state.playingActivity)) return;
  const renderSequence = ++state.stageRenderSequence;
  const character = currentCharacter();
  const assistantMessage = latestInPersonMessage("assistant");
  const expressionState = expressionStateForMessage(assistantMessage);
  const artNode = $("stage-character-art");
  const livePresentation = presentationFor();
  const motionPresentation = livePresentation?.messageId === assistantMessage?.id && ownsChatVoice(typingStateFor()?.visit)
    ? livePresentation : null;
  if (motionPresentation?.waitingForSound) {
    $("stage-narration").textContent = "";
    const node = $("stage-speech");
    node.classList.remove("is-revealing", "snow-paged");
    node.setAttribute("aria-busy", "true");
    node.textContent = "正在说话中…";
    return;
  }
  syncSingleSpine(character, assistantMessage, expressionState, motionPresentation);
  const motionRequestSequence = state.stageMotionRequestSequence;
  let artReady = Promise.resolve(false);
  if ($("chat-app").dataset.channel !== "in_person") {
    cancelStageArt({ hide: true });
    if (featureEnabled("chat_latency_v2")) {
      window.clearTimeout(state.typewriter.timer);
      state.typewriter = { key: "", timer: 0, fullText: "", displayedText: "" };
      return;
    }
  } else {
    artReady = updateStageCharacterArt(artNode, character, expressionState,
      normalizePerformanceId(assistantMessage?.performanceId ?? assistantMessage?.performance_id, assistantMessage?.communicationChannel)
    );
    void artReady.then((ready) => {
      if (ready && motionPresentation) {
        playStageMotion(artNode, assistantMessage, motionPresentation, motionRequestSequence);
      }
      if (ready) applyStageActorAnchor(artNode);
    });
  }
  const pending = typingStateFor();
  const speechKey = assistantMessage ? speechTypewriterKey(assistantMessage) : "";
  const liveReply = pending?.phase === "presenting" && pending.channel === "in_person"
    && assistantMessage?.requestId === pending.requestId;
  if (!featureEnabled("chat_latency_v2") && liveReply && $("chat-app").dataset.channel === "in_person" && state.typewriter.key !== speechKey) {
    // Repeated renders share one deadline.
    if (state.stageSpeechGate?.key !== speechKey) {
      state.stageSpeechGate = { key: speechKey, deadline: performance.now() + STAGE_SPEECH_SYNC_WAIT_MS };
    }
    const remaining = Math.max(0, state.stageSpeechGate.deadline - performance.now());
    if (remaining > 0) {
      void Promise.race([artReady, delay(remaining)]).then(() => {
        if (renderSequence !== state.stageRenderSequence || currentCharacter()?.character_id !== character?.character_id
          || $("chat-app").dataset.channel !== "in_person") return;
        renderStageSpeech(assistantMessage);
      });
      return;
    }
  }
  renderStageSpeech(assistantMessage);
}
function renderStageSpeech(assistantMessage) {
  const pending = typingStateFor();
  const speechNode = $("stage-speech");
  const hasConfirmedBody = assistantMessage?.requestId === pending?.requestId && assistantMessage?.committedBlocks?.length;
  if (!hasConfirmedBody && pending?.channel === "in_person" && ["connecting", "typing", "arrival", "segment"].includes(pending.phase)) {
    snowFeatureLogic?.reading.cancel();
    window.clearTimeout(state.typewriter.timer);
    state.typewriter.timer = 0;
    if (pending.phase !== "segment") {
      state.typewriter.key = "";
      state.typewriter.fullText = "";
      state.typewriter.displayedText = "";
    }
    speechNode.classList.remove("is-revealing");
    speechNode.classList.add("is-typing");
    speechNode.setAttribute("aria-busy", "true");
    speechNode.innerHTML = typingIndicatorMarkup(characterById(pending.characterId), { includeAvatar: false });
    syncStageQuickMenu();
    return;
  }
  speechNode.classList.remove("is-typing");
  speechNode.setAttribute("aria-busy", "false");
  const visibleAssistantBlocks = assistantMessage ? visibleBlocksFor(assistantMessage) : [];
  const waitsForVoice = assistantMessage?.status === "pending" && window.projectSnowVoice?.expects?.(assistantMessage.characterId);
  const action = waitsForVoice ? "" : inPersonSurfaceText(visibleAssistantBlocks, "action");
  const completeSpeech = waitsForVoice ? "" : inPersonSurfaceText(visibleAssistantBlocks, "speech");
  const conversationStarted = (currentThread()?.messages || []).some(message => message.communicationChannel === "in_person"
    && message.source !== "presence_arrival" && message.conversationSegmentId === currentThread()?.conversationSegmentId);
  const direction = action || (!assistantMessage && !conversationStarted ? plain(state.scene?.character_activity) : "");
  if ($("stage-narration").textContent !== direction) $("stage-narration").textContent = direction;
  const speech = completeSpeech || (!assistantMessage && !conversationStarted ? "……" : "");
  const speechKey = assistantMessage
    ? completeSpeech
      ? speechTypewriterKey(assistantMessage)
      : `${plain(assistantMessage.characterId)}:${plain(assistantMessage.requestId)}:${plain(assistantMessage.id)}:placeholder`
    : `scene:${state.selected}:${state.scene?.visual_key || "generic"}`;
  const livePresentation = presentationFor();
  const liveReply = assistantMessage && ownsChatVoice(pending?.visit) && (livePresentation?.messageId === assistantMessage.id
    || pending?.channel === "in_person" && pending.requestId === assistantMessage.requestId);
  // Confirmed replies take priority over decorative arrival/scene transitions…
  if (liveReply && (completeSpeech || action)
      && scenery?.playing()) cancelSnowScenePresentation();
  if (snowFeatureLogic?.reading.enabled()) {
    window.clearTimeout(state.typewriter.timer);
    state.typewriter = { key: speechKey, timer: 0, fullText: "", displayedText: "" };
  }
  const track = completeSpeech && $("chat-app").dataset.channel === "in_person" &&
    window.projectSnowVoice?.stage(assistantMessage, Boolean(liveReply));
  const paged = assistantMessage?.status === "sent" && completeSpeech
    && snowFeatureLogic?.reading.present({ message: assistantMessage, text: completeSpeech, lead: action, key: speechKey, track,
      animate: !quietPresentation() && (!featureEnabled("chat_latency_v2") || Boolean(liveReply)),
      onFirstPaint: () => recordReplyPaint(assistantMessage.requestId, speechNode) });
  if (!paged) renderTypewriter(speech, speechKey, !featureEnabled("chat_latency_v2") || Boolean(liveReply));
  if (waitsForVoice) speechNode.textContent = "正在说话中…";
  if (assistantMessage?.partial) {
    $("stage-presence-status").hidden = false;
    $("stage-presence-status").textContent = "没说完，先留着收到的部分。";
  }
  if (completeSpeech && quietPresentation()) recordReplyPaint(assistantMessage?.requestId, speechNode);
  syncStageQuickMenu();
}
function evidenceSourcesMarkup(message) {
  const sources = message?.evidenceSources || [];
  return sources.length ? `<details class="evidence-sources"><summary>查看原作来源</summary><ul>${sources.map(source => `<li>${escapeHtml(source.title || "公开原作资料")}</li>`).join("")}</ul></details>` : "";
}
function renderTranscript() {
  if ($("transcript-panel").hidden) return;
  if (groupsRuntime?.visible) return groupsRuntime.renderTranscript($("transcript-content"));
  const messages = surfaceHistory("transcript"), view = historyWindow(messages, state.transcriptEndId, state.transcriptVisibleLimit), name = escapeHtml(currentCharacter()?.display_name || "她");
  const older = currentThread()?.hasOlderMessages || view.start > 0 ? '<button id="transcript-older" class="btn sm load-more" type="button">更早的</button>' : "";
  const newer = view.hasNewer ? '<button id="transcript-newer" class="btn sm load-more" type="button">更新的</button>' : "";
  reconcileMarkup($("transcript-content"), older + (view.messages.map(message => {
    const blocks = message.role === "assistant" && message.displayBlocks?.length ? message.displayBlocks : message.contentBlocks;
    return `<article class="transcript-entry" data-message-id="${escapeHtml(message.id)}"><header><b>${message.role === "user" ? "我" : name}</b><span>${message.communicationChannel === "text" ? "通讯器" : "面对面"}</span><time>${escapeHtml(`${shortTime(message.createdAt)}${ownDay(message.createdAt) === ownDay() ? "" : ` ${clock(message.createdAt)}`}`)}</time></header><p>${blocks.map(item => item.type === "sticker" ? `〔${escapeHtml(item.caption || "表情")}〕` : item.type === "action" ? `（${escapeHtml(item.text)}）` : escapeHtml(item.text)).join("\n")}</p>${evidenceSourcesMarkup(message)}</article>`;
  }).join("") || "<p>还没有聊过。</p>") + newer);
  window.projectSnowVoice?.replayButtons?.($("transcript-content"), view.messages);
  if ($("transcript-older")) $("transcript-older").onclick = () => { void loadOlderMessages("transcript"); };
  if ($("transcript-newer")) $("transcript-newer").onclick = () => loadNewerMessages("transcript");
}

function renderScene() {
  const scene = state.scene || {}, key = sceneKey();
  renderHeader();
  if (gatheringOpen()) return renderCharacters();
  const label = () => {
    $("in-person-surface").dataset.scene = key;
    $("stage-location").textContent = scene.character_location || "正在过去";
    $("stage-time").textContent = ` · ${PERIOD_NAMES[currentPeriod()]}`;
    const after = state.snowVeilAfter;
    state.snowVeilAfter = null;
    after?.();
  };
  if (scenery) scenery.move({ key, location: plain(scene.character_location), activity: plain(scene.character_activity) }, label);
  else label();
  renderStage();
  void renderInfo();
  renderCharacters();
}
function movementCatalog() {
  const configuredCatalog = state.config?.movement_catalog;
  const values = Array.isArray(configuredCatalog)
    ? configuredCatalog
    : configuredCatalog && typeof configuredCatalog === "object"
      ? Object.entries(configuredCatalog).map(([locationId, value]) => typeof value === "string" ? { location_id: locationId, display_name: value } : { location_id: locationId, ...value })
      : [];
  return values
    .filter((item) => item && (item.display_name || item.name || item.location_name))
    .filter((item) => !["base_canteen", "canteen"].includes(plain(item.location_id)))
    .slice(0, 20);
}
function movementInvitationFor(item, name) {
  const template = plain(item?.invitation_text || item?.invitation_template || item?.invitation || "现在一起去{location_name}吗？");
  return template
    .replaceAll("${location_name}", name)
    .replaceAll("{location_name}", name)
    .replaceAll("{location}", name)
    .trim();
}
function renderAll() { renderTimeline(); renderStage(); renderTranscript(); renderRequestStatus(); }

function photoTools() {
  // The narrow composer needs its compact layout before the photo button appears.
  return Promise.all([loadOptionalModule("/ui/chat-image.js"), loadStyles("/ui/chat-image.css")]).then(([module]) => {
    Object.assign(errorMessages, module.imageProblems);
    return module;
  });
}
let openingPhoto = false;
async function attachPhotoPicker() {
  if (openingPhoto || singlePhoto || !state.config?.image_input?.enabled || covered() || groupsRuntime?.visible) return;
  openingPhoto = true;
  try {
    const { photoComposer } = await photoTools();
    singlePhoto = photoComposer(host, { form: $("composer"), input: $("message-input"),
      changed: updateComposerAvailability, scope: () => {
        const thread = currentThread();
        return thread && !groupsRuntime?.visible && !covered() ? {
          stamp: [chatVisit, thread.characterId, thread.channel],
          label: (thread.channel === "in_person" ? "面对面 · " : "单聊 · ") + currentCharacter().display_name
        } : null;
      } });
    updateComposerAvailability();
  } catch { if (!covered()) toast("图片工具未加载。可以继续发文字，重进对话后再试。"); }
  finally { openingPhoto = false; }
}

function updateComposerAvailability() {
  const writable = state.writerOwned && !writerTakeover;
  const selected = Boolean(state.selected), inPerson = currentThread()?.channel === "in_person", busy = globalRequestBusy() || !writable;
  const name = currentCharacter()?.display_name || "她";
  $("message-input").disabled = !selected || !writable;
  for (const id of ["send-message", "go-in-person", "open-communicator", "open-movement-shortcuts", "stage-go-together"]) $(id).disabled = !selected || busy;
  singlePhoto?.update(!selected || busy);
  if (singlePhoto?.busy()) $("send-message").disabled = true;
  $("toggle-sticker").hidden = inPerson;
  $("toggle-action").hidden = !inPerson;
  $("toggle-sticker").disabled = !selected || busy || inPerson;
  $("toggle-action").disabled = !selected || !writable || !inPerson;
  document.querySelectorAll("[data-retry-message], .request-recovery").forEach((button) => { button.disabled = busy; });
  $("current-rendezvous").querySelectorAll("button").forEach(button => { button.disabled = busy && button.dataset.currentRendezvous !== "hide"; });
  $("analyst-action-field").hidden = !inPerson || !state.actionComposerOpen;
  $("toggle-action").setAttribute("aria-expanded", String(inPerson && state.actionComposerOpen));
  updateActionDraftIndicator();
  $("message-input").placeholder = !selected ? "" : PHONE.matches ? "发点什么" : !configured() ? missingLine() : inPerson ? "说些什么，也可以只写动作……" : `给${name}发消息……`;
  const me = state.account?.signed_in ? state.account : null;
  $("me-name").textContent = me?.account?.username || "分析员";
  $("me-note").textContent = recordStatus();
  $("me-note").hidden = !me;
  syncVoiceAsk();
  if (!PHONE.matches && state.voiceAsk && !inPerson && selected && configured()) $("message-input").placeholder = `说点什么，${name}会发语音回你……`;
  renderSelectedSticker();
  featureEmit("busy-changed", { busy });
}
// v2 writes before setChannel. Stop only on the first real channel change.
function leaveVoiceChannel(thread, next, visit = chatVisit) {
  if (!thread || thread !== currentThread() || thread.channel === next || !ownsChatVoice(visit)) return;
  const pending = typingStateFor(thread.characterId);
  if (pending?.channel === thread.channel) pending.visit = null;
  window.projectSnowVoice?.leave();
}
async function setChannel(channel, persist = true, targetThread = null) {
  const thread = targetThread || currentThread();
  leaveVoiceChannel(thread, channel);
  if (thread?.channel === "text" && channel !== "text") flushCommunicatorPresentation(thread.characterId, { render: false });
  // Selection already saved the previous owner's composer.
  if (persist && thread && thread.characterId === state.selected) await saveDraftNow();
  if (thread && thread.channel !== (channel === "in_person" ? "in_person" : "text")) {
    cancelPresentationQueue(thread.characterId);
  }
  if (thread) {
    thread.channel = channel === "in_person" ? "in_person" : "text";
    if (persist) await dbPutThread(thread);
    featureEmit("channel-changed", { characterId: thread.characterId, channel: thread.channel });
  }
  // A character switch may happen while the persistence write is pending.
  if (thread && thread.characterId !== state.selected) return;
  if (state.composerDraftKey !== draftKey(state.selected, channel)) closeImmersivePopovers({ restoreFocus: false });
  if (channel !== "in_person") cancelSnowScenePresentation();
  const composerChanged = state.composerDraftKey !== draftKey(state.selected, channel);
  if (channel === "in_person" && !$("text-surface").hidden) rememberTimelineViewport();
  const snapshot = prepareSurfaceMotion(channel);
  if (composerChanged) state.actionComposerOpen = false;
  if (channel === "in_person") state.selectedSticker = null;
  else cancelStageArt({ hide: true });
  syncSurface();
  syncScenery();
  renderAll();
  animateSurface(channel, snapshot);
  // Arrival can confirm the already-visible channel after an IndexedDB write.
  if (composerChanged) restoreDraft();
  updateComposerAvailability();
}
async function requestHistory(thread, excluded = "") {
  const { historyRows, origin } = await import("/modules/dialogue-history.mjs");
  const rows = await historyRows(thread, excluded, id => storeGet("messages", id));
  if (thread.historyEpoch !== state.historyEpoch) throw Error("history_busy");
  return rows.map(message => ({
    role: message.role,
    ...(currentGroupConfig()?.dialogue_history && origin(message) && { origin: origin(message) }),
    communication_channel: message.communicationChannel,
    content_blocks: wireBlocks(message.contentBlocks),
    ...(featureEnabled("expression_history") && message.role === "assistant" && message.communicationChannel === "in_person"
      ? { expression_state: expressionStateForMessage(message) } : {}),
    created_at: new Date(message.createdAt || Date.now()).toISOString(),
  }));
}
function inputBlocks() {
  const channel = currentThread()?.channel || "text";
  const speech = $("message-input").value.trim();
  const action = $("action-input").value.trim();
  if (channel === "text") {
    const blocks = speech ? [{ type: "message", text: speech }] : [];
    if (state.selectedSticker) blocks.push({ type: "sticker", assetId: state.selectedSticker.asset_id, caption: state.selectedSticker.caption, src: state.selectedSticker.src, displaySrc: state.selectedSticker.display_src, thumbnailSrc: state.selectedSticker.thumbnail_src, animated: state.selectedSticker.animated, displayAnimated: state.selectedSticker.display_animated });
    return blocks;
  }
  return [action ? { type: "action", text: action } : null, speech ? { type: "speech", text: speech } : null].filter(Boolean);
}
function resizeMessageInput() {
  const input = $("message-input");
  if (!input.getClientRects().length) return;
  const style = getComputedStyle(input);
  const minimum = Number.parseFloat(style.minHeight) || 0;
  const maximum = Number.parseFloat(style.maxHeight) || Infinity;
  const borders = Number.parseFloat(style.borderTopWidth) + Number.parseFloat(style.borderBottomWidth);
  // While capped text still overflows, leave the live box alone so the browser can…
  if (input.value && input.offsetHeight >= maximum && input.scrollHeight > input.clientHeight) return;
  const scrollTop = input.scrollTop;
  // Measure from the intrinsic single row so deletion and wider layouts shrink…
  input.style.height = "auto";
  input.style.overflowY = "hidden";
  // A long placeholder can wrap even when the composer has no draft.
  const height = input.value ? input.scrollHeight + borders : input.offsetHeight;
  input.style.height = `${Math.max(minimum, Math.min(maximum, height))}px`;
  input.style.overflowY = height > maximum ? "auto" : "hidden";
  input.scrollTop = input.selectionStart === input.value.length ? input.scrollHeight : scrollTop;
}
let messageInputResizeFrame = 0;
function scheduleMessageInputResize() {
  if (messageInputResizeFrame) return;
  messageInputResizeFrame = window.requestAnimationFrame(() => {
    messageInputResizeFrame = 0;
    resizeMessageInput();
  });
}
function updateInputCount() {
  const count = $("message-input").value.length + $("action-input").value.length + replyPrefix().length;
  $("input-count").textContent = `${count} / 2000`;
  $("input-count").hidden = count < 1600;
  $("input-count").classList.toggle("over", count > 2000);
  updateActionDraftIndicator();
  resizeMessageInput();
}
function updateActionDraftIndicator() {
  const drafted = Boolean($("action-input").value.trim());
  $("action-draft-dot").hidden = !drafted;
  $("toggle-action").setAttribute("aria-label", drafted ? "改动作或神态，已经写了一些" : "动作或神态");
}
function renderSelectedSticker() {
  const root = $("selected-sticker"), sticker = state.selectedSticker;
  root.hidden = !sticker || currentThread()?.channel === "in_person";
  if (root.hidden) return;
  void setImage($("selected-sticker-image"), sticker.thumbnail_src || sticker.display_src || sticker.src || "");
  $("selected-sticker-image").alt = sticker.caption || "表情";
  $("selected-sticker-caption").textContent = `点「发送」，把「${sticker.caption || "表情"}」发给她`;
}
function clearSelectedSticker() {
  state.selectedSticker = null;
  renderSelectedSticker();
  $("toggle-sticker").setAttribute("aria-expanded", "false");
  updateInputCount();
}
async function consumeChatStream(response, { characterId, requestId, fallbackChannel, committedReply = null, onCommitted = null, dialogueV2 = false }) {
  if (!response.body) throw new Error("stream_disconnected");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const streamedBlocks = new Map();
  let buffer = "";
  let completed = false;
  let contentBlocks = [];
  let usage = null;
  let returnedChannel = fallbackChannel;
  let pendingSceneState = null;
  let pendingStateEvent = null;
  let movementStatus = null;
  let recoveryAction = "none";
  let expressionState = "neutral";
  let stageMotion = "none";
  let performanceId = "";
  let serverTimings = null;
  let statePersistence = Promise.resolve();
  let statePackage = "";
  let sessionContextPackage = "";
  let sessionMemories = [];
  let voiceProof = "", dialogueLink = "";
  let sceneAction = null;
  let evidenceSources = [];
  const handlePacket = async (packet) => {
    const event = (packet.match(/^event: (.+)$/m) || [])[1];
    const data = (packet.match(/^data: (.+)$/m) || [])[1];
    if (!event || !data) return;
    const payload = JSON.parse(data);
    if (committedReply && event === "progress" && ownsTypingState(characterId, requestId)) {
      const labels = { queued: "正在排队…", preparing: "正在整理这次对话…", retrieving: "正在回想相关的事…", generating: "正在回复…", validating: "正在确认回复…", saving: "正在保存回复…" };
      const timing = replyTiming(requestId);
      if (labels[payload.phase]) {
        if (timing) timing.pendingProgressText = labels[payload.phase];
        if (timing?.feedbackAllowed) setRequestStatus(characterId, labels[payload.phase], requestId);
      }
    }
    if (committedReply && event === "committed_block") {
      if (committedReply.accept(payload)) onCommitted?.();
    }
    if (event === "delta") {
      const blockIndex = Number.isFinite(Number(payload.block_index)) ? Number(payload.block_index) : 0;
      const current = streamedBlocks.get(blockIndex) || { type: payload.block_type || (returnedChannel === "text" ? "message" : "speech"), text: "" };
      if (payload.block_type === "sticker") {
        current.asset_id = plain(payload.asset_id);
        current.assetId = current.asset_id;
        current.caption = plain(payload.caption);
        current.src = plain(payload.src);
        current.displaySrc = plain(payload.display_src);
        current.thumbnailSrc = plain(payload.thumbnail_src);
        current.animated = Boolean(payload.animated);
        current.displayAnimated = Boolean(payload.display_animated ?? payload.animated);
      } else current.text += plain(payload.text);
      if (payload.block_type) current.type = payload.block_type;
      streamedBlocks.set(blockIndex, current);
    }
    if (event === "state") {
      if (dialogueV2) {
        statePackage = plain(payload.state_package);
        pendingSceneState = payload.scene_state || pendingSceneState;
        pendingStateEvent = payload.state_event || pendingStateEvent;
        sessionContextPackage = plain(payload.session_context_package);
        sessionMemories = payload.session_memories || sessionMemories;
        dialogueLink = payload.dialogue_link || dialogueLink;
        voiceProof = plain(payload.voice_proof) || voiceProof;
        sceneAction = payload.scene_action || sceneAction;
        evidenceSources = payload.evidence_sources || evidenceSources;
        return;
      }
      if (ownsTypingState(characterId, requestId)) {
        // Apply the same signed-package ordering gate in memory first.
        const accepted = await saveWorldPackage(payload.state_package, { persist: false });
        if (accepted) {
          pendingSceneState = payload.scene_state || pendingSceneState;
          pendingStateEvent = payload.state_event || pendingStateEvent;
          const token = payload.state_package;
          statePersistence = statePersistence.then(async () => {
            if (state.worldPackage !== token) return;
            const order = statePackageOrder(token);
            await storePut("app_state", { key: "world", statePackage: token, revision: order.revision, scheduleDate: order.scheduleDate });
          }).catch(() => { useMemoryStorage(); });
        }
      }
    }
    if (event === "done") {
      committedReply?.verifyFinal(payload.content_blocks || []);
      completed = true;
      usage = payload.usage || null;
      serverTimings = payload.timings_ms && typeof payload.timings_ms === "object" ? payload.timings_ms : null;
      movementStatus = payload.movement_status && typeof payload.movement_status === "object" ? payload.movement_status : null;
      recoveryAction = plain(payload.recovery_action || "none");
      returnedChannel = payload.communication_channel || returnedChannel;
      expressionState = normalizeExpressionState(payload.expression_state, returnedChannel);
      stageMotion = normalizeStageMotion(payload.stage_motion, returnedChannel);
      performanceId = normalizePerformanceId(payload.performance_id, returnedChannel);
      contentBlocks = normalizeBlocks(payload.content_blocks, returnedChannel);
      if (dialogueV2) {
        // A cached reply may supply the scene only on done. Keep the commitDialogueResult gate.
        if (payload.state_package && (!statePackage || statePackage === payload.state_package)) {
          pendingSceneState = payload.scene_state || pendingSceneState;
          pendingStateEvent = payload.state_event || pendingStateEvent;
        }
        statePackage = plain(payload.state_package) || statePackage;
        sessionContextPackage = plain(payload.session_context_package) || sessionContextPackage;
        sessionMemories = payload.session_memories || sessionMemories;
        dialogueLink = payload.dialogue_link || dialogueLink;
        voiceProof = plain(payload.voice_proof) || voiceProof;
        sceneAction = payload.scene_action || sceneAction;
        evidenceSources = payload.evidence_sources || evidenceSources;
      }
      if (!contentBlocks.length) contentBlocks = normalizeBlocks([...streamedBlocks.values()], returnedChannel);
    }
    if (event === "error") {
      const error = chatError(payload.code || "chat_failed", payload);
      error.partial = Boolean(payload.partial);
      error.terminal = true;
      throw error;
    }
  };
  try {
    while (!completed) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const packets = buffer.split("\n\n");
      buffer = packets.pop() || "";
      for (const packet of packets) {
        await handlePacket(packet);
        if (completed) break;
      }
    }
    if (!completed && buffer.trim()) await handlePacket(buffer);
  } finally {
    // A verified done packet completes the request.
    void reader.cancel().catch(() => {});
    reader.releaseLock();
  }
  if (!completed) throw new Error("stream_disconnected");
  if (!contentBlocks.length) contentBlocks = normalizeBlocks([...streamedBlocks.values()], returnedChannel);
  if (!contentBlocks.length) throw new Error("upstream_invalid_response");
  return { contentBlocks, usage, returnedChannel, pendingSceneState, pendingStateEvent, movementStatus, recoveryAction, expressionState, stageMotion, performanceId, serverTimings, statePersistence, statePackage, sessionContextPackage, sessionMemories, voiceProof, dialogueLink, sceneAction, evidenceSources };
}

function recoverableChatError(error) {
  if (error?.terminal || error?.partial) return false;
  const code = error instanceof Error ? error.message : plain(error);
  if (error instanceof Error && error.retryable === false) return false;
  return error instanceof TypeError || [
    "stream_disconnected",
    "request_in_progress",
    "provider_network_error",
    "provider_timeout",
    "request_timeout",
    "request_failed",
    "generation_queue_full",
    "generation_queue_timeout",
    "subject_generation_busy",
  ].includes(code);
}

function shouldReuseChatRequest(error) {
  const code = error instanceof Error ? error.message : plain(error);
  // Uncertain results still need a receipt even if generation must not be retried.
  if (UNANSWERED.has(code) || ["public_database_unavailable", "subscription_result_unknown", "stream_commit_invalid", "stream_commit_conflict", "stream_commit_sequence", "upstream_invalid_response"].includes(code) || error instanceof SyntaxError) return true;
  if (error instanceof Error && error.retryable === false) return false;
  return error instanceof TypeError || [
    "stream_disconnected",
    "request_in_progress",
    "request_failed",
    "provider_network_error",
    "provider_timeout",
    "request_timeout",
    "request_cancelled",
    "public_database_unavailable",
    "subscription_result_unknown",
    "generation_queue_full",
    "generation_queue_timeout",
    "subject_generation_busy",
  ].includes(code);
}

function compatibleRetrySnapshot(userMessage) {
  const candidate = state.retrySnapshots.get(userMessage.id)
    || (userMessage.requestId && userMessage.requestSnapshot
      ? { requestId: userMessage.requestId, payload: userMessage.requestSnapshot }
      : null);
  if (!candidate?.requestId || !candidate.payload || typeof candidate.payload !== "object") return null;
  const candidateRequestId = plain(candidate.requestId);
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(candidateRequestId)) return null;
  const v2 = candidate.payload.endpoint === "/public/v2/chat/stream" && candidate.payload.envelope?.protocol === DIALOGUE_PROTOCOL;
  const chat = v2 ? candidate.payload.envelope.chat : candidate.payload;
  if (!chat || plain(chat.request_id) !== candidateRequestId) return null;
  if (plain(chat.character_id) !== plain(userMessage.characterId)) return null;
  if (plain(chat.message) !== plain(userMessage.content)) return null;
  if (plain(chat.communication_channel) !== plain(userMessage.communicationChannel)) return null;
  if (plain(chat.movement_location_id) !== plain(userMessage.movementLocationId)) return null;
  if (!plain(chat.provider) || !plain(chat.model)) return null;
  return { requestId: candidateRequestId, payload: structuredClone(chat), endpoint: v2 ? candidate.payload.endpoint : `${apiRoot}/chat/stream`,
    envelope: v2 ? structuredClone(candidate.payload.envelope) : null };
}

// Only the initial dispatch may carry a credential. A receipt uses the
// original UUID, content and context even if the active line has changed.
/** askOnly: fetch an answer that may be waiting, but send nothing that could cost a call. */
async function runChat(thread, userMessage, { stateRecoveryAttempt = 0, askOnly = false, preparedId = "", visit = chatVisit, replacesId = "", picture = null } = {}) {
  const sendStartedAt = performance.now();
  const retrySnapshot = stateRecoveryAttempt ? null : compatibleRetrySnapshot(userMessage);
  if (askOnly && !retrySnapshot) return;
  const requestId = plain(retrySnapshot?.requestId) || preparedId || id();
  const characterId = thread.characterId;
  const requestEpoch = state.historyEpoch;
  const requestSegment = retrySnapshot?.envelope?.segment_id || thread.conversationSegmentId;
  const dialogueV2 = retrySnapshot ? Boolean(retrySnapshot.envelope) : dialogueV2Enabled();
  if (dialogueV2 && !retrySnapshot) userMessage.id = `user:${requestId}`;
  if (dialogueV2) await loadDialogueRecord(characterId);
  while (featureMemoryWrites.has(characterId)) await featureMemoryWrites.get(characterId);
  const buildRequestSnapshot = async () => ({
    request_id: requestId,
    provider: state.provider,
    model: state.model,
    ...subscriptionReasoningPayload(),
    character_id: characterId,
    message: userMessage.content,
    communication_channel: userMessage.communicationChannel,
    content_blocks: wireBlocks(userMessage.contentBlocks),
    recent_history: await requestHistory(thread, userMessage.id),
    history_summary: thread.continuityDecision === "start_today" ? "" : [thread.summary || "", thread.pendingTopics?.length ? `可能想继续的话题：${thread.pendingTopics.join("；")}` : ""].filter(Boolean).join("\n"),
    state_package: state.worldPackage || "",
    continuity_decision: thread.continuityDecision || "",
    local_day_key: thread.localDayKey || localDayKey(),
    ...(userMessage.movementLocationId ? { movement_location_id: userMessage.movementLocationId } : {}),
    ...(userMessage.replyAs === "voice" ? { reply_as: "voice" } : {}),
  });
  let requestSnapshot = retrySnapshot?.payload || await buildRequestSnapshot();
  let boundedRequest;
  let envelope = dialogueV2 ? retrySnapshot?.envelope || { protocol: DIALOGUE_PROTOCOL, chat: requestSnapshot, ...wornLook(characterId),
    session_context_package: dialoguePackage(thread), segment_id: requestSegment,
    memory_candidates: dialogueCandidates(characterId, userMessage.content) } : null;
  try {
    if (dialogueV2 && !retrySnapshot) envelope = { ...envelope, ...fitDialogueContext(envelope) };
    if (retrySnapshot) {
      boundedRequest = { ...requestSnapshot };
      delete boundedRequest.credential;
      if (jsonBodyBytes(envelope ? { ...envelope, chat: boundedRequest } : boundedRequest) > PUBLIC_REQUEST_LIMIT_BYTES)
        throw new Error("request_too_large");
    } else boundedRequest = fitPublicRequestPayload(
      { ...requestSnapshot, credential: state.credential },
      {
        arrays: [{ key: "recent_history", minimum: 0 }],
        texts: ["history_summary"],
        targetBytes: retrySnapshot ? PUBLIC_REQUEST_LIMIT_BYTES : PUBLIC_REQUEST_TARGET_BYTES - (dialogueV2 ? jsonBodyBytes({ ...envelope, chat: {} }) : 0),
      },
    );
  } catch (error) {
    if (!retrySnapshot) state.retrySnapshots.delete(userMessage.id);
    userMessage.requestId = requestId;
    if (!retrySnapshot) userMessage.requestSnapshot = null;
    userMessage.status = "failed";
    userMessage.errorCode = error instanceof Error ? error.message : "request_too_large";
    userMessage.errorStage = "content_validation";
    state.latest.set(characterId, { requestId, errorCode: userMessage.errorCode, errorStage: userMessage.errorStage });
    await dbPutThread(thread, { replacesId });
    if (state.selected === characterId) {
      renderAll();
      setRequestStatus(characterId, displayError(error));
    }
    updateComposerAvailability();
    return;
  }
  requestSnapshot = { ...boundedRequest };
  delete requestSnapshot.credential;
  if (envelope) envelope = { ...envelope, chat: structuredClone(requestSnapshot) };
  const storedSnapshot = envelope ? { endpoint: "/public/v2/chat/stream", envelope: structuredClone(envelope) } : requestSnapshot;
  const requestBody = JSON.stringify(envelope ? { ...envelope, chat: boundedRequest } : boundedRequest);
  const receiptBody = () => JSON.stringify(envelope || requestSnapshot);
  const requestEndpoint = retrySnapshot?.endpoint || (dialogueV2 ? "/public/v2/chat/stream" : `${apiRoot}/chat/stream`);
  // Optional, isolated analytics signal: identifiers only; never inspect…
  try {
    window.snowStatisticsRequest?.(requestId);
  } catch { /* Analytics must not affect chat submission. */ }
  const ownsRequest = () => ownsTypingState(characterId, requestId) && thread.historyEpoch === state.historyEpoch
    && state.historyEpoch === requestEpoch && thread.conversationSegmentId === requestSegment && state.writerOwned;
  const ownsVisibleRequest = () => ownsRequest() && state.selected === characterId;
  flushCommunicatorPresentation(characterId, { render: false });
  cancelPresentationQueue(characterId);
  state.chatRequestByCharacter.get(characterId)?.controller.abort();
  const requestController = new AbortController();
  let requestTimedOut = false;
  const requestTimeout = window.setTimeout(() => {
    requestTimedOut = true;
    requestController.abort();
  }, CHAT_STREAM_TIMEOUT_MS);
  state.chatRequestByCharacter.set(characterId, { requestId, controller: requestController });
  userMessage.requestId = requestId;
  userMessage.conversationSegmentId = requestSegment;
  userMessage.status = "pending";
  userMessage.errorCode = "";
  userMessage.errorStage = "";
  if (state.selected === characterId) renderAll();
  setTypingState({ characterId, requestId, channel: userMessage.communicationChannel, phase: "waiting", visit });
  setRequestStatus(characterId, "", requestId);
  const latencyV2 = featureEnabled("chat_latency_v2");
  const communicatorPaced = latencyV2 && userMessage.communicationChannel === "text";
  const streamV2 = featureEnabled("verified_block_stream") || featureEnabled("verified_block_replay");
  const metrics = { sentAt: sendStartedAt, bodyReceivedAt: 0, firstPaintAt: 0, naturalWaitMs: 0, presented: false, transport: streamV2 ? "verified_blocks" : "complete_reply", segmentSpent: 0, lastBodyPaintAt: 0 };
  const publicProvider = ["openai", "deepseek", "dashscope", "zhipu", "moonshot"].includes(state.provider) ? state.provider : "other";
  metrics.provider = publicProvider;
  metrics.modelProfile = publicProvider !== "other" && Array.isArray(state.config?.model_profiles?.[publicProvider]) && state.config.model_profiles[publicProvider].includes(state.model) ? state.model : "other";
  metrics.channel = userMessage.communicationChannel;
  metrics.voice = userMessage.replyAs === "voice";
  metrics.characterId = characterId;
  metrics.recovery = Boolean(retrySnapshot);
  const historyLength = requestSnapshot.recent_history?.length || 0;
  metrics.historyBand = historyLength > 16 ? "long" : historyLength > 8 ? "medium" : "short";
  state.replyTimingByRequest.set(requestId, metrics);
  while (state.replyTimingByRequest.size > 50) state.replyTimingByRequest.delete(state.replyTimingByRequest.keys().next().value);
  const committedReply = streamV2 ? new CommittedReply(requestId, characterId) : null;
  const prior = thread.messages.find(m => m.role === "assistant" && m.requestId === requestId && m.source === "chat");
  const received = prior?.status === "sent" && !prior.partial;
  let provisionalReply = received || prior?.committedBlocks?.length ? prior : null;
  for (const event of provisionalReply?.committedBlocks || []) committedReply?.accept(event);
  if (provisionalReply && committedReply?.blocks.length) {
    metrics.replayedCount = Math.min(provisionalReply.contentBlocks.length, committedReply.blocks.length);
    // A manual recovery keeps its already delivered prefix on screen even if replay…
    state.streamingPresentationByCharacter.set(characterId, { requestId, receivedCount: committedReply.blocks.length,
      visibleCount: Math.min(provisionalReply.contentBlocks.length, committedReply.blocks.length) });
  }
  let commitDisplay = Promise.resolve();
  let commitPersistence = Promise.resolve();
  const commitPresentationController = new AbortController();
  const materializeCommitted = (count = committedReply?.blocks.length) => {
    if (!committedReply?.blocks.length) return;
    const record = normalizeMessage({ id: provisionalReply?.id || `reply:${requestId}`, characterId, role: "assistant", contentBlocks: committedReply.blocks.slice(0, count),
      committedBlocks: committedReply.snapshot.slice(0, count), communicationChannel: userMessage.communicationChannel, createdAt: provisionalReply?.createdAt || Date.now(),
      requestId, status: "pending", conversationSegmentId: requestSegment });
    if (provisionalReply) Object.assign(provisionalReply, record);
    else { provisionalReply = record; thread.messages.push(record); thread.messageCount = Number(thread.messageCount || 0) + 1; }
    metrics.messageId = record.id;
    const streaming = state.streamingPresentationByCharacter.get(characterId);
    if (!communicatorPaced && streaming?.requestId === requestId) streaming.visibleCount = count;
    if (!communicatorPaced && ownsVisibleRequest()) { updateTypingPhase(characterId, requestId, "streaming"); renderAll(); }
  };
  const onCommitted = () => {
    if (received) return; // A cloud-delivered final row must not regress to a streaming prefix.
    if (!metrics.bodyReceivedAt) metrics.bodyReceivedAt = performance.now();
    const count = committedReply.blocks.length;
    const streaming = state.streamingPresentationByCharacter.get(characterId) || { requestId, visibleCount: 0 };
    streaming.receivedCount = count;
    state.streamingPresentationByCharacter.set(characterId, streaming);
    if (communicatorPaced) {
      // Receipt and storage never wait for the cosmetic delivery cursor.
      materializeCommitted();
      const queue = enqueueCommunicatorReply(characterId, requestId, provisionalReply, { start: false });
      commitPersistence = commitPersistence.then(() => dbPutThread(thread));
      void commitPersistence.then(() => driveCommunicatorReply(queue)).catch(() => {
        flushCommunicatorPresentation(characterId);
      });
      return;
    }
    syncFastForward();
    commitDisplay = commitDisplay.then(async () => {
      if (latencyV2) await waitForNaturalReply(requestId, commitPresentationController.signal);
      if (latencyV2 && metrics.lastBodyPaintAt && !metrics.skip) {
        const budget = segmentWait(committedReply.blocks[count - 2]?.text.length || 0, metrics.segmentSpent, quietPresentation());
        const began = performance.now();
        const remaining = Math.max(0, budget - (began - metrics.lastBodyPaintAt));
        while (!metrics.skip && !quietPresentation() && performance.now() - began < remaining) {
          await abortableDelay(Math.min(32, remaining - (performance.now() - began)), commitPresentationController.signal);
        }
        metrics.segmentSpent += remaining;
        metrics.naturalWaitMs += performance.now() - began;
      }
      if (!ownsRequest()) return;
      materializeCommitted(count);
      metrics.lastBodyPaintAt = performance.now();
      await dbPutThread(thread);
    });
    // Transport reads continue while a short presentation pause or disk write…
    void commitDisplay.catch(() => {});
  };
  const timing = { shownAt: 0 };
  const feedbackController = new AbortController();
  const typingGate = (async () => {
    try {
      if (!quietPresentation()) await abortableDelay(requestDelay(requestId, "initial", latencyV2 ? 500 : 1800, latencyV2 ? 750 : 2600), feedbackController.signal);
    } catch (error) {
      if (error?.name === "AbortError") return;
      throw error;
    }
    if (!ownsRequest() || metrics.presented || (typingStateFor(characterId)?.networkDone && !communicatorPaced)) return;
    metrics.feedbackAllowed = true;
    timing.shownAt = performance.now();
    updateTypingPhase(characterId, requestId, "typing");
    if (metrics.pendingProgressText) setRequestStatus(characterId, metrics.pendingProgressText, requestId);
  })();
  userMessage.requestSnapshot = structuredClone(storedSnapshot);
  state.retrySnapshots.set(userMessage.id, { requestId, payload: structuredClone(storedSnapshot) });
  const userPersistence = dbPutThread(thread, { replacesId });
  let terminalResult = null;
  let confirmedAssistant = null;
  try {
    let result = null;
    let lastError = null;
    const backoffs = requestSnapshot.provider === SUBSCRIPTION_PROVIDER ? [0] : [0, 1000, 2000, 4000];
    if (!retrySnapshot && navigator.onLine === false) throw new Error("chat_offline");
    let mayExist = Boolean(retrySnapshot);
    for (let attempt = 0; attempt < backoffs.length; attempt += 1) {
      if (attempt > 0) {
        if (!recoverableChatError(lastError) || requestController.signal.aborted) throw lastError;
        if (communicatorPaced) {
          metrics.recovery = true;
          if (!hasActivities()) flushCommunicatorPresentation(characterId);
        }
        // Transport recovery is actionable immediately, even while the normal typing…
        updateTypingPhase(characterId, requestId, "recovering");
        setRequestStatus(characterId, `连接中断，正在恢复（${attempt}/3）……`, requestId);
        const retryAfterMs = Number(lastError?.retryAfterSeconds || 0) * 1000;
        await abortableDelay(Math.max(backoffs[attempt], retryAfterMs), requestController.signal);
      }
      try {
        // A receipt read always uses the original JSON endpoint, without a file.
        const photo = !mayExist && picture ? picture.packet(dialogueV2 ? "v2" : "v1", requestBody) : null;
        if (!mayExist && userMessage.imageAttached && !photo) throw Error("image_pick_required");
        const response = await fetch(photo?.endpoint || requestEndpoint, { method: "POST", credentials: "same-origin",
          ...(photo && {redirect:"error"}), headers: { "Content-Type": "application/json",
            ...(!mayExist ? conversationHeaders(characterId) : {}), ...(streamV2 ? { "X-Snow-Stream-Version": "2" } : {}),
            ...(mayExist ? { "X-Snow-Recovery-Only": "1" } : {}), ...photo?.headers },
          signal: requestController.signal, body: mayExist ? receiptBody() : photo?.body || requestBody });
        if (!response.ok) {
          const payload = await response.json().catch(() => ({}));
          const detail = payload?.detail && typeof payload.detail === "object" ? payload.detail : {};
          if (photo) picture.rejected(detail);
          const serverCode = plain(detail.code);
          const fallbackCode = [502, 503, 504].includes(response.status) ? "provider_network_error" : "chat_failed";
          const error = chatError(serverCode || fallbackCode, detail, response.status);
          if (!error.retryAfterSeconds) {
            const headerRetryAfter = Number(response.headers.get("Retry-After"));
            if (Number.isFinite(headerRetryAfter) && headerRetryAfter > 0) {
              error.retryAfterSeconds = Math.min(300, Math.floor(headerRetryAfter));
            }
          }
          throw error;
        }
        result = await consumeChatStream(response, { characterId, requestId, fallbackChannel: userMessage.communicationChannel, committedReply, onCommitted, dialogueV2 });
        break;
      } catch (error) {
        lastError = error;
        // A missing receipt is not proof that the provider never ran.
        mayExist = true;
        if (attempt === backoffs.length - 1 || !recoverableChatError(error)) throw error;
      }
    }
    if (!result) throw lastError || new Error("stream_disconnected");
    terminalResult = result;
    if (!retrySnapshot && !result.idempotentReplay && state.credential === boundedRequest.credential &&
        state.provider === requestSnapshot.provider && state.model === requestSnapshot.model) state.lineAnswered = true;
    // A confirmed terminal reply is a completed business action.
    window.clearTimeout(requestTimeout);
    const activeRequest = state.chatRequestByCharacter.get(characterId);
    if (activeRequest?.requestId === requestId) activeRequest.completed = true;
    await result.statePersistence;
    await commitPersistence;
    commitPresentationController.abort();
    metrics.serverTimings = result.serverTimings;
    if (!metrics.bodyReceivedAt) metrics.bodyReceivedAt = performance.now();
    await commitDisplay.catch(() => {});
    if (result.returnedChannel === "in_person" && ownsVisibleRequest()) {
      void warmCharacterStage(characterById(characterId), result.expressionState, result.performanceId, requestController.signal);
    }
    await userPersistence;
    if (!latencyV2) await typingGate;
    if (!latencyV2 && timing.shownAt && !reducedMotion()) {
      const visibleFor = performance.now() - timing.shownAt;
      if (visibleFor < 1200) await abortableDelay(1200 - visibleFor, requestController.signal);
    }
    userMessage.status = "sent";
    const completedReply = normalizeMessage({ voiceProof: result.voiceProof, replyAs: userMessage.replyAs, id: provisionalReply?.id || (dialogueV2 ? `reply:${requestId}` : id()), characterId, role: "assistant", contentBlocks: result.contentBlocks, committedBlocks: committedReply?.snapshot || [], communicationChannel: dialogueV2 ? userMessage.communicationChannel : result.returnedChannel, expressionState: result.expressionState, stageMotion: result.stageMotion, performanceId: result.performanceId, createdAt: provisionalReply?.createdAt || Date.now(), requestId, conversationSegmentId: requestSegment, usage: { ...(result.usage || {}), model: result.usage?.model || requestSnapshot.model }, movementStatus: result.movementStatus });
    const assistantMessage = provisionalReply || completedReply;
    if (result.dialogueLink) completedReply.dialogueLink = result.dialogueLink;
    completedReply.evidenceSources = normalizeMessage({ evidenceSources: result.evidenceSources }).evidenceSources;
    confirmedAssistant = assistantMessage;
    metrics.messageId = assistantMessage.id;
    const receivedPresentationCount = communicatorPaced
      ? presentationFor(characterId)?.visibleCount || 0
      : state.streamingPresentationByCharacter.get(characterId)?.visibleCount || 0;
    if (latencyV2 && !receivedPresentationCount) state.readyReplyIds.add(assistantMessage.id);
    if (provisionalReply) Object.assign(provisionalReply, completedReply);
    else { thread.messages.push(assistantMessage); thread.messageCount = Number(thread.messageCount || 0) + 1; }
    if (!received) { freshReply(assistantMessage); thread.turnCount += 1; }
    if (!dialogueV2 || requestSegment === thread.conversationSegmentId) thread.continuityDecision = "";
    thread.lastActiveAt = Date.now();
    if (ownsRequest() || !typingStateFor(characterId)) state.latest.set(characterId, { requestId, errorCode: "", errorStage: "", usage: result.usage });
    state.retrySnapshots.delete(userMessage.id);
    userMessage.requestSnapshot = null;
    if (dialogueV2) {
      result.sceneAccepted = await commitDialogueResult(thread, result, ownsRequest, requestId);
      if (!result.sceneAccepted) await dbPutThread(thread);
    }
    else await dbPutThread(thread);
    if (!received && !retrySnapshot && !result.idempotentReplay && userMessage.replyAs === "voice" &&
        ownsRequest() && assistantMessage.communicationChannel === "text") window.projectSnowVoice?.arrived(assistantMessage);
    if (dialogueV2 && result.sceneAccepted && result.returnedChannel !== thread.channel && ownsRequest()) await setChannel(result.returnedChannel, true, thread);
    if (latencyV2) {
      const pending = typingStateFor(characterId);
      if (pending?.requestId === requestId) pending.networkDone = true;
      void deliverCompletedReply(characterId, requestId, assistantMessage, receivedPresentationCount);
    } else {
      updateTypingPhase(characterId, requestId, "presenting");
      await presentAssistantTurn(characterId, requestId, assistantMessage);
    }
    if (ownsRequest() && result.pendingSceneState && (!dialogueV2 || result.sceneAccepted)) {
      state.sceneByCharacter.set(characterId, result.pendingSceneState);
      if (ownsVisibleRequest()) {
        state.scene = result.pendingSceneState;
        renderScene();
        if (result.pendingStateEvent?.event_type === "joint_movement") {
          setRequestStatus(characterId, "", requestId);
          const notice = () => showJointMovementNotice({ characterId, requestId, locationName: result.pendingSceneState.character_location || "新的地点" });
          if (scenery?.waiting()) state.snowVeilAfter = notice;
          else notice();
        }
      }
    }
    if (ownsRequest()) {
      if (result.movementStatus?.status === "state_unchanged") {
        setRequestStatus(characterId, "话说完了，地点没有更新。", requestId, result.recoveryAction === "refresh_scene" ? "refresh_scene" : "");
      } else if (result.pendingStateEvent?.event_type !== "joint_movement") {
        setRequestStatus(characterId, "", requestId);
      }
      if (!latencyV2) clearTypingState(characterId, requestId);
    }
    scheduleAutoSummary(thread, result.usage);
    completeReplyTiming(metrics, "success");
    renderCharacters();
  } catch (caught) {
    commitPresentationController.abort();
    await commitPersistence.catch(() => {});
    await commitDisplay.catch(() => {});
    await userPersistence.catch(() => {});
    if (terminalResult) {
      // UI or storage faults after a verified terminal reply cannot downgrade the…
      userMessage.status = "sent";
      userMessage.errorCode = "";
      userMessage.errorStage = "";
      userMessage.requestSnapshot = null;
      state.retrySnapshots.delete(userMessage.id);
      if (!confirmedAssistant) {
        confirmedAssistant = normalizeMessage({ id: provisionalReply?.id || (dialogueV2 ? `reply:${requestId}` : id()), characterId, role: "assistant", replyAs: userMessage.replyAs, contentBlocks: terminalResult.contentBlocks,
          committedBlocks: committedReply?.snapshot || [], communicationChannel: dialogueV2 ? userMessage.communicationChannel : terminalResult.returnedChannel, requestId,
          expressionState: terminalResult.expressionState, stageMotion: terminalResult.stageMotion, performanceId: terminalResult.performanceId, movementStatus: terminalResult.movementStatus,
          conversationSegmentId: requestSegment, createdAt: provisionalReply?.createdAt || Date.now(), usage: { ...terminalResult.usage, model: terminalResult.usage?.model || requestSnapshot.model } });
        if (provisionalReply) Object.assign(provisionalReply, confirmedAssistant);
        else { thread.messages.push(confirmedAssistant); thread.messageCount = Number(thread.messageCount || 0) + 1; }
        if (!received) { freshReply(provisionalReply || confirmedAssistant); thread.turnCount += 1; }
        if (!dialogueV2 || requestSegment === thread.conversationSegmentId) thread.continuityDecision = "";
        thread.lastActiveAt = Date.now();
      }
      confirmedAssistant.evidenceSources = normalizeMessage({ evidenceSources: terminalResult.evidenceSources }).evidenceSources;
      if (terminalResult.voiceProof) confirmedAssistant.voiceProof = terminalResult.voiceProof;
      cancelPresentationQueue(characterId, requestId, { render: false });
      state.readyReplyIds.delete(confirmedAssistant.id);
      state.latest.set(characterId, { requestId, errorCode: "", errorStage: "", usage: terminalResult.usage });
      await dbPutThread(thread).catch(() => {});
      completeReplyTiming(metrics, "success");
      if (ownsRequest()) setRequestStatus(characterId, "说完了，先留着收到的部分。", requestId);
      if (state.selected === characterId) showBanner("回复收到了，重新打开就能看到。");
      return;
    }
    const error = caught?.name === "AbortError" ? new Error(requestTimedOut ? "provider_timeout" : "request_cancelled") : caught;
    const contextRetired = dialogueV2 && await retireRejectedDialogueContext(error, thread, envelope, ownsRequest);
    if (!userMessage.imageAttached && !retrySnapshot && !askOnly && !dialogueV2 && !latencyV2 && !committedReply?.blocks.length && requestSnapshot.provider !== SUBSCRIPTION_PROVIDER && stateRecoveryAttempt < 1 && statePackageRecoveryError(error) && !requestController.signal.aborted) {
      cancelPresentationQueue(characterId, requestId);
      state.retrySnapshots.delete(userMessage.id);
      await clearPersistedWorldPackage();
      if (characterId === state.selected) renderScene();
      return await runChat(thread, userMessage, { stateRecoveryAttempt: stateRecoveryAttempt + 1, visit });
    }
    if (!committedReply?.blocks.length && !askOnly && !shouldReuseChatRequest(error) &&
        (error.message === "chat_offline" || contextRetired || (!error.usage && error.httpStatus >= 400 &&
          error.httpStatus < 500 && ![408, 409, 410].includes(error.httpStatus)))) {
      state.retrySnapshots.delete(userMessage.id);
      userMessage.requestSnapshot = null;
    }
    // Expose confirmed content before cancellation renders with the streaming cursor…
    if (communicatorPaced && committedReply?.blocks.length) {
      const streaming = state.streamingPresentationByCharacter.get(characterId);
      if (streaming?.requestId === requestId) {
        streaming.visibleCount = committedReply.blocks.length;
      }
    }
    cancelPresentationQueue(characterId, requestId);
    if (!received && committedReply?.blocks.length) {
      materializeCommitted();
      provisionalReply.partial = true;
      provisionalReply.status = "failed";
      provisionalReply.errorCode = error.message || "stream_disconnected";
    }
    userMessage.status = "failed";
    userMessage.errorCode = error instanceof Error ? error.message : "chat_failed";
    if (requestSnapshot.provider === SUBSCRIPTION_PROVIDER && ["subscription_not_connected", "subscription_disconnected", "credential_invalid"].includes(userMessage.errorCode)) {
      forgetSubscription("disconnected", "subscription_not_connected");
    }
    // Another device may have opened a new line in the meantime, or cut this one.
    if (userMessage.errorCode === "line_expired") void loadAccount();
    userMessage.errorStage = normalizedErrorStage(error instanceof Error ? error.errorStage : "") || _errorStageForClientCode(userMessage.errorCode);
    if (ownsRequest() || !typingStateFor(characterId)) state.latest.set(characterId, { requestId, errorCode: userMessage.errorCode, errorStage: userMessage.errorStage });
    const failedUsage = await operationReceipt(characterId, requestId, userMessage.createdAt, "chat_failure", error.usage);
    await dbPutThread(thread, {appState:failedUsage ? [failedUsage] : []});
    if (ownsVisibleRequest()) renderAll();
    if (ownsRequest()) {
      setRequestStatus(characterId, provisionalReply?.partial ? "没说完，先留着收到的部分。可以再取一次。" : displayError(error), requestId, contextRetired ? "refresh_scene" : "");
      clearTypingState(characterId, requestId);
    }
    completeReplyTiming(metrics, provisionalReply?.partial ? "partial" : "failed");
  } finally {
    window.clearTimeout(requestTimeout);
    requestController.abort();
    if (state.chatRequestByCharacter.get(characterId)?.requestId === requestId) state.chatRequestByCharacter.delete(characterId);
    if (state.streamingPresentationByCharacter.get(characterId)?.requestId === requestId) state.streamingPresentationByCharacter.delete(characterId);
    const stillPresenting = state.completedPresentationByCharacter.get(characterId)?.requestId === requestId
      || (presentationFor(characterId)?.kind === "communicator" && presentationFor(characterId)?.requestId === requestId);
    if (!stillPresenting) clearTypingState(characterId, requestId);
    if (!stillPresenting) feedbackController.abort();
    updateComposerAvailability();
    void flushDeferredPresenceRefresh();
  }
}
async function submitUserBlocks(blocks, { clearComposer = false, onAccepted = null, movementLocationId = "", replyAs = "", preparedId = "", replaceFailed = null, attachment = null } = {}) {
  if (!state.selected || !state.writerOwned || globalRequestBusy()) return false;
  cancelBackgroundSummaries();
  const total = renderBlocksText(blocks).length;
  if (!blocks.length) return false;
  if (total > 2000) {
    showBanner("一次最多 2000 字，动作也算在内。");
    return false;
  }
  if (!attachment && !replaceFailed && sceneActionsV2Enabled() && !movementLocationId && blocks.length === 1 && blocks[0].type === "message"
    && isPureRendezvousJoin(renderBlocksText(blocks)) && signedPendingRendezvous().value) {
    const original = { message: $("message-input").value, action: $("action-input").value };
    const success = await arriveSceneAction(renderBlocksText(blocks));
    if (success && clearComposer) {
      if ($("message-input").value === original.message) $("message-input").value = "";
      if ($("action-input").value === original.action) $("action-input").value = "";
      await saveDraftNow(); updateInputCount();
    }
    return success;
  }
  if (!configured()) {
    void openConnect();
    return false;
  }
  const visit = chatVisit, owner = state.composerDraftKey, original = [$("message-input").value, $("action-input").value];
  const thread = await dbGetThread(state.selected);
  if (!(await ensureContinuityDecision(thread)) || owner !== state.composerDraftKey || thread.characterId !== state.selected || globalRequestBusy()) return false;
  const picture = attachment ? await attachment.approve() : null;
  if (attachment && (!picture || !picture.valid() || !attachment.present() || globalRequestBusy() ||
      !state.writerOwned || thread !== currentThread() || owner !== state.composerDraftKey ||
      original[0] !== $("message-input").value || original[1] !== $("action-input").value)) return false;
  const userMessage = normalizeMessage({ id: id(), characterId: thread.characterId, role: "user", imageAttached:!!picture, contentBlocks: blocks, communicationChannel: thread.channel, createdAt: Date.now(), status: "pending", conversationSegmentId: thread.conversationSegmentId, movementLocationId });
  if (replyAs === "voice" && thread.channel === "text") userMessage.replyAs = "voice";
  // Wait for the continuity choice. Remove the failed row only in the
  // transaction that stores its replacement, never before the user agrees.
  if (replaceFailed) {
    if (!state.writerOwned || !configured() || state.changingAccount || navigator.onLine === false ||
        replaceFailed.status !== "failed" || !thread.messages.includes(replaceFailed) || thread !== currentThread()) return false;
    thread.messages.splice(thread.messages.indexOf(replaceFailed), 1);
    state.retrySnapshots.delete(replaceFailed.id);
  } else thread.messageCount = Number(thread.messageCount || 0) + 1;
  thread.messages.push(userMessage);
  onAccepted?.();
  if (clearComposer && !composingFields.size && $("message-input").value === original[0] && $("action-input").value === original[1]) emptyComposer(thread);
  await runChat(thread, userMessage, { preparedId, visit, picture, replacesId: replaceFailed?.id || "" });
  return userMessage.status === "sent";
}
// 只改变下一条回复的形式。录音和权限不属于这个开关。
function voiceAskOffered() {
  return currentThread()?.channel === "text" && !groupsRuntime?.visible && Boolean(window.projectSnowVoice?.offered?.(state.selected));
}
function syncVoiceAsk() {
  const button = $("toggle-voice-ask"), offered = voiceAskOffered();
  if (!offered || state.voiceAsk !== state.selected) state.voiceAsk = "";
  button.hidden = !offered;
  button.disabled = !offered || globalRequestBusy() || !state.writerOwned;
  button.setAttribute("aria-pressed", String(Boolean(state.voiceAsk)));
  button.title = state.voiceAsk ? "下条用语音回复，点击取消" : "下条用语音回复";
  // Keep each two-character word intact even if WebView scales the glyphs
  // independently of CSS lengths. Compact photo tools stack these two words.
  const label = button.querySelector("span"), words = state.voiceAsk ? ["已选", "语音"] : ["语音", "回复"];
  if (!label.childElementCount || label.textContent !== words.join("")) {
    label.replaceChildren(...words.map(word => Object.assign(document.createElement("span"), { textContent: word })));
  }
  button.setAttribute("aria-label", button.title);
}
function wantsVoice(blocks) {
  if (currentThread()?.channel !== "text" || groupsRuntime?.visible || !window.projectSnowVoice?.supports?.(state.selected)) return false;
  return state.voiceAsk === state.selected || blocks.some(block => block.type === "message" && window.projectSnowVoice.asks(block.text));
}
// Keep failed message text for retry.
function emptyComposer(thread) {
  $("message-input").value = $("action-input").value = "";
  state.selectedSticker = null;
  state.actionComposerOpen = false;
  for (const field of ["message", "action"]) state.drafts.set(draftKey(thread.characterId, thread.channel, field), "");
  void persistDrafts();
  updateInputCount();
  updateComposerAvailability();
}
async function sendMessage(event) {
  event.preventDefault();
  if (composingFields.size || singlePhoto?.busy()) return;
  const attachment = singlePhoto?.present() ? singlePhoto : null;
  const blocks = inputBlocks(), replyAs = wantsVoice(blocks) ? "voice" : "";
  if (attachment && !blocks.length) blocks.push({type:currentThread()?.channel === "in_person" ? "speech" : "message", text:"[图片]"});
  const owner = draftKey(), quoted = replyDraft();
  if (quoted && blocks.length) {
    if (blocks[0].type === "message") blocks[0].text = replyPrefix() + blocks[0].text;
    else blocks.unshift({ type: "message", text: replyPrefix().trim() });
  }
  // Unlock audio in the gesture. A delivered voice message still waits for a tap.
  if (replyAs || currentThread()?.channel === "in_person") window.projectSnowVoice?.prime();
  const sent = submitUserBlocks(blocks, { clearComposer: true, replyAs, attachment, onAccepted: () => {
    attachment?.reset();
    if (quoted && quoted === state.replyDrafts.get(owner)) { state.replyDrafts.delete(owner); renderReplyDraft(); }
    state.voiceAsk = "";
    syncVoiceAsk();
  } });
  await sent;
}
async function retryMessage(messageId, { thread = currentThread(), askOnly = false } = {}) {
  if (globalRequestBusy() || !state.writerOwned || state.changingAccount) return;
  const message = thread?.messages.find(item => item.id === messageId && item.role === "user");
  if (!message || message.status !== "failed") return;
  if (message.errorCode !== "request_result_unavailable" && message.errorCode !== "chat_offline" &&
      compatibleRetrySnapshot(message)) return runChat(thread, message, { askOnly: true });
  if (askOnly) return;
  if (message.imageAttached) {
    if (thread !== currentThread() || message.communicationChannel !== thread.channel || !singlePhoto) return showBanner(errorMessages.image_pick_required);
    if (inputBlocks().length || singlePhoto.present()) return showBanner("已保留当前草稿，请手动选图后发送。");
    for (const block of message.contentBlocks) {
      if (block.type === "action") { state.actionComposerOpen = true; $("action-input").value = block.text; }
      else if (["message","speech"].includes(block.type) && block.text !== "[图片]") $("message-input").value = block.text;
    }
    updateInputCount(); updateComposerAvailability();
    return singlePhoto.open();
  }
  if (navigator.onLine === false) return toast("还没有联网。连上网络后再试。");
  if (!configured()) return openConnect();
  if (message.errorCode === "request_result_unavailable" || message.errorCode === "chat_offline" || message.requestSnapshot) {
    if (message.errorCode !== "chat_offline" && !await ask({
      title: "作为新消息再发一次？", note: "没有查到原来的结果。上一次可能已计费，重新发送会再次调用当前模型。", action: "确认再发"
    })) return;
    if (globalRequestBusy() || !state.writerOwned || state.changingAccount || thread !== currentThread() ||
        !thread.messages.includes(message) || message.status !== "failed" || !configured()) return;
  }
  return submitUserBlocks(message.contentBlocks, { movementLocationId: message.movementLocationId,
    replyAs: message.replyAs, replaceFailed: message });
}
/** She may have answered while the page was closed. Asking for that answer costs nothing. */
async function fetchWaitingAnswer() {
  const message = interruptedRequests.splice(0).at(-1);
  if (!message) return;
  for (let turn = 0; globalRequestBusy() && turn < 100; turn += 1) await delay(150);
  await retryMessage(message.id, { thread: state.threads.get(message.characterId), askOnly: true });
}
function successfulChatMessages(thread) {
  return (thread.messages || []).filter((message) => message.conversationSegmentId === thread.conversationSegmentId && message.role === "assistant" && message.status === "sent" && !["presence_arrival", "scene_action"].includes(message.source));
}
function remainingProviderCallBudget(usage) {
  const used = Number(usage?.provider_calls);
  if (!Number.isInteger(used) || used < 0) return 0;
  const configuredLimit = Number(state.config?.max_provider_calls_per_action);
  const limit = Number.isInteger(configuredLimit) && configuredLimit > 0
    ? Math.min(2, configuredLimit)
    : 2;
  return Math.max(0, limit - used);
}
function scheduleAutoSummary(thread, chatUsage = null) {
  if (state.provider === SUBSCRIPTION_PROVIDER || !state.autoSummaryEnabled || !configured()) return;
  // A summary is another provider operation belonging to the current user action.
  if (remainingProviderCallBudget(chatUsage) < 1) return;
  const successful = successfulChatMessages(thread);
  if (successful.length < 12 || successful.length < thread.summarizedThroughTurnCount + 12) return;
  const checkpoint = successful[successful.length - 1];
  if (!checkpoint) return;
  if (!thread.summaryRequestId) {
    thread.summaryRequestId = id();
    thread.summaryCheckpointMessageId = checkpoint.id;
  }
  if (state.summaryInFlight.has(thread.characterId)) return;
  void dbPutThread(thread).then(() => runAutoSummary(thread));
}
function cancelBackgroundSummaries() {
  for (const controller of state.summaryControllers.values()) controller.abort();
  for (const thread of state.threads.values()) {
    // A provider may have accepted an interrupted request.
    if (thread.summaryRequestId) {
      thread.summaryRequestId = "";
      void dbPutThread(thread);
    }
  }
  state.summaryControllers.clear();
  state.summaryInFlight.clear();
}
async function runAutoSummary(thread) {
  if (state.provider === SUBSCRIPTION_PROVIDER || !thread.summaryRequestId || !state.autoSummaryEnabled || !configured() || state.summaryInFlight.has(thread.characterId) || historyOrBackgroundBusy()) return;
  state.summaryInFlight.add(thread.characterId);
  const controller = new AbortController();
  state.summaryControllers.set(thread.characterId, controller);
  updateComposerAvailability();
  const requestId = thread.summaryRequestId;
  const checkpointId = thread.summaryCheckpointMessageId, summaryModel = state.model, summaryStartedAt = Date.now();
  const epoch = state.historyEpoch;
  let dispatched = false;
  try {
    const turns = thread.messages.filter((message) => message.conversationSegmentId === thread.conversationSegmentId && message.status === "sent").slice(-24).map((message) => ({
      role: message.role,
      communication_channel: message.communicationChannel,
      content_blocks: wireBlocks(message.contentBlocks),
    }));
    const requestPayload = fitPublicRequestPayload(
      { request_id: requestId, provider: state.provider, credential: state.credential, model: state.model, ...subscriptionReasoningPayload(), character_id: thread.characterId, turns, previous_summary: thread.summary || "" },
      { arrays: [{ key: "turns", minimum: 2 }], texts: ["previous_summary"] },
    );
    dispatched = true;
    const payload = await api("/chat/summarize", { method: "POST", signal: controller.signal, timeoutMs: 20000, body: JSON.stringify(requestPayload) });
    if (controller.signal.aborted || epoch !== state.historyEpoch || thread.summaryRequestId !== requestId) return;
    const checkpoint = thread.messages.find(message => message.id === checkpointId);
    if (checkpoint) checkpoint.extraUsage = [...(checkpoint.extraUsage || []).filter(part => (part.requestId || part.request_id) !== requestId),
      { ...payload.usage, kind: "summary", requestId, provider_calls: payload.usage && Object.hasOwn(payload.usage, "provider_calls") ? payload.usage.provider_calls : 1, model: summaryModel }];
    thread.summary = payload.summary || thread.summary;
    thread.pendingTopics = Array.isArray(payload.pending_topics)
      ? payload.pending_topics.map(plain).filter(Boolean).slice(0, 12)
      : thread.pendingTopics;
    thread.summarizedThroughMessageId = thread.summaryCheckpointMessageId;
    thread.summarizedThroughTurnCount = successfulChatMessages(thread).length;
    thread.summaryRequestId = "";
    thread.summaryUpdatedAt = Date.now();
    await dbPutThread(thread);
    if (thread.characterId === state.selected) {
      $("summary-last-updated").textContent = `最近更新：${new Date(thread.summaryUpdatedAt).toLocaleString("zh-CN", { dateStyle: "short", timeStyle: "short" })}`;
    }
  } catch (error) {
    if (epoch !== state.historyEpoch) return;
    const uncertain = controller.signal.aborted || ["network_error", "request_timeout", "generation_interrupted"].includes(error?.message) || error instanceof TypeError;
    const receipt = await operationReceipt(thread.characterId, requestId, summaryStartedAt, "summary_failure",
      error?.usage || (dispatched && uncertain ? {provider_calls:null} : null));
    if (controller.signal.aborted) {
      if (receipt) await dbPutThread(thread, {appState:[receipt]});
      return;
    }
    // Only a future successful user turn may schedule another summary.
    if (thread.characterId === state.selected) setRequestStatus(thread.characterId, "前情这次没有整理好，下次再试。");
    thread.summaryRequestId = "";
    await dbPutThread(thread, {appState:receipt ? [receipt] : []});
    if (error?.message === "credential_invalid") clearCredential();
  } finally {
    if (state.summaryControllers.get(thread.characterId) === controller) {
      state.summaryControllers.delete(thread.characterId);
      state.summaryInFlight.delete(thread.characterId);
    }
    updateComposerAvailability();
    void flushDeferredPresenceRefresh();
  }
}

async function performSceneAction(action, characterId = state.selected, signal = undefined, { rendezvousId = "", userText = "", scopeRecoveryAttempt = 0, encounterId = "", resume = false } = {}) {
  const visit = chatVisit;
  if (worldOwnerCheck) await worldOwnerCheck;
  const thread = await dbGetThread(characterId);
  const epoch = state.historyEpoch;
  const segment = thread.conversationSegmentId;
  await loadDialogueRecord(characterId);
  while (featureMemoryWrites.has(characterId)) await featureMemoryWrites.get(characterId);
  const record = state.dialogueByCharacter.get(characterId);
  const previous = record.sceneActionSnapshot;
  if (encounterId && previous && previous.envelope.request_id !== encounterId) throw Error("activity_busy");
  const envelope = previous?.envelope || {
    protocol: SCENE_PROTOCOL, request_id: encounterId || id(), character_id: characterId, action,
    state_package: state.worldPackage || "", continuity_decision: thread.continuityDecision || "",
    local_day_key: thread.localDayKey || localDayKey(), rendezvous_id: rendezvousId,
    ...fitDialogueContext({ segment_id: segment, session_context_package: dialoguePackage(thread),
      memory_candidates: dialogueCandidates(characterId) }),
  };
  const snapshot = previous || { endpoint: "/public/v2/scene/action", envelope: structuredClone(envelope), resume, ...(encounterId ? { encounter: true } : {}) };
  const owner = envelope.request_id;
  state.sceneActionByCharacter.set(characterId, owner);
  const owns = () => state.writerOwned && state.historyEpoch === epoch && thread.historyEpoch === epoch
    && thread.conversationSegmentId === segment && state.sceneActionByCharacter.get(characterId) === owner;
  const saved = { ...record, sceneActionSnapshot: snapshot };
  state.dialogueByCharacter.set(characterId, saved);
  await storePut("app_state", saved);
  try {
    let result;
    for (let attempt = 0; attempt < 3; attempt += 1) {
      if (attempt) await abortableDelay(attempt * 600, signal);
      try {
        result = await dialogueHttp.request("/scene/action", { method: "POST", signal,
          headers: previous || attempt ? { "X-Snow-Recovery-Only": "1" } : {}, body: JSON.stringify(envelope) });
        break;
      } catch (error) {
        // Another device or a letter has the turn, and nothing was claimed: ask
        // again later. Never apply it to a visit, uncertain send or recovery.
        if (!previous && attempt === 0 && action === "resolve" && error.httpStatus === 429 && error.message === "subject_generation_busy") {
          error.sceneReadDeclined = true;
          setTimeout(() => {
            if (characterId !== state.selected) return;
            state.deferredPresenceCharacter = characterId;
            void flushDeferredPresenceRefresh();
          }, 3000);
          throw error;
        }
        if (attempt === 2 || error?.name === "AbortError" || !recoverableChatError(error)) throw error;
      }
    }
    if (!owns()) return result;
    if (envelope.segment_id !== segment) {
      const reconciled = { ...state.dialogueByCharacter.get(characterId), sceneActionSnapshot: null };
      state.dialogueByCharacter.set(characterId, reconciled);
      await storePut("app_state", reconciled);
      return performSceneAction(action, characterId, signal, { rendezvousId, userText, encounterId, resume });
    }
    const next = result.communication_channel === "in_person" && result.scene_state?.co_located ? "in_person" : "text";
    leaveVoiceChannel(thread, next, visit);
    thread.channel = next;
    thread.continuityDecision = "";
    const cleared = { ...state.dialogueByCharacter.get(characterId), sceneActionSnapshot: null };
    // Keep channel intent beside the immutable snapshot, including interrupted switches.
    if (!snapshot.resume && result.scene_action?.status === "joined" && result.arrival_ticket && configured()
      && cleared.arrivalSnapshot?.envelope?.arrival_id !== envelope.request_id
      && !thread.messages.some(message => message.source === "presence_arrival" && message.requestId === envelope.request_id)) {
      // Persist the immutable arrival with the confirmed join.
      if (cleared.arrivalSnapshot) {
        cleared.arrivalRecoveryArchive = [...(cleared.arrivalRecoveryArchive || []), cleared.arrivalSnapshot];
      }
      cleared.arrivalSnapshot = await createPresenceArrivalSnapshot(result, envelope, thread, snapshot.encounter);
      if (!owns()) return result;
    }
    state.dialogueByCharacter.set(characterId, cleared);
    if (!snapshot.resume && result.scene_action?.status === "joined") {
      const requestId = envelope.request_id;
      if (userText && !thread.messages.some(message => message.id === `user:${requestId}`)) {
        thread.messages.push(normalizeMessage({ id: `user:${requestId}`, characterId, role: "user", content: userText,
          requestId, communicationChannel: "text", status: "sent", conversationSegmentId: segment }));
      }
      if (!thread.messages.some(message => message.id === `reply:${requestId}`)) {
        thread.messages.push(normalizeMessage({ id: `reply:${requestId}`, characterId, role: "assistant", requestId,
          communicationChannel: "in_person", contentBlocks: [{ type: "action", text: `你已来到${result.scene_state?.character_location || "她身边"}。` }],
          source: "scene_action", status: "sent", conversationSegmentId: segment, usage: { provider_calls: 0 } }));
      }
      thread.messageCount = Math.max(thread.messageCount, thread.messages.length);
    }
    if (await commitDialogueResult(thread, result, owns, envelope.request_id)) {
      if (result.scene_action?.status === "joined" && visit === chatVisit) rememberVisit(characterId);
      state.sceneByCharacter.set(characterId, result.scene_state || {});
      if (characterId === state.selected && !signal?.aborted && !groupsRuntime?.visible) { state.scene = result.scene_state; renderScene(); }
    } else throw new Error("session_context_conflict");
    if (previous && envelope.action !== action && action !== "resolve") {
      return performSceneAction(action, characterId, signal, { rendezvousId, userText, encounterId, resume });
    }
    return result;
  } catch (error) {
    if (owns() && (error?.sceneReadDeclined || ["request_result_unavailable", "invalid_scene_action", "session_context_invalid", "session_context_conflict", "session_context_subject_mismatch", "state_subject_mismatch", "state_invalid"].includes(error.message)
      || error.message === "request_id_conflict" && error.httpStatus === 409)) {
      const cleaned = { ...state.dialogueByCharacter.get(characterId), sceneActionSnapshot: null };
      state.dialogueByCharacter.set(characterId, cleaned);
      await storePut("app_state", cleaned);
      // An earlier page closed before this left, or the answer is long gone. Asking costs nothing, so ask again.
      if (previous && error.message === "request_result_unavailable" && !signal?.aborted) return performSceneAction(action, characterId, signal, { rendezvousId, userText, encounterId, resume });
    }
    const retired = await retireRejectedDialogueContext(error, thread, envelope, owns);
    if (retired && action === "resolve" && !previous && scopeRecoveryAttempt < 2 && !signal?.aborted) {
      // Scope rejection is confirmed before generation.
      return performSceneAction("resolve", characterId, signal, { scopeRecoveryAttempt: scopeRecoveryAttempt + 1 });
    }
    if (retired && characterId === state.selected) setRequestStatus(characterId, displayError(error), "", "refresh_scene");
    throw error;
  } finally {
    if (state.sceneActionByCharacter.get(characterId) === owner) state.sceneActionByCharacter.delete(characterId);
  }
}
async function createPresenceArrivalSnapshot(result, join, thread, encounter = false) {
  const envelope = fitPublicRequestPayload({
    protocol: "public-presence-arrival-v2", arrival_id: join.request_id,
    ...(encounter ? { arrival_mode: "encounter" } : {}),
    arrival_ticket: result.arrival_ticket, character_id: thread.characterId, ...wornLook(thread.characterId),
    segment_id: join.segment_id, state_package: result.state_package,
    session_context_package: result.session_context_package,
    provider: state.provider, model: state.model, ...subscriptionReasoningPayload(),
    recent_history: await requestHistory(thread),
    history_summary: thread.continuityDecision === "start_today" ? "" : thread.summary || "",
  }, { arrays: [{ key: "recent_history", minimum: 0 }], texts: ["history_summary"] });
  return { endpoint: "/public/v2/presence/arrival", envelope, dispatched: false, status: "pending", createdAt: Date.now() };
}
async function recoverPresenceArrival(characterId = state.selected) {
  const snapshot = state.dialogueByCharacter.get(characterId)?.arrivalSnapshot;
  if (!snapshot || snapshot.status === "unavailable" || globalRequestBusy()) return;
  if (state.selected === characterId && snapshot.envelope?.segment_id === currentThread()?.conversationSegmentId) recoveringIntent = roomIntent;
  // A durable undispatched snapshot proves that no HTTP attempt began.
  await sendPresenceArrival(characterId, { recoveryOnly: Boolean(snapshot.dispatched) });
}
async function sendPresenceArrival(characterId, { recoveryOnly = false, visit = chatVisit } = {}) {
  if (state.arrivalRequestByCharacter.has(characterId) || !state.writerOwned) return;
  const thread = await dbGetThread(characterId);
  await loadDialogueRecord(characterId);
  while (featureMemoryWrites.has(characterId)) await featureMemoryWrites.get(characterId);
  const record = state.dialogueByCharacter.get(characterId);
  const snapshot = record.arrivalSnapshot;
  const envelope = snapshot?.envelope;
  if (!envelope || envelope.segment_id !== thread.conversationSegmentId || envelope.character_id !== characterId) return;
  const requestId = envelope.arrival_id;
  const epoch = state.historyEpoch;
  const previousPending = state.arrivalPending;
  let recovering = recoveryOnly || snapshot.dispatched;
  state.arrivalRequestByCharacter.set(characterId, requestId);
  state.arrivalPending = true;
  const owns = () => state.writerOwned && state.historyEpoch === epoch && thread.historyEpoch === epoch
    && thread.conversationSegmentId === envelope.segment_id && state.arrivalRequestByCharacter.get(characterId) === requestId;
  const visible = () => owns() && state.selected === characterId && thread.channel === "in_person";
  setTypingState({ characterId, requestId, channel: "in_person", phase: "arrival", visit });
  setRequestStatus(characterId, recovering ? "正在取她的回应……" : envelope.arrival_mode ? "她好像发现了什么……" : "她看到你了……", requestId);
  updateComposerAvailability();
  try {
    const dispatched = { ...record, arrivalSnapshot: { ...snapshot, dispatched: true } };
    await storePut("app_state", dispatched);
    if (!state.storageAvailable) throw new Error("arrival_storage_unavailable");
    if (!owns()) return;
    state.dialogueByCharacter.set(characterId, dispatched);
    let result;
    for (let attempt = 0; attempt < 3; attempt += 1) {
      if (attempt) await delay(attempt * 600);
      try {
        result = await dialogueHttp.request("/presence/arrival", {
          method: "POST", timeoutMs: 120000,
          headers: recovering || attempt ? { "X-Snow-Recovery-Only": "1" } : conversationHeaders(characterId),
          body: JSON.stringify({ ...envelope, credential: state.credential || "" }),
        });
        break;
      } catch (error) {
        recovering = true;
        if (attempt === 2 || !recoverableChatError(error)) throw error;
      }
    }
    if (!owns()) return;
    if (result?.arrival_id !== requestId || result.character_id !== characterId) throw new Error("stream_commit_conflict");
    let message = thread.messages.find(item => item.source === "presence_arrival" && item.requestId === requestId);
    if (!message && result.reaction) {
      message = normalizeMessage({ id: result.reaction.message_id || `arrival:${requestId}`, characterId,
        role: "assistant", contentBlocks: result.reaction.content_blocks, communicationChannel: "in_person",
        expressionState: result.reaction.expression_state, stageMotion: result.reaction.stage_motion,
        performanceId: result.reaction.performance_id, createdAt: Date.now(), requestId,
        source: "presence_arrival", encounter: envelope.arrival_mode === "encounter",
        dialogueLink: result.reaction?.dialogue_link,
        voiceProof: result.reaction?.voice_proof, status: "sent", conversationSegmentId: envelope.segment_id,
        usage: { ...(result.usage || result.reaction.usage || {}), model: envelope.model } });
      thread.messages.push(message);
      thread.historyPins[message.encounter ? "encounter" : "arrival"] = message.id;
      thread.messageCount = Math.max(Number(thread.messageCount || 0), thread.messages.length);
    }
    const current = state.dialogueByCharacter.get(characterId);
    const completed = current?.arrivalSnapshot?.envelope?.arrival_id === requestId
      ? { ...current, arrivalSnapshot: null } : current;
    // Persist message and removal of its recovery snapshot in one v4 transaction.
    const receipt = await operationReceipt(characterId, requestId, snapshot.createdAt || Date.now(), "presence_arrival", result.usage || result.reaction?.usage);
    await dbPutThread(thread, { appState: [completed, receipt].filter(Boolean) });
    if (!owns()) return;
    if (completed) state.dialogueByCharacter.set(characterId, completed);
    if (visible()) {
      setRequestStatus(characterId, result.terminal_error ? arrivalReactionUnavailableMessage(result.terminal_error) : "", requestId);
      renderAll();
      if (message && !recoveryOnly) {
        curtainNote(characterId, "她在想第一句说什么……");
        await Promise.race([Promise.all([
          warmCharacterStage(characterById(characterId), message.expressionState, message.performanceId).catch(() => false),
          ownsChatVoice(visit) && window.projectSnowVoice?.ready(message) || false]), delay(10000)]);
        await lowerCurtain(characterId);
        await presentAssistantTurn(characterId, requestId, message);
      }
    }
  } catch (error) {
    if (!owns()) return;
    const unavailable = error.message === "invalid_look" && error.httpStatus === 422 ||
      ["request_result_unavailable", "arrival_ticket_expired", "invalid_arrival_ticket",
      "state_subject_mismatch", "session_context_subject_mismatch"].includes(error.message);
    const current = state.dialogueByCharacter.get(characterId);
    if (current?.arrivalSnapshot?.envelope?.arrival_id === requestId) {
      const failed = { ...current, arrivalSnapshot: { ...current.arrivalSnapshot, status: unavailable ? "unavailable" : "recoverable" } };
      state.dialogueByCharacter.set(characterId, failed);
      const receipt = await operationReceipt(characterId, requestId, snapshot.createdAt || Date.now(), "presence_arrival", error.usage);
      await dbPutThread(thread, { appState: [failed, receipt].filter(Boolean) });
    }
    if (visible()) setRequestStatus(characterId, error.message === "arrival_storage_unavailable"
      ? "到了。浏览器没有存下来，她的回应先不取。"
      : unavailable
      ? "到了。她这次的回应取不到了，直接和她说话吧。"
      : "到了。她的回应还没取到。", requestId, unavailable ? "" : "recover_arrival");
  } finally {
    void lowerCurtain(characterId);
    if (state.arrivalRequestByCharacter.get(characterId) === requestId) state.arrivalRequestByCharacter.delete(characterId);
    state.arrivalPending = previousPending;
    clearTypingState(characterId, requestId);
    updateComposerAvailability();
    if (state.selected === characterId) renderStage();
    void flushDeferredPresenceRefresh();
  }
}
// 去见她：路上先盖一块幕布，她的问候（和声音）准备好了才揭开，而不是先切过去再干等。
let curtainShownAt = 0, curtainOwner = "";
function raiseCurtain(characterId, note = "正在过去……") {
  const curtain = $("arrival-curtain"), character = characterById(characterId), where = presenceOf(characterId).location;
  // The click that brought us here is what lets her voice play when the curtain lifts.
  window.projectSnowVoice?.prime();
  curtainOwner = characterId;
  // 小吉 takes you there, so the curtain shows its face.
  if (curtain.hidden || curtain.classList.contains("lifting")) {
    curtain.classList.remove("lifting");
    curtainShownAt = performance.now();
  }
  curtain.querySelector(".curtain-where").textContent = where ? `前往${where}` : `去见${character?.display_name || "她"}`;
  curtain.querySelector(".curtain-note").textContent = note;
  curtain.hidden = false;
}
function curtainNote(characterId, note) { if (curtainOwner === characterId && !$("arrival-curtain").hidden) $("arrival-curtain").querySelector(".curtain-note").textContent = note; }
async function lowerCurtain(characterId = curtainOwner) {
  const curtain = $("arrival-curtain");
  if (curtain.hidden || curtainOwner !== characterId || curtain.classList.contains("lifting")) return;
  // Long enough to read where you are going, never a flash.
  const left = 900 - (performance.now() - curtainShownAt);
  if (left > 0) await delay(left);
  if (curtainOwner !== characterId || curtain.hidden) return;
  if (currentMotionLevel() === "off") { curtain.hidden = true; return; }
  curtain.classList.add("lifting");
  await delay(480);
  if (curtain.classList.contains("lifting")) { curtain.hidden = true; curtain.classList.remove("lifting"); }
}
async function arriveSceneAction(userText = "", encounter = null, back = false) {
  const characterId = state.selected, visit = chatVisit;
  const thread = currentThread();
  const previousChannel = thread?.channel || "text";
  const releasePortrait = prepareVisitPortrait(characterId);
  let joined = false;
  state.arrivalPending = true;
  if (previousChannel !== "in_person" && chatVisible()) {
    raiseCurtain(characterId);
    // Entering the already selected thread does not run selectCharacter again.
    if (!wardrobe?.current(characterId)) {
      void warmCharacterStage(characterById(characterId), "neutral", "", state.stageWarmController?.signal);
    }
  }
  setRequestStatus(characterId, "正在过去……");
  updateComposerAvailability();
  try {
    await saveDraftNow();
    const previousArrival = state.dialogueByCharacter.get(characterId)?.arrivalSnapshot;
    if (encounter && previousArrival?.envelope?.arrival_id === encounter.id) {
      if (previousArrival.status === "unavailable") return false;
      await sendPresenceArrival(characterId, { recoveryOnly: Boolean(previousArrival.dispatched), visit });
      return true;
    }
    if (encounter && previousArrival && previousArrival.status !== "unavailable") {
      showBanner("还有上一次见面的回应待核对，请先查看。");
      return false;
    }
    if (previousArrival && previousArrival.status !== "unavailable"
      && previousArrival.envelope?.segment_id === thread.conversationSegmentId) {
      await sendPresenceArrival(characterId, { recoveryOnly: Boolean(previousArrival.dispatched), visit });
      const unresolved = state.dialogueByCharacter.get(characterId)?.arrivalSnapshot;
      if (unresolved && unresolved.status !== "unavailable") {
        showBanner("她上一次的回应还没取到，先点「看看她的回应」。");
        return false;
      }
      // One click can reconcile the original charge or start a greeting, never both.
      if (!userText && !signedPendingRendezvous(characterId).value) {
        if (thread.channel === "in_person" && state.scene?.co_located) return true;
        back = true;
      }
    }
    const hadRendezvous = Boolean(signedPendingRendezvous(characterId).value);
    await ensureContinuityDecision(thread);
    if (thread.continuityDecision) {
      await performSceneAction("resolve", characterId);
      if (hadRendezvous && !signedPendingRendezvous(characterId).value) {
        showBanner("昨天没赴的约已经过去了，可以重新约她。");
        return false;
      }
    }
    const pending = signedPendingRendezvous(characterId).value;
    if (encounter && (pending || !configured() || !featureEnabled("encounter_arrival") || !chatVisible()
        || state.selected !== characterId || presenceOf(characterId).location !== encounter.place)) return false;
    const result = await performSceneAction(pending ? "join_rendezvous" : "join_character", characterId, undefined,
      { rendezvousId: plain(pending?.rendezvous_id), userText, encounterId: encounter?.id, resume: back });
    joined = result.scene_action?.status === "joined";
    if (state.selected !== characterId || thread.historyEpoch !== state.historyEpoch) return false;
    await setChannel(result.communication_channel === "in_person" ? "in_person" : "text", true, thread);
    renderScene();
    if (!suppressArrivalDuplicateNotice()) {
      setRequestStatus(characterId, `到${result.scene_state?.character_location || "她身边"}了。`);
      showBanner(`到${result.scene_state?.character_location || "她身边"}了。`);
    } else {
      setRequestStatus(characterId, "");
    }
    if (joined && result.arrival_ticket && !back) {
      if (encounter && (result.request_id !== encounter.id || result.scene_state?.character_location !== encounter.place)) {
        showBanner("她的位置有变化。已暂停偶遇。");
        return false;
      }
      curtainNote(characterId, encounter ? "好像有什么事发生了……" : `${characterById(characterId)?.display_name || "她"}看到你了……`);
      if (configured()) await sendPresenceArrival(characterId, { visit });
      else showBanner("到了。" + missingLine());
    }
    return true;
  } catch (error) {
    if (state.selected === characterId && thread.historyEpoch === state.historyEpoch) {
      if (!joined) await setChannel(previousChannel, false, thread);
      showBanner(displayError(error));
    }
    return false;
  } finally {
    releasePortrait();
    void lowerCurtain(characterId);
    state.arrivalPending = false;
    updateComposerAvailability();
    void flushDeferredPresenceRefresh();
  }
}
async function transitionPresence(targetChannel, characterId = state.selected, targetThread = null, signal = undefined) {
  cancelBackgroundSummaries();
  const thread = targetThread || state.threads.get(characterId) || currentThread();
  if (sceneActionsV2Enabled()) {
    const result = await performSceneAction(targetChannel === "in_person" ? "join_character" : "open_communicator", characterId, signal);
    await setChannel(result.communication_channel || targetChannel, true, thread);
    return result;
  }
  const result = await api("/presence/transition", { method: "POST", signal, body: JSON.stringify({ request_id: id(), character_id: characterId, target_channel: targetChannel, action: targetChannel === "in_person" ? "join_character" : "open_communicator", state_package: state.worldPackage || "" }) });
  await saveWorldPackage(result.state_package);
  state.sceneByCharacter.set(characterId, result.scene_state || {});
  if (state.selected === characterId) state.scene = result.scene_state;
  await setChannel(targetChannel, true, thread);
  if (state.selected === characterId) renderScene();
  return result;
}
function arrivalReactionUnavailableMessage(code = "") {
  if (code === "credential_invalid") {
    return "到了。线路已断开，" + missingLine();
  }
  if (["generation_queue_full", "generation_queue_timeout", "rate_limit_exceeded", "provider_rate_limited"].includes(code)) {
    return "到了。现在说话的人有点多，直接和她说话吧。";
  }
  return "到了。她还没开口，你先说吧。";
}
// Persist post-game remarks under the original request ID. Preserve drafts.
async function receiveGameReply(room, reply, ready, live) {
  const thread = currentThread(), characterId = room.id, requestId = reply.requestId;
  const same = () => thread && currentThread() === thread && thread.historyEpoch === state.historyEpoch &&
    state.writerOwned && state.selected === characterId && thread.channel === "in_person" &&
    thread.conversationSegmentId === room.segment && !groupsRuntime?.visible;
  if (!same() || globalRequestBusy() || reply.characterId !== characterId) throw Error("activity_changed");
  const known = thread.messages.find(m => m.requestId === requestId && m.role === "assistant");
  const message = known || normalizeMessage({ ...reply, id:"activity:" + requestId, source:"activity",
    role:"assistant", communicationChannel:"in_person", conversationSegmentId:room.segment,
    expressionState:reply.performance?.expression_state, stageMotion:reply.performance?.stage_motion, createdAt:Date.now() });
  // Restore as history. A live line could auto-buy audio before the game closes.
  if (!known && live) setTypingState({ characterId, requestId, channel:"in_person", phase:"waiting" });
  try {
    if (!known) {
      thread.messages.push(message);
      thread.messageCount = Math.max(thread.messageCount || 0, thread.messages.length);
    }
    await dbPutThread(thread);
    if (!same()) return;
    await ready();
    if (!same() || !chatVisible()) return;
    if (!known && live) await presentAssistantTurn(characterId, requestId, message);
    else renderAll();
  } finally {
    if (!known && live) clearTypingState(characterId, requestId);
    updateComposerAvailability();
  }
}
async function visitEncounter(round) {
  const cid = round.people[0];
  if (!configured() || !featureEnabled("encounter_arrival") || !state.writerOwned || !await openCharacter(cid)) return false;
  if (globalRequestBusy() || groupsRuntime?.visible || !chatVisible() || state.selected !== cid) return false;
  const thread = currentThread();
  if (round.phase === "chat" || thread.messages.some(m => m.requestId === round.id && m.source === "presence_arrival")) {
    const latest = thread.messages.findLast(m => m.source === "scene_action" || m.source === "presence_arrival");
    return thread.channel === "in_person" && state.scene?.co_located && (!round.segment || round.segment === thread.conversationSegmentId)
      && (!latest || latest.requestId === round.id);
  }
  cancelBackgroundSummaries();
  return arriveSceneAction("", round);
}
async function arriveInPerson(back = false) {
  cancelBackgroundSummaries();
  if (!state.selected || globalRequestBusy()) return false;
  if (covered()) go("chat");
  return arriveSceneAction("", null, back);
}
function drawerCovers() { return window.matchMedia("(max-width: 1180px)").matches || $("chat-app").dataset.channel === "in_person"; }
function openDrawer(name) {
  if (!state.selected) return;
  state.drawerReturnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  for (const panel of [$("info-panel"), $("transcript-panel")]) panel.hidden = panel.id !== name;
  $("drawer-scrim").hidden = false;
  $("open-info").setAttribute("aria-expanded", String(name === "info-panel"));
  if (name === "info-panel") void renderInfo();
  else {
    renderTranscript();
    $("transcript-content").scrollTop = $("transcript-content").scrollHeight;
  }
  if (drawerCovers()) window.setTimeout(() => $(name).querySelector("button, input")?.focus({ preventScroll: true }), 0);
}
function closeDrawers({ restoreFocus = true } = {}) {
  if ($("info-panel").hidden && $("transcript-panel").hidden) return;
  window.projectSnowVoice?.stopReplay?.($("transcript-content"));
  $("info-panel").hidden = $("transcript-panel").hidden = $("drawer-scrim").hidden = true;
  $("open-info").setAttribute("aria-expanded", "false");
  if (restoreFocus && state.drawerReturnFocus?.isConnected) state.drawerReturnFocus.focus({ preventScroll: true });
  state.drawerReturnFocus = null;
}
async function renderInfo() {
  if ($("info-panel").hidden) return;
  const character = currentCharacter();
  if (groupsRuntime?.visible) return groupsRuntime.renderInfo($("info-panel"));
  try {
    const { showProfile } = await loadOptionalModule("/ui/profile.js");
    if (!$("info-panel").hidden && character === currentCharacter()) await showProfile(host, $("info-panel"), character);
  } catch { $("info-panel").replaceChildren(h("p.calm", {}, "资料卡没有加载出来，请稍后再试。")); }
}
// 下面这些页面第一次用到时才加载。
async function openLazily(path, action) {
  try { return await action(await loadOptionalModule(path)); }
  catch (error) {
    if (error?.name === "AbortError") return undefined;
    toast("没有加载出来，请检查网络后再试。");
    return undefined;
  }
}
const openStickers = () => globalRequestBusy() ? undefined : openLazily("/ui/stickers.js", module => module.openStickers(host, $("toggle-sticker")));
const openTogether = () => globalRequestBusy() || !state.selected ? undefined : openLazily("/ui/together.js", module => module.openTogether(host));
const openFeedback = (messageId = "") => openLazily("/ui/feedback.js", module => module.openFeedback(host, messageId));
const openConnect = (options = {}) => state.config?.offline_preview ? go("page", "line") : openLazily("/ui/connect.js", module => module.openConnect(host, options));
const openMap = (key = "", at = "") => openLazily("/ui/map.js", module => module.openMap(host, key, at));
function openWardrobe(character = currentCharacter(), item, { fromGuide = false } = {}) {
  if (!wardrobe || !character) return;
  const id = character.character_id;
  // Preview the model on home without marking chats read.
  const active = () => state.writerOwned && (fromGuide ? route().view === "home" :
    state.selected === id && !gatheringOpen());
  function wear(choice) {
    if (!active()) throw Error("wardrobe_departed");
    window.projectSnowVoice?.skipSpeech?.();
    const saved = wardrobe.choose(id, choice);
    if (!fromGuide && $("chat-app").dataset.channel === "in_person") {
      cancelStageArt({ hide: true });
      renderStage();
    }
    renderHomeSoon();
    featureEmit("wardrobe-changed", { characterId: id });
    return saved;
  }
  const expression = !fromGuide && currentThread()?.channel === "in_person" ?
    expressionStateForMessage(latestInPersonMessage("assistant")) : "neutral";
  return openLazily("/ui/wardrobe.js", module => module.openWardrobe(host, character, item, { active, wear, fromGuide, expression }));
}
function historyScope() {
  const owner = state.account?.records?.enabled && !state.cloud?.paused ? state.account.records.owner_tag : "";
  const timeline = owner && state.account.records.timeline;
  return { session: state.account?.session_id || "", owner: owner || "", ...(timeline ? { timeline } : {}) };
}
function historyClearFence(token, scope) {
  const epoch = state.historyEpoch;
  return () => {
    assertHistoryWriter(token);
    const current = historyScope();
    if (epoch !== state.historyEpoch || current.session !== scope?.session || current.owner !== scope?.owner || current.timeline !== scope?.timeline)
      throw Error("history_busy");
  };
}
async function confirmHistoryClear(title, what, action = "清空") {
  const scope = historyScope();
  const where = scope.owner ? "同步后，云端和其他已同步的设备也会删除这些记录。" : "只清空这台设备上的记录。";
  if (!await ask({ title, note: `${what}。${where}操作无法撤销，想留一份请先导出。`, action, danger: true })) return null;
  const current = historyScope();
  if (scope.session !== current.session || scope.owner !== current.owner || scope.timeline !== current.timeline) {
    toast("账号或同步状态已改变，未清空记录。请重新确认。");
    return null;
  }
  return scope;
}
async function confirmDeleteCharacter(characterId) {
  const character = characterById(characterId);
  if (!character || globalRequestBusy() || !state.writerOwned) return;
  const scope = await confirmHistoryClear(`清空和${character.display_name}的记录？`, "将删除聊天、约定和她的手账");
  if (!scope) return;
  try { await deleteCharacterHistory(characterId, scope); toast(`本机上和${character.display_name}的记录已清空`); }
  catch { showBanner("没有清空成功，请导出备份后再试。"); }
}
// 设置页改了动态效果：正在播的动画当场收住。
function applyMotionPreference() {
  syncMotionState();
  surfaceMotion.cancel();
  transientMotion.cancel();
  cancelStageMotion();
  cancelStageArtTransition();
  if (reducedMotion()) finishReceivedPresentation();
  refreshAnimatedStickers();
  renderStage();
}

$("character-search").oninput = renderCharacters;
$("character-search").addEventListener("keydown", event => {
  if (event.key === "Escape" && $("character-search").value) { event.preventDefault(); $("character-search").value = ""; renderCharacters(); }
  if (event.key !== "ArrowDown") return;
  const first = $("character-list").querySelector(".row-main");
  if (first) { event.preventDefault(); first.focus(); }
});
$("character-list").addEventListener("click", event => {
  const row = event.target.closest("[data-character], [data-group]");
  if (!row || longPressed) { longPressed = false; return; }
  if (row.dataset.group) void openGroup(row.dataset.group); else void openCharacter(row.dataset.character);
});
$("character-list").addEventListener("keydown", event => {
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
  const options = [...$("character-list").querySelectorAll(".row-main")];
  if (!options.length) return;
  event.preventDefault();
  const current = options.indexOf(document.activeElement);
  const target = event.key === "Home" ? 0 : event.key === "End" ? options.length - 1 : Math.max(0, Math.min(options.length - 1, current + (event.key === "ArrowDown" ? 1 : -1)));
  options[target].focus();
});
// 右键或长按一行，出来置顶、已读这些操作。
let longPress = 0, longPressed = false;
$("character-list").addEventListener("contextmenu", event => {
  const row = event.target.closest("[data-character], [data-group]");
  if (row) { event.preventDefault(); rowMenu(row); }
});
$("character-list").addEventListener("pointerdown", event => {
  const row = event.pointerType === "touch" && event.target.closest("[data-character], [data-group]");
  longPressed = false;
  window.clearTimeout(longPress);
  if (row) longPress = window.setTimeout(() => { longPressed = true; rowMenu(row); }, 520);
});
for (const type of ["pointerup", "pointercancel", "pointermove", "scroll"]) $("character-list").addEventListener(type, () => window.clearTimeout(longPress), { passive: true });
$("go-home").onclick = () => go("home");
$("open-account").onclick = () => go("page", "account");
$("open-usage").onclick = () => go("page", "usage");
$("open-settings").onclick = () => go("page", "line");
const releaseChatViewport = installChatViewport($("chat-app"));
installDock(document.querySelector(".tabs"));
installPressLight();
$("create-group").onclick = () => menu($("create-group"), [
  { label: "新建群聊", icon: "users", run: () => { go("chat"); groupsRuntime?.composeGroup(); } },
  // 小聚不用先去找谁：直接选人和地方。
  groupsRuntime?.canGather?.() ? { label: "发起小聚", icon: "pin", run: () => void groupsRuntime.composeGroup([], { gathering: true }) } : null,
]);
for (const button of document.querySelectorAll(".tabs [data-tab]")) {
  button.onclick = () => ({ home: () => go("home"), list: () => go("list"), me: () => go("page", "me") })[button.dataset.tab]();
}
for (const field of [$("message-input"), $("action-input")]) {
  field.addEventListener("compositionstart", () => composingFields.add(field));
  field.addEventListener("compositionend", () => { composingFields.delete(field); scheduleDraftSave(); });
  field.addEventListener("blur", () => composingFields.delete(field));
}
$("composer").onsubmit = sendMessage;
$("message-input").oninput = () => { updateInputCount(); scheduleDraftSave(); };
$("action-input").oninput = () => { updateInputCount(); scheduleDraftSave(); };
$("message-input").onkeydown = (event) => {
  if (composingFields.size || event.isComposing || event.keyCode === 229) return;
  if (event.key === "Enter" && !event.shiftKey && !PHONE.matches) { event.preventDefault(); $("composer").requestSubmit(); }
};
$("toggle-action").onclick = () => {
  if (!state.selected || !state.writerOwned || currentThread()?.channel !== "in_person") return;
  const open = !state.actionComposerOpen;
  closeImmersivePopovers();
  state.actionComposerOpen = open;
  if (!open) void saveDraftNow();
  updateComposerAvailability();
  if (state.actionComposerOpen) $("action-input").focus();
  updateInputCount();
};
$("close-action").onclick = () => { closeActionPopover({ restoreFocus: true }); void saveDraftNow(); };
document.addEventListener("pointerdown", (event) => {
  // Keep the action field open when reading a line, dragging or using stage controls.
  if (!event.target.closest("#composer") && state.actionComposerOpen && !composingFields.size) void saveDraftNow();
  if (state.invitationPopoverKey && !event.target.closest("#current-rendezvous")) {
    state.invitationPopoverKey = "";
    renderCurrentRendezvous();
  }
});
$("toggle-sticker").onclick = () => void openStickers();
// An explicit request for a voice reply belongs only to the selected character.
featureOn("voices-changed", () => syncVoiceAsk());
featureOn("voice-changed", () => syncVoiceAsk());
$("toggle-voice-ask").onclick = () => {
  state.voiceAsk = state.voiceAsk === state.selected ? "" : state.selected;
  if (state.voiceAsk) window.projectSnowVoice?.prime();
  updateComposerAvailability();
  $("message-input").focus({ preventScroll: true });
};
$("clear-sticker").onclick = clearSelectedSticker;
$("open-movement-shortcuts").onclick = $("stage-go-together").onclick = () => void openTogether();
$("stop-waiting").onclick = () => {
  const pending = typingStateFor();
  if (pending?.networkDone || state.chatRequestByCharacter.get(pending?.characterId)?.completed) {
    finishReceivedPresentation();
    return;
  }
  if (pending && presentationFor(pending.characterId)?.requestId === pending.requestId) {
    cancelPresentationQueue(pending.characterId, pending.requestId);
    updateTypingPhase(pending.characterId, pending.requestId, "presenting");
    setRequestStatus(pending.characterId, "", pending.requestId);
    return;
  }
  const request = pending ? state.chatRequestByCharacter.get(pending.characterId) : null;
  if (!request || request.requestId !== pending.requestId) return;
  $("stop-waiting").disabled = true;
  setRequestStatus(pending.characterId, "正在停止……", pending.requestId);
  request.controller.abort();
};
$("fast-forward-reply").onclick = finishReceivedPresentation;
$("new-replies").onclick = () => {
  loadNewerMessages("timeline", true);
  $("timeline").scrollTop = $("timeline").scrollHeight;
  $("new-replies").hidden = true;
};
$("timeline").addEventListener("scroll", () => {
  rememberTimelineViewport();
  if (timelineNearBottom() && !state.timelineEndId) $("new-replies").hidden = true;
  sampleVisibleReplyPaints();
}, { passive: true });
$("timeline").addEventListener("click", onTimelineClick);
$("go-in-person").onclick = () => {
  const returning = returningTo(state.selected) && !signedPendingRendezvous().value;
  void arriveInPerson(returning);
};
// 面对面时，通讯器是拿出来看一眼、再收起来的东西：消息列表从旁边滑出，收起后她还在你面前。
// 真要离开她身边、改用通讯器聊，在「更多」里。
function communicatorOpen() { return $("chat-app").classList.contains("communicator-open"); }
function showCommunicator(open, { focus = true } = {}) {
  const shell = $("chat-app"), was = communicatorOpen();
  open = Boolean(open) && shell.dataset.channel === "in_person";
  if (open === was) return;
  shell.classList.toggle("communicator-open", open);
  $("communicator-scrim").hidden = $("close-communicator").hidden = !open;
  $("contact-panel").inert = PHONE.matches && route().view !== "list" && !open;
  $("open-communicator").setAttribute("aria-expanded", String(open));
  if (open) { renderCharacters(); window.setTimeout(() => $("character-search").focus({ preventScroll: true }), 0); }
  else if (focus && !$("open-communicator").closest("[hidden]")) $("open-communicator").focus({ preventScroll: true });
}
async function leaveInPerson() {
  if (globalRequestBusy()) return;
  const last = tabPreferences.getItem(visitKey);
  if (currentThread()?.channel === "in_person" && (!last || last.endsWith(":" + state.selected))) rememberVisit(state.selected);
  showCommunicator(false);
  try { await runModeTransition((signal) => transitionPresence("text", state.selected, null, signal), "正在离开"); } catch (error) { if (error?.name !== "AbortError") showBanner(displayError(error)); }
}
$("open-communicator").onclick = () => showCommunicator(!communicatorOpen());
$("close-communicator").onclick = $("communicator-scrim").onclick = () => showCommunicator(false);
$("open-contacts").onclick = () => go("list");
$("active-character").onclick = $("open-info").onclick = $("open-stage-contacts").onclick = () => $("info-panel").hidden ? openDrawer("info-panel") : closeDrawers();
$("open-transcript").onclick = () => $("transcript-panel").hidden ? openDrawer("transcript-panel") : closeDrawers();
$("close-transcript").onclick = $("drawer-scrim").onclick = () => closeDrawers();
$("toggle-stage-ui").onclick = () => hideStageInterface(true);
$("restore-stage-ui").onclick = () => hideStageInterface(false);
function hideStageInterface(hidden, { focus = true } = {}) {
  $("chat-app").classList.toggle("ui-hidden", hidden);
  $("restore-stage-ui").hidden = !hidden;
  if (!focus) return;
  const back = gatheringOpen()
    ? document.querySelector(PHONE.matches ? ".gathering-hud button" : ".gathering-hud .hud-hide")
    : $(PHONE.matches ? "stage-more" : "toggle-stage-ui");
  (hidden ? $("restore-stage-ui") : back)?.focus({ preventScroll: true });
}
$("chat-more").onclick = () => menu($("chat-more"), [
  { label: "回看", icon: "hist", run: () => openDrawer("transcript-panel") },
  { label: state.pinnedCharacters.has(state.selected) ? "取消置顶" : "置顶", icon: "pinned", run: () => void togglePinned(state.selected) },
  groupsRuntime?.canGather?.() ? { label: "发起小聚", icon: "pin", run: () => void groupsRuntime.composeGroup([state.selected], { gathering: true }) } : null,
  groupsRuntime?.canCreate?.() ? { label: "拉人建群", icon: "users", run: () => groupsRuntime.composeGroup([state.selected]) } : null,
  null,
  { label: "反馈", icon: "note", run: () => void openFeedback() },
  { label: "清空和她的记录", icon: "trash", danger: true, run: () => void confirmDeleteCharacter(state.selected) },
]);
$("stage-activities").onclick = event => {
  event.stopPropagation();
  const gathering = gatheringOpen();
  if (gathering?.replay) return;
  void openActivities({ games:true, stage: true, groupId:gathering ? groupsRuntime.selectedId : "",
    invite: gathering?.participants || [state.selected] });
};
$("stage-wardrobe").onclick = () => void openWardrobe();
$("stage-more").onclick = () => menu($("stage-more"), [
  wardrobe && !$("stage-wardrobe").offsetWidth && { label: "更换装甲", icon: "outfit", run: () => void openWardrobe() },
  { label: `离开${currentCharacter()?.display_name || "她"}身边，用通讯器聊`, icon: "msg", run: () => void leaveInPerson() },
  { label: "首页", icon: "home", run: () => go("home") },
  PHONE.matches && { label: "隐藏界面", icon: "hide", run: () => hideStageInterface(true) },
  { label: "显示设置", icon: "eye", run: () => go("page", "view") },
  { label: "反馈这句回复", icon: "note", run: () => void openFeedback(latestInPersonMessage("assistant")?.id || "") },
]);
$("stage-invite").onclick = () => groupsRuntime?.composeGroup([state.selected], { gathering: true });
window.addEventListener("storage", (event) => {
  if (event.key === preferenceKey(sessionKey()) && !event.newValue && event.storageArea === localStorage && state.credentialRetention !== "tab") clearCredential();
});
window.addEventListener("keydown", (event) => {
  if (composingFields.size || event.isComposing || event.keyCode === 229 || document.querySelector("dialog[open], .menu")) return;
  if (event.key === "Escape") {
    if (state.actionComposerOpen || state.invitationPopoverKey) { event.preventDefault(); closeImmersivePopovers({ restoreFocus: true }); void saveDraftNow(); }
    else if (!$("info-panel").hidden || !$("transcript-panel").hidden) { event.preventDefault(); closeDrawers(); }
    else if ($("chat-app").classList.contains("ui-hidden")) { event.preventDefault(); hideStageInterface(false); }
    return;
  }
  const key = event.key.toLocaleLowerCase(), command = event.ctrlKey || event.metaKey;
  if (key === "k" && command && !PHONE.matches) {
    event.preventDefault();
    showCommunicator(true);
    $("character-search").focus();
  }
  if (key === "h" && !command && !event.altKey && $("chat-app").dataset.channel === "in_person"
    && !document.activeElement?.matches("input, textarea, select")) hideStageInterface(!$("chat-app").classList.contains("ui-hidden"));
});
let messageInputWidth = 0;
const messageInputResizeObserver = new ResizeObserver(([entry]) => {
  const width = entry.borderBoxSize?.[0]?.inlineSize ?? entry.contentRect.width;
  if (width === messageInputWidth) return;
  messageInputWidth = width;
  // Height-only observations must not loop.
  if (width > 0) scheduleMessageInputResize();
});
messageInputResizeObserver.observe($("message-input"));
document.fonts?.ready.then(scheduleMessageInputResize);
window.matchMedia("(prefers-reduced-motion: reduce)").addEventListener("change", event => {
  syncMotionState();
  if (event.matches) { surfaceMotion.cancel(); transientMotion.cancel(); cancelStageMotion(); cancelStageArtTransition(); finishReceivedPresentation(); renderStage(); }
  refreshAnimatedStickers();
});
document.addEventListener("visibilitychange", () => {
  if (letterWorker) return;
  syncContactPhotos();
  syncMotionState();
  if (document.hidden) {
    if (phonePage()) flushPhoneDrafts(); else void saveDraftNow();
    cancelBackgroundSummaries(); surfaceMotion.cancel(); transientMotion.cancel(); cancelStageMotion(); cancelStageArtTransition();
  }
  refreshAnimatedStickers();
  if (!document.hidden) sampleVisibleReplyPaints();
});

const WRITER_LOCK_NAME = "project-snow-public:writer:v1";
const WRITER_HANDOFF_TIMEOUT_MS = 15000;
let writerTakeover = null;
let writerReleasePending = null;
let writerOwnershipGeneration = 0;
let historyClearPending = null;
async function tryWriterLease(signal) {
  const db = await openDB();
  if (signal?.aborted) return false;
  if (!db) return true;
  return new Promise((resolve, reject) => {
    const tx = db.transaction("app_state", "readwrite");
    const store = tx.objectStore("app_state");
    let owned = false;
    const read = store.get("writer_lease");
    read.onsuccess = () => {
      const lease = read.result;
      if (!signal?.aborted && (!lease || lease.owner === state.writerId || lease.expiresAt <= Date.now())) {
        store.put({ key: "writer_lease", owner: state.writerId, expiresAt: Date.now() + 15000 });
        owned = true;
      }
    };
    tx.oncomplete = () => resolve(owned);
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
}
function waitForWriterChange(signal) {
  return new Promise(resolve => {
    const finish = () => {
      window.clearTimeout(timer);
      signal.removeEventListener("abort", finish);
      if (writerTakeover?.wake === finish) writerTakeover.wake = null;
      resolve();
    };
    const timer = window.setTimeout(finish, 250);
    if (writerTakeover) writerTakeover.wake = finish;
    signal.addEventListener("abort", finish, { once: true });
    if (signal.aborted) finish();
  });
}
async function acquireWriter({ signal, wait = false, restore } = {}) {
  if (state.writerReady && state.writerOwned) return true;
  // Without a persistent database there is no shared history to coordinate.
  const db = await openDB();
  if (restore && (!db || !navigator.locks?.request)) return false;
  if (signal?.aborted) return false;
  if (!db) {
    state.writerOwned = true;
    writerOwnershipGeneration += 1;
    state.writerReady = true;
    await changeGroupWriter(true);
    $("tab-session-banner").hidden = true;
    updateComposerAvailability();
    return true;
  }
  if (navigator.locks?.request) {
    const owned = await new Promise((resolve) => {
      // A queued, abortable request follows the actual lock release, even when
      // persistence is slow or the BroadcastChannel notification is delayed.
      state.writerDone = navigator.locks.request(WRITER_LOCK_NAME, wait ? { signal } : { ifAvailable: true }, async (lock) => {
        if (!lock) { resolve(false); return; }
        if (restore) await restore();
        if (signal?.aborted) { resolve(false); return; }
        await new Promise((release) => { state.writerRelease = release; resolve(true); });
      }).catch(() => resolve(false));
    });
    state.writerOwned = owned;
  } else {
    do {
      state.writerOwned = await tryWriterLease(signal).catch(() => false);
      if (state.writerOwned || !wait || signal.aborted) break;
      await waitForWriterChange(signal);
    } while (!signal.aborted);
    if (state.writerOwned && !state.writerRenewTimer) state.writerRenewTimer = window.setInterval(async () => {
      if (!(await tryWriterLease().catch(() => false))) await releaseWriter();
    }, 5000);
  }
  if (state.writerOwned) writerOwnershipGeneration += 1;
  state.writerReady = true;
  await changeGroupWriter(state.writerOwned);
  $("tab-session-banner").hidden = state.writerOwned;
  updateComposerAvailability();
  return state.writerOwned;
}
function releaseWriter() {
  // Two requesting tabs must not persist/release the same writer concurrently.
  if (!writerReleasePending) writerReleasePending = persistAndReleaseWriter().finally(() => { writerReleasePending = null; });
  return writerReleasePending;
}
async function persistAndReleaseWriter() {
  // Complete an explicit clear (including its in-memory draft reset) before
  // persisting drafts for handoff, so the handoff cannot restore cleared data.
  if (historyClearPending) await historyClearPending.catch(() => {});
  // Invalidate old cross-database callbacks before the first handoff await.
  writerOwnershipGeneration += 1;
  await changeGroupWriter(false);
  cancelBackgroundSummaries();
  for (const request of state.chatRequestByCharacter.values()) request.controller.abort();
  await saveDraftNow();
  // Persist pending request IDs before another tab may resume them.
  await Promise.all([...state.threads.values()].map(dbPutThread));
  state.writerOwned = false;
  state.historyEpoch += 1;
  state.writerRelease?.();
  state.writerRelease = null;
  window.clearInterval(state.writerRenewTimer);
  state.writerRenewTimer = 0;
  if (!navigator.locks?.request) {
    const db = await openDB();
    if (db) await new Promise((resolve) => {
      const tx = db.transaction("app_state", "readwrite");
      const store = tx.objectStore("app_state");
      const request = store.get("writer_lease");
      request.onsuccess = () => { if (request.result?.owner === state.writerId) store.delete("writer_lease"); };
      tx.oncomplete = tx.onerror = tx.onabort = resolve;
    });
  }
  $("tab-session-banner").hidden = false;
  updateComposerAvailability();
  state.writerChannel?.postMessage({ type: "released", sender: state.writerId });
}
async function refreshStoredHistory() {
  // A different tab may have begun a global clear since this runtime loaded.
  // Check its durable intent before reading either database's old history.
  await ensureGroupSupport(state.config?.group_chat, { recheck: true });
  await reloadHistory();
}
/** Nobody is selected from the first line on, so no message can be sent into a conversation that is being replaced. */
async function reloadHistory({ fromCloud = false } = {}) {
  while (reloadingHistory) await reloadingHistory;
  const work = replaceHistory(fromCloud);
  reloadingHistory = work.catch(() => {}).then(() => { reloadingHistory = null; });
  return work;
}
async function replaceHistory(fromCloud) {
  if (fromCloud) await saveDraftNow();
  const openAction = fromCloud && state.actionComposerOpen ? state.composerDraftKey : "";
  const sameVoice = fromCloud && state.voiceAsk && state.voiceAsk === state.selected
    ? { id: state.voiceAsk, session: state.account?.session_id, draft: state.composerDraftKey } : null;
  const before = state.selected || state.characters[0]?.character_id;
  state.selectionSequence += 1;
  state.selectionController?.abort();
  state.selected = "";
  if (fromCloud) cloudReloads++;
  state.historyEpoch += 1;
  state.threads.clear();
  state.persistedMessages.clear();
  for (const store of Object.values(state.memoryStores)) store.clear();
  state.worldPackage = "";
  state.dialogueByCharacter.clear();
  await migrateBrowserState();
  if (activityJournal) {
    try { await activityJournal.ensureBook(host); }
    catch { showBanner("手账未能载入，仍可继续聊天。稍后打开「基地日常」可重新读取。"); }
  }
  await loadCharacters({ select: false });
  if (fromCloud) state.sceneByCharacter.clear();
  await selectCharacter(wantedCharacter || before, { fromCloud: fromCloud && !wantedCharacter });
  restoreDraft();
  if (openAction && openAction === state.composerDraftKey) { state.actionComposerOpen = true; updateComposerAvailability(); }
  if (sameVoice && sameVoice.id === state.selected && sameVoice.session === state.account?.session_id
      && sameVoice.draft === state.composerDraftKey && voiceAskOffered()) {
    state.voiceAsk = sameVoice.id;
    updateComposerAvailability();
  }
  renderAll();
  // renderAll has already installed the current message or removed its DOM.
  // Cancelling that new session leaves visible controls with no page to turn.
  const keepStage = fromCloud && $("chat-app").dataset.channel === "in_person" &&
    $("stage-speech").firstElementChild?.classList.contains("snow-page") === true;
  featureEmit("history-changed", { fromCloud, keepStage });
  try { await groupsRuntime?.refresh({ fromCloud }); }
  catch { failGroupSupport(); }
}
function broadcastHistoryChange() {
  state.writerChannel?.postMessage({ type: "history-changed", sender: state.writerId });
}
async function startTabCoordination() {
  state.writerId = id();
  if (typeof BroadcastChannel === "function") {
    try { state.writerChannel = new BroadcastChannel(WRITER_LOCK_NAME); } catch { /* locks still prevent concurrent writes */ }
  }
  if (state.writerChannel) {
    state.writerChannel.onmessage = async ({ data }) => {
      if (!data || data.sender === state.writerId) return;
      if (data.type === "take-over" && state.writerOwned) {
        try { await releaseWriter(); }
        catch { toast("没有存好，暂时换不到另一个标签页。请再试一次。"); }
      }
      if (data.type === "released") writerTakeover?.wake?.();
      if (data.type === "history-changed" && !state.writerOwned) await refreshStoredHistory();
    };
  }
  await acquireWriter();
}
$("take-over-session").onclick = takeOverSession;
async function takeOverSession() {
  if (writerTakeover) return;
  const controller = new AbortController();
  let finish;
  const ready = new Promise(resolve => { finish = resolve; });
  writerTakeover = { controller, wake: null, ready };
  $("take-over-session").disabled = true;
  const timeout = window.setTimeout(() => controller.abort(), WRITER_HANDOFF_TIMEOUT_MS);
  try {
    await host.phoneLetters?.retire?.();
    if (!await acquireWriter()) {
      state.writerChannel?.postMessage({ type: "take-over", sender: state.writerId });
      if (!await acquireWriter({ signal: controller.signal, wait: true })) {
        toast("另一个标签页没有回应，请关掉它再试。");
        return;
      }
    }
    window.clearTimeout(timeout);
    await refreshStoredHistory();
    return state.writerOwned;
  } catch {
    toast("没有换过来，请再试一次。草稿还在。");
  } finally {
    window.clearTimeout(timeout);
    controller.abort();
    writerTakeover = null;
    finish();
    $("take-over-session").disabled = false;
    updateComposerAvailability();
  }
}

async function deleteCharacterHistory(characterId, scope) {
  if (!state.writerOwned || globalRequestBusy() || writerReleasePending) throw new Error("history_busy");
  clearingThread = true;
  historyClearPending = performThreadClear(characterId, scope).finally(() => {
    clearingThread = false; historyClearPending = null; updateComposerAvailability();
  });
  updateComposerAvailability();
  return historyClearPending;
}
let clearingThread = false;
async function performThreadClear(characterId, scope) {
  const check = historyClearFence(historyWriterToken(), scope);
  check();
  const through = await host.background?.clear(scope, characterId, check);
  check();
  if (externalRequestBusy() || groupNetworkBusy) throw Error("history_busy");
  const acknowledge = readReceipt("thread", characterId), seen = unreadCount(characterId);
  cancelBackgroundSummaries();
  state.historyEpoch += 1;
  for (const thread of state.threads.values()) if (thread.characterId !== characterId) thread.historyEpoch = state.historyEpoch;
  state.threads.delete(characterId);
  await deleteMessagesForCharacter(characterId);
  await storeDelete("threads", characterId);
  await storeDelete("app_state", dialogueRecordKey(characterId));
  await host.clearActivities([`thread:${characterId}`]);
  state.dialogueByCharacter.delete(characterId);
  state.sceneActionByCharacter.delete(characterId);
  state.sceneByCharacter.delete(characterId);
  for (const key of state.replyDrafts.keys()) if (key.startsWith(`${characterId}:`)) state.replyDrafts.delete(key);
  if (state.selected === characterId) renderReplyDraft();
  for (const key of state.drafts.keys()) if (key.startsWith(`${characterId}:`)) state.drafts.delete(key);
  await persistDrafts();
  await dbGetThread(characterId);
  if (seen) saveUnread(characterId, seen, acknowledge);
  else acknowledge?.();
  if (characterId === state.selected) { restoreDraft(); renderAll(); }
  renderCharacters();
  featureEmit("history-cleared", { streams: [`thread:${characterId}`], scope, through });
  featureEmit("history-changed");
  broadcastHistoryChange();
}
function historyWriterToken() {
  const token = { generation: writerOwnershipGeneration, writerId: state.writerId };
  assertHistoryWriter(token);
  return token;
}
function assertHistoryWriter(token) {
  if (!state.writerOwned || token.generation !== writerOwnershipGeneration || token.writerId !== state.writerId) {
    throw new Error("history_busy");
  }
}
async function mutateHistoryWithWriter(token, mutate, { assertGroupCurrent, requirePersistent = false } = {}) {
  assertHistoryWriter(token);
  const needsDatabase = requirePersistent || state.storageAvailable !== false;
  const db = await openDB();
  assertHistoryWriter(token);
  if (assertGroupCurrent) await assertGroupCurrent();
  assertHistoryWriter(token);
  if (!db) {
    if (needsDatabase) throw new Error("history_storage_required");
    return;
  }
  await new Promise((resolve, reject) => {
    const tx = db.transaction(["threads", "messages", "app_state"], "readwrite");
    let failure = null;
    tx.oncomplete = resolve;
    tx.onerror = tx.onabort = () => reject(failure || tx.error || new Error("history_storage_required"));
    const apply = lease => {
      try {
        assertHistoryWriter(token);
        mutate(tx, lease);
      } catch (error) { failure = error; tx.abort(); }
    };
    if (navigator.locks?.request) apply(null);
    else {
      // Read and clear under the same main-DB transaction: a suspended tab
      // cannot erase records written after another tab took its expired lease.
      const read = tx.objectStore("app_state").get("writer_lease");
      read.onsuccess = () => {
        const lease = read.result;
        if (!lease || lease.owner !== token.writerId || lease.expiresAt <= Date.now()) {
          failure = new Error("history_busy"); tx.abort(); return;
        }
        apply({ key: "writer_lease", owner: token.writerId, expiresAt: Date.now() + 15000 });
      };
    }
  });
  assertHistoryWriter(token);
}
/** Rows restored from a backup or from the visitor's own cloud copy: one transaction, with the same guard as a clear. */
async function writeHistoryRows({ threads = [], messages = [], appState = [], removeThreads = [], removeMessages = [], removeAppState = [] }) {
  const token = historyWriterToken();
  if (messages.length) (await import("/modules/dialogue-history.mjs")).restorePins(threads, messages);
  return mutateHistoryWithWriter(token, tx => {
    for (const [name, rows, gone] of [["threads", threads, removeThreads], ["messages", messages, removeMessages], ["app_state", appState, removeAppState]]) {
      for (const row of rows) tx.objectStore(name).put(row);
      for (const key of gone) tx.objectStore(name).delete(key);
    }
  }, { requirePersistent: true });
}
function clearSingleHistorySafely(assertGroupCurrent, { token = historyWriterToken(), requirePersistent = false } = {}) {
  return mutateHistoryWithWriter(token, (tx, lease) => {
    // The per-space watermark carries no message data. Clearing local history
    // must not re-import the same mail on the next foreground event.
    const cursor = tx.objectStore("app_state").get("account_letter_cursor_v1");
    cursor.onsuccess = () => {
      const after = cursor.result?.after;
      if (Number.isSafeInteger(after) && after > 0)
        tx.objectStore("app_state").put({ key: "account_letter_cursor_v1", after });
    };
    for (const name of ["threads", "messages", "app_state"]) tx.objectStore(name).clear();
    if (lease) tx.objectStore("app_state").put(lease);
  }, { assertGroupCurrent, requirePersistent });
}
/** `local` leaves the cloud copy alone: the visitor is only leaving this device. */
function clearAllHistory({ local = false, scope = historyScope() } = {}) {
  if (clearingThread) return Promise.reject(new Error("history_busy"));
  if (historyClearPending) return historyClearPending;
  if (!state.writerOwned || writerReleasePending || externalRequestBusy()) return Promise.reject(new Error("history_busy"));
  const token = historyWriterToken();
  historyClearPending = performClearAllHistory(token, local, scope).finally(() => { historyClearPending = null; updateComposerAvailability(); });
  updateComposerAvailability();
  return historyClearPending;
}
async function performClearAllHistory(token, local, scope) {
  const acknowledge = local ? null : readReceipt("all");
  const check = historyClearFence(token, scope);
  // Retry a failed/lazy group runtime before promising a cross-database clear.
  if (!await ensureGroupSupport()) throw new Error("group_storage_failed");
  check();
  const through = local ? 0 : await host.background?.clear(scope, "", check);
  check();
  if (groupsRuntime) await mutateHistoryWithWriter(token, tx => {
    check();
    tx.objectStore("app_state").put({ key: "groups_clear_pending", pending: true });
  });
  check();
  await groupsRuntime?.beginClearAll();
  check();
  cancelBackgroundSummaries();
  state.historyEpoch += 1;
  featurePreferenceEpoch += 1;
  if (groupsRuntime) await groupsRuntime.finishClearAll();
  else await clearSingleHistorySafely(null, { token });
  assertHistoryWriter(token);
  state.featurePreferences = {};
  for (const store of Object.values(state.memoryStores)) store.clear();
  state.threads.clear(); state.persistedMessages.clear(); state.worldPackage = "";
  state.dialogueByCharacter.clear(); state.sceneActionByCharacter.clear(); state.sceneByCharacter.clear();
  state.replyDrafts.clear(); renderReplyDraft();
  state.drafts.clear(); state.pinnedCharacters.clear(); state.favoriteStickerIds.clear();
  state.favoriteStickers.clear(); state.recentStickerIds = []; state.rendezvousDismissals.clear();
  if (state.selected) {
    await dbGetThread(state.selected); assertHistoryWriter(token);
    restoreDraft(); await resolvePresence(); assertHistoryWriter(token);
  }
  featureEmit("history-cleared", { all: true, local, scope, through });
  acknowledge?.();
  featureEmit("history-changed");
  broadcastHistoryChange();
  renderAll();
  renderCharacters();
}
// A backup check needs only message keys. Never read chat bodies, save drafts,
// switch to memory storage or advance either database when a read fails.
async function backupMessageIds() {
  const token = historyWriterToken(), epoch = state.historyEpoch, groups = groupsRuntime;
  const ready = () => state.storageAvailable && host.groupHistoryAvailable() && groups === groupsRuntime
    && epoch === state.historyEpoch && !historyOrBackgroundBusy() && !state.cloud?.working;
  if (!ready()) throw Error("history_busy");
  const db = await openDB();
  if (!db) throw Error("history_storage_required");
  const [single, group] = await Promise.all([
    new Promise((resolve, reject) => {
      const tx = db.transaction(["messages", "app_state"], "readonly");
      const ids = tx.objectStore("messages").getAllKeys();
      const clear = tx.objectStore("app_state").get("groups_clear_pending");
      tx.oncomplete = () => clear.result?.pending ? reject(Error("history_busy")) : resolve(ids.result);
      tx.onabort = tx.onerror = () => reject(Error("history_storage_required"));
    }),
    groups?.client.store.messageIds() ?? [],
  ]);
  assertHistoryWriter(token);
  if (!ready()) throw Error("history_busy");
  return { single, group };
}
// Read state is local even when an older backup includes another device's badges.
const portableSettings = rows => rows.map(({ unread, ...row }) => row);
async function exportHistory() {
  await saveDraftNow();
  return portableCopy({
    schema: "project-snow-history-1", databaseVersion: 4, exportedAt: new Date().toISOString(),
    threads: await storeAll("threads"), messages: (await storeAll("messages")).map(message => ({ ...message,
      ...(message.requestSnapshot?.envelope && message.status !== "sent" ? { errorCode: "request_result_unavailable", status: "failed" } : {}),
      requestSnapshot: message.requestSnapshot?.envelope ? null : message.requestSnapshot })),
    appState: portableSettings((await featureModule()).portableFeatureState(await storeAll("app_state"), localPreferences)),
  });
}
async function importHistory(backup) {
  if (!state.writerOwned || historyOrBackgroundBusy()) throw new Error("history_busy");
  const write = featurePreferenceWrite.catch(() => {}).then(async () => {
    cancelBackgroundSummaries();
    await saveDraftNow();
    const db = await openDB();
    if (!db) throw new Error("history_storage_required");
    const features = await featureModule();
    await mergeHistoryDatabase(db, { ...backup, appState: portableSettings(backup.appState),
      messages: backup.messages.map(message => ({ ...message, imported: true,
      ...((message.requestSnapshot?.envelope || plain(message.id).startsWith("user:")) && message.status !== "sent" ? { errorCode: "request_result_unavailable", status: "failed" } : {}),
      requestSnapshot: message.requestSnapshot?.envelope ? null : message.requestSnapshot })) }, normalizeMessage, {
        mergeUiPreferences: features.mergeFeaturePreferences,
        mergeMessage: (old, incoming) => ({ ...old, extraUsage: features.mergeExtraUsage(old.extraUsage, incoming.extraUsage) }),
      });
    const readingPreferences = backup.appState.find(entry => entry.key === "ui_preferences")?.readingPreferences;
    if (snowFeatureLogic) await snowFeatureLogic.reading.importPreferences(readingPreferences);
    else features.importReadingPreferences(localPreferences, readingPreferences);
    await refreshStoredHistory();
    broadcastHistoryChange();
  });
  featurePreferenceWrite = write;
  await write;
}
window.addEventListener("pagehide", event => {
  // A frozen document resumes its original channels, UI and Web Lock.
  if (event.persisted) return;
  groupsRuntime?.close();
  state.writerRelease?.();
  state.writerChannel?.close();
  state.stageWarmController?.abort();
  cancelStageArt();
  clearStagePresentationCache();
});

const WELCOME_KEY = "project-snow-public:welcome:2";
// 按需加载的页面只通过这个对象使用引擎。
// The foreground bridge on a network-only update may arrive after module
// evaluation (Android WebView 91). Keep a single scope and expose it only
// after the installed app has supplied the real capability.
const deviceLetterAccess = {
    scope: phoneScope, commit: saveProactiveMessage, account: readAccount, refreshDay: refreshLetterDay, accountActive: false,
    acquireWriter, openDB,
    idle: () => !writerReleasePending && !reloadingHistory && !composingFields.size && !groupsRuntime?.unresolved,
    writes: () => [draftWriteQueue, featurePreferenceWrite],
    current: () => !leavingSpace && !writerTakeover && !state.changingAccount && !state.staleProactiveWorld &&
      statePackageOrder(state.worldPackage).scheduleDate === localDayKey(),
    effort: () => subscriptionReasoningPayload().reasoning_effort
};
const host = {
  foreground, inboxBubbles, readingRoom, persistUnread, notifyMessage, readReceipt,
  nativeNotifications: ios.available ? enabled => ios.notifications(enabled) : null,
  notificationState: () => ios.notificationState?.(), noticeControls: ios.available ? ios.noticeControls : null,
  get phoneLetters() {
    return phonePage() && !location.search && typeof window.SnowPhone.letterAllowed === "function"
      ? deviceLetterAccess : null;
  },
  wardrobe: () => wardrobe, openWardrobe, homePortrait, hasActivities, openActivities, operationReceipt,
  activityBook: () => activityJournal?.readBook(host),
  clearActivities: streams => activityJournal?.clearActivities(host, streams),
  state, api, storageName, leaveAccountSpace, phoneCursor, conversationHeaders, legacyGuest: () => !!accountSpace?.legacy, v2: (path, options) => dialogueHttp.request(path, options), localPreferences, tabPreferences,
  on: featureOn, emit: featureEmit, go, missingLine, openCharacter, visitCharacter, visitEncounter, openGroup, openDrawer, closeDrawers, openConnect, openFeedback, openTogether, showMessage,
  configured, photoTools, canRecordNotebook, setLine, clearCredential, retentionPolicy, setAccount, loadAccount, recordStatus, confirmHistoryClear, displayError, safeExternalUrl,
  characterById, characterAvatar, avatarMarkup, analystAvatarMarkup, polaroidMarkup, bindAvatarImages, escapeHtml, presenceOf, worldPresence, sceneVisualKey,
  currentThread, currentCharacter, renderBlocksText, wireBlocks, normalizeBlocks, normalizeMessage,
  busy: globalRequestBusy, editingComposer, banner: showBanner, newId: id, configuredProviders: () => (state.config?.providers || []).filter((provider) => providerMode(provider.provider_id) === "api"),
  logic: ensureMemoryLogic, features: ensureFeatures, snapshot: featureSnapshot, groups: () => groupsRuntime, storeAll, storeGet, storePut, saveFeatureState, dbGetThread, dbPutThread,
  saveUiPreferences, saveConversationPreferences, syncReadingSize, syncInterfaceTone, applyMotionPreference, tonePreference, TONE_KEY, currentPeriod, periodNames: PERIOD_NAMES,
  currentMotionLevel, stageMotionTier, setMouth, gameSpeaker, receiveGameReply, finishReceivedPresentation, renderStage, renderTimeline, renderCharacters, movementCatalog, movementInvitationFor, submitUserBlocks, signedPendingRendezvous,
  stickers: { load: loadStickers, catalogue: localStickerSectionValues, matches: stickerMatchesLoadedFilter }, updateComposerAvailability,
  groupHistoryAvailable: () => Boolean(state.config && !groupSupportNotice && !groupsRuntime?.client.store.memory),
  takeOverSession, backupMessageIds,
  exportHistory, importHistory, clearAllHistory, writeHistoryRows, reloadHistory, broadcastHistoryChange, saveWorldPackage, featureModule, messagesOf: characterId => loadMessagePage(characterId, { limit: Number.MAX_SAFE_INTEGER }), deleteCharacterHistory: confirmDeleteCharacter, pruneExpiredMessages, storageBytes, saveDraftNow, cancelBackgroundSummaries,
  authorizeProactive: authorizeDefaultProactive, setProactiveWriting(name) { proactiveWriting = name; renderHomeSoon(); }, unread: unreadCount, here: analystLocation, groupContext, groupDay, renderHome: renderHomeSoon,
  subscription: { enabled: subscriptionEnabled, refresh: refreshSubscriptionStatus, forget: forgetSubscription, supported: subscriptionCombinationSupported, create: createSubscriptionState, store: storeSubscriptionCredential },
  constants: { SUBSCRIPTION_PROVIDER, RELAY_PROVIDER, LOCAL_DEMO_SESSION, WELCOME_KEY, ACCOUNT_LINE, SUBSCRIPTION_EFFORT_LABELS },
};

async function boot() {
  if (letterWorker) {
    if (!host.phoneLetters || location.hash) return;
    const { startLetterWorker } = await import("/modules/phone-letters.mjs");
    return startLetterWorker(host, { takeBootRequest, writer: WRITER_LOCK_NAME, database: dbName,
      setSpace: (space, db) => { accountSpace = space; dbPromise = Promise.resolve(db); }, sessionKey: sessionKey() });
  }
  syncInterfaceTone.start();
  showRoute();
  $("me-avatar").innerHTML = analystAvatarMarkup({ className: "s" });
  const config = await takeBootRequest("/config");
  const inbox = () => loadOptionalModule("/modules/background-letters.mjs").catch(() => false);
  const letterCode = config.accounts?.enabled && config.proactive_messages?.letters?.background ? inbox() : null;
  if (config.group_chat?.enabled || config.group_chat?.gathering_enabled) {
    void Promise.allSettled([import("/ui/groups.js"), import("/modules/group-client.mjs"),
      import("/modules/group-history.mjs"), import("/modules/group-proactive.mjs"), import("/ui/group-composer.js")]);
  }
  let initialAccount = null;
  // Disabling sign-in cannot make the original (possibly claimed) archive public.
  try {
    const [module, account] = await Promise.all([import("/ui/account-space.js"),
      config.accounts?.enabled ? readAccount() : null]);
    initialAccount = account;
    accountSpace = await module.openSpace(account);
    if (ios.available) await ios.session(account, accountSpace.name);
    if (accountSpace.temporary) useMemoryStorage();
    notifyAccount = module.watchSession(async restoring => {
      if (leavingSpace || state.changingAccount) return false;
      if (config.accounts?.enabled && !await loadAccount({ verifyOnly: true })) return false;
      // Browsers without Web Locks use a lease which may expire while frozen.
      if (restoring && state.writerOwned && !navigator.locks?.request && !await tryWriterLease()) {
        // Another tab now owns this archive. Do not flush stale drafts into it.
        state.writerOwned = false;
        writerOwnershipGeneration++;
        window.clearInterval(state.writerRenewTimer);
        state.writerRenewTimer = 0;
        await changeGroupWriter(false);
        $("tab-session-banner").hidden = false;
        updateComposerAvailability();
      }
      return !leavingSpace;
    }, () => leaveAccountSpace());
  } catch {
    // A failed identity read must not expose the last visitor's database.
    showBanner("暂时无法确认登录状态，已保护本机记录。请检查网络后刷新。");
    return;
  }
  await startTabCoordination();
  await openDB();
  // Resume a cross-database clear before displaying either old or new history.
  if (!isPreview(config)) {
    delete config.local_connected;
    delete config.offline_preview;
    delete config.local_wardrobe;
    if (config.group_chat) delete config.group_chat.local_preview;
  }
  const clothing = loadClothing(config);
  await ensureGroupSupport(config.group_chat);
  await migrateBrowserState();
  await pruneExpiredMessages();
  await loadConfig(config, clothing);
  // The account inbox must be ready before an erase or a proactive call.
  const letters = letterCode && await Promise.race([letterCode, delay(2000).then(() => false)]);
  $("me-avatar").innerHTML = analystAvatarMarkup({ className: "s" });
  bindAvatarImages($("me-avatar"));
  if (isPreview(config) && config.group_chat?.local_preview && !configured()) {
    Object.assign(state, { provider: "openai", model: "snow-local-demo", credential: LOCAL_DEMO_SESSION, credentialExpiresAt: Date.now() + 86400000 });
  }
  if (initialAccount) setAccount(initialAccount);
  // Start the welcome and journal code before presence resolution. These
  // imports do not open dialogs or read another user's records.
  if (!configured() && localPreferences.getItem(WELCOME_KEY) !== "seen") void loadOptionalModule("/ui/connect.js").catch(() => {});
  if (hasActivities()) void import("/modules/activity-journal.js").catch(() => {});
  await loadCharacters();
  try { await groupsRuntime?.refresh(); }
  catch { disposeGroupSupport(); groupSupportNotice = "群记录暂时读不出来，单聊可以继续。请刷新后再试。"; }
  $("create-group").hidden = !groupsRuntime?.canCreate?.();
  $("stage-invite").hidden = !groupsRuntime?.canGather?.();
  $("stage-activities").hidden = !hasActivities();
  void loadStageRelease(state.config?.stage_release, state.characters.map(item => item.character_id)).then(release => {
    state.stageRelease = release;
    if (release && currentThread()?.channel === "in_person") renderStage();
  }).catch(() => { state.stageRelease = null; });
  restoreDraft();
  updateComposerAvailability();
  showRoute();
  function startMailbox(module) {
    if (!module || !module.backgroundProtocol(host)) return;
    host.background = module.accountLetters(host, {
      owner: phoneOwner,
      commit: module.inboxWriter(host, { withFeatureWrite, compareMessageCursor, freshReply, renderAll }),
      idle: () => !leavingSpace && !writerTakeover && !writerReleasePending && !reloadingHistory && !historyClearPending,
      bridge: args => { if (window.SnowPhone?.accountLetters === true) phonePost("phoneAccountLetters", args); }
    });
    host.background.install();
  }
  if (letters === false) {
    // Keep manual conversation usable without assuming a missing mailbox means no paid grant.
    if (host.phoneLetters) host.phoneLetters.accountActive = true;
    const stop = () => { throw Error("worker_unavailable"); };
    const paused = host.background = {
      view: () => ({}), publish() {}, wake() {}, pull: () => false, reserve: () => true, set: stop,
      clear(scope) { if (scope.owner) stop(); },
      async refresh() {
        const module = await inbox();
        if (host.background === paused) startMailbox(module);
        return host.background === paused ? {} : host.background.refresh();
      }
    };
    const reconnect = module => { if (host.background === paused) startMailbox(module); };
    void letterCode.then(reconnect);
    window.addEventListener("online", () => { if (host.background === paused) void inbox().then(reconnect); });
    if (initialAccount?.signed_in) showBanner("收件箱未能加载。已有后台许可仍可能计费，请到「通讯线路」重新检查。聊天仍可用。");
  } else startMailbox(letters);
  installDeviceNavigation();
  installIOSLifecycle();
  if (!state.storageAvailable) showBanner("浏览器没有开放本地存储，这次聊天不会保存。");
  if (groupSupportNotice) showBanner(groupSupportNotice);
  if (initialAccount?.signed_in) {
    const mode = accountSpace?.resumeSync(initialAccount);
    if (mode && (initialAccount.records?.enabled || mode === "enable")) {
      void loadOptionalModule("/ui/cloud.js").then(m => m.offerRecords(host, { registering: mode === "enable" }))
        .catch(() => toast("自动同步未完成，请在账号与记录里重试。"));
    }
  }
  if (hasActivities()) {
    try {
      activityJournal = await import("/modules/activity-journal.js");
      await activityJournal.installBook(host);
      if (activityJournal.readBook(host).rounds.some(r => r.kind === "encounter" && r.native)) {
        void import("/ui/encounter.js").then(m => m.installEncounter(host)).catch(() => {});
      }
    } catch { toast("活动手账暂时读不出来，聊天仍可使用。"); }
  }
  void fetchWaitingAnswer();
  settleFirstScreen();
  deferUntilFirstScreenSettled(() => {
    void loadOptionalModule("/ui/web-app.js").then(m => m.startWebApp(host)).catch(() => {});
    if (config.heim_circle?.enabled || config.world_circle?.enabled)
      void loadOptionalModule("/ui/circle-home.js").then(m => m.startCircles(host)).catch(() => {});
    setTimeout(() => { railReady = true; syncContactPhotos(); }, 600);
    if ((config.offline_preview || config.local_connected) && location.hash.startsWith("#home/preview/")) {
      void openLazily("/ui/preview.js", module => module.openPreview(host, null, { gallery: true }));
    }
    void ensureFeatures().then(() => loadOptionalModule("/ui/news.js")).then(module => module.startNews(host)).catch(() => {});
  });
}
boot().catch(error => { if (!letterWorker) showBanner(displayError(error)); });
