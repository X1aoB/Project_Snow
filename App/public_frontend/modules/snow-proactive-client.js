// The only paid feature. Consent storage contains no raw credentials; durable
// requests never contain credentials. The optional storage hooks are supplied by
// the host so tab retention can use sessionStorage and other retention can use
// localStorage without coupling this module to either global.
const clone = value => structuredClone(value);
const PREFIX = "proactive_request_v1:", LETTER_PREFIX = "letter_request_v1:", NOTICES = ["proactive-cost-2", "proactive-cost-3"];
// The server said no before any model was asked, so there is nothing to look up later.
const REFUSED = new Set(["proactive_quiet", "letter_visit_limit", "letter_cooldown", "letter_already_sent", "letter_in_progress", "proactive_messages_disabled", "invalid_proactive_authorization", "credential_invalid", "rate_limit_exceeded",
  "generation_queue_full", "generation_queue_timeout", "service_draining", "invalid_request", "request_too_large", "provider_not_enabled"]);
const AUTH_KEY = "project-snow-public:proactive-consent:v1", MAX_CONFIRMATION_MS = 7 * 24 * 60 * 60 * 1000;
const LOCAL_NOTICE = "phone-local-cost-1", LOCAL_KEY = "project-snow-public:phone-local-consent:v1";
const DURATION_VALUES = new Set(["tab", "2h", "24h", "3d", "7d"]);
const RETENTION_VALUES = new Set(["tab", "2h", "24h", "3d", "7d", "30d"]);
const fail = reason => ({ ok: false, reason });
const publicRecord = record => record ? { key: record.key, requestId: record.envelope.request_id,
  characterId: record.envelope.character_id, rendezvousId: record.envelope.rendezvous_id,
  status: record.status, createdAt: record.createdAt, usage: clone(record.usage || null), modelCalled: record.modelCalled ?? null } : null;
function safeUsage(value) {
  const fields = Object.fromEntries(["provider_calls", "prompt_tokens", "completion_tokens", "total_tokens"].map(key =>
    [key, Number.isSafeInteger(value?.[key]) && value[key] >= 0 ? value[key] : null]));
  const hit = value?.prompt_cache_hit_tokens, miss = value?.prompt_cache_miss_tokens;
  if (fields.provider_calls !== 0 && [hit, miss].every(n => Number.isSafeInteger(n) && n >= 0)
      && hit + miss > 0 && hit + miss === (value.input_tokens ?? fields.prompt_tokens)) {
    fields.prompt_tokens = hit + miss;
    fields.prompt_cache_hit_tokens = hit;
    fields.prompt_cache_miss_tokens = miss;
  }
  return fields;
}
function receiptFor(record) {
  return { key: `proactive_usage_v1:${record.envelope.request_id}`, requestId: record.envelope.request_id,
    characterId: record.envelope.character_id, createdAt: record.createdAt, source: "proactive_reminder",
    model: record.envelope.model, usage: safeUsage(record.usage), modelCalled: record.modelCalled ?? null, status: record.status };
}

export function createProactiveClient(adapter) {
  // One notice covers everything it describes: version 3 adds messages she sends on her own.
  let NOTICE = NOTICES[0], lettersEnabled = false, letterOperation = null;
  let consent = null, modelIdentity = "", modelSessionId = "", generation = 0, disposed = false;
  let operation = null, serverEnabled = false, defaultEnabled = false;
  let storage = null, storageKind = "", storageLoaded = false, storedAuth = null, expiryTimer = 0;
  let authRetention = "", invalidatedGeneration = -1, contextQueue = Promise.resolve(), storageQueue = Promise.resolve();
  const snapshot = () => adapter.snapshot();
  const token = () => ({ generation, epoch: snapshot().historyEpoch });
  const current = captured => !disposed && captured.generation === generation && captured.epoch === snapshot().historyEpoch
    && snapshot().writerOwned !== false;
  const visible = () => adapter.visible?.() !== false;
  const letterScope = () => adapter.letterScope ? adapter.letterScope() : "guest";
  const savedEnabled = () => adapter.preferences()?.proactivePreferences?.enabled === true;
  const preferences = () => ({ enabled: savedEnabled() && Boolean(consent), requiresConfirmation: !consent,
    serverEnabled, defaultEnabled, noticeVersion: NOTICE, busy: operation !== null,
    duration: consent?.duration ?? null, expiresAt: consent?.expires_at ?? null });
  const emit = () => adapter.emit?.("proactive-changed", preferences());

  function retentionPolicy(value) {
    const configured = typeof adapter.retention === "function" ? adapter.retention(value) : adapter.retention;
    const candidate = configured === undefined || configured === null ? value?.retention : configured;
    return RETENTION_VALUES.has(candidate) ? candidate : "tab";
  }
  function storageKindFor(retention) {
    return retention === "tab" ? "tab" : "local";
  }
  async function storageFor(kind) {
    if (kind === storageKind && storageLoaded) return storage;
    storageKind = kind; storageLoaded = true; storedAuth = null;
    storage = null;
    try {
      if (typeof adapter.storageForRetention === "function") storage = await adapter.storageForRetention(kind);
      else if (typeof adapter.getCredentialStorage === "function") storage = await adapter.getCredentialStorage(kind);
      else if (adapter.storageForRetention && typeof adapter.storageForRetention === "object") {
        storage = adapter.storageForRetention[kind] || null;
      } else if (adapter.getCredentialStorage && typeof adapter.getCredentialStorage === "object") {
        storage = adapter.getCredentialStorage[kind] || null;
      }
    } catch { storage = null; }
    return storage;
  }
  function storageTask(work) {
    const pending = storageQueue.then(work, work);
    storageQueue = pending.catch(() => {});
    return pending;
  }
  async function storageRead(source) {
    if (!source) return null;
    try {
      return await storageTask(async () => {
        if (typeof source.getItem === "function") return source.getItem(AUTH_KEY);
        if (typeof source.load === "function") return source.load(AUTH_KEY);
        if (typeof source.get === "function") return source.get(AUTH_KEY);
        if (typeof source === "object" && typeof source.has === "function") return source.has(AUTH_KEY) ? source.get(AUTH_KEY) : null;
        return null;
      });
    } catch {}
    return null;
  }
  async function storageWrite(source, value) {
    if (!source) return;
    try {
      await storageTask(async () => {
        if (typeof source.setItem === "function") { source.setItem(AUTH_KEY, JSON.stringify(value)); return; }
        if (typeof source.save === "function") { await source.save(AUTH_KEY, clone(value)); return; }
        if (typeof source.set === "function") { await source.set(AUTH_KEY, clone(value)); }
      });
    } catch {}
  }
  async function storageClear(source = storage) {
    if (!source) return;
    try {
      await storageTask(async () => {
        if (typeof source.removeItem === "function") { source.removeItem(AUTH_KEY); return; }
        if (typeof source.delete === "function") { await source.delete(AUTH_KEY); return; }
        // A zero-argument clear() cannot target one record safely.
        if (typeof source.clear === "function" && source.clear.length > 0) await source.clear(AUTH_KEY);
      });
    } catch {}
  }
  function normalizedAuth(value, notice = NOTICE) {
    if (typeof value === "string") {
      try { value = JSON.parse(value); } catch { return null; }
    }
    if (!value || typeof value !== "object" || Array.isArray(value)) return null;
    const session = typeof value.model_session_id === "string" ? value.model_session_id : "";
    const identity = typeof value.model_identity === "string" ? value.model_identity : "";
    const confirmedAt = Number(value.confirmed_at);
    const candidate = value.consent && typeof value.consent === "object" ? value.consent : value;
    const token = typeof candidate.consent_token === "string" ? candidate.consent_token : "";
    const noticeVersion = candidate.notice_version;
    const expiresAt = Date.parse(candidate.expires_at);
    if (!session || !identity || !Number.isFinite(confirmedAt) || confirmedAt <= 0) return null;
    if (!token && value.consent !== null && value.consent !== undefined) return null;
    if (!token) return { model_identity: identity, model_session_id: session, confirmed_at: confirmedAt, consent: null };
    if (noticeVersion !== notice || candidate.model_session_id !== session || !Number.isFinite(expiresAt)) return null;
    const boundedExpiry = Math.min(expiresAt, confirmedAt + MAX_CONFIRMATION_MS);
    if (boundedExpiry <= Date.now()) return null;
    const duration = DURATION_VALUES.has(candidate.duration) ? candidate.duration : "tab";
    return { model_identity: identity, model_session_id: session, confirmed_at: confirmedAt,
      consent: { consent_token: token, notice_version: NOTICE, model_session_id: session, duration,
        expires_at: new Date(boundedExpiry).toISOString() } };
  }
  async function loadAuth(kind) {
    const source = await storageFor(kind);
    if (!source) return null;
    const raw = await storageRead(source), value = normalizedAuth(raw);
    if (!value) {
      if (raw !== null && raw !== undefined) await storageClear(source);
      return null;
    }
    storedAuth = value;
    return value;
  }
  async function clearAuthStorage(source, kind) {
    storedAuth = null;
    const targetKind = kind || storageKind || storageKindFor(retentionPolicy());
    const target = source === undefined ? (storage || await storageFor(targetKind)) : source;
    await storageClear(target);
  }
  function clearExpiryTimer() {
    if (expiryTimer) { clearTimeout(expiryTimer); expiryTimer = 0; }
  }
  function armExpiry(expiresAt) {
    clearExpiryTimer();
    const delay = Date.parse(expiresAt) - Date.now();
    if (!Number.isFinite(delay) || delay <= 0) return;
    expiryTimer = setTimeout(() => {
      expiryTimer = 0;
      if (!consent || Date.parse(consent.expires_at) > Date.now()) return;
      consent = null; modelSessionId = ""; void clearAuthStorage(); emit();
    }, Math.min(delay, 2147483647));
  }
  async function restoreAuth(kind, digest, expectedGeneration) {
    const saved = await loadAuth(kind);
    if (expectedGeneration !== generation || disposed) return null;
    if (saved?.model_identity !== digest) return null;
    modelSessionId = saved.model_session_id;
    consent = saved.consent ? { ...clone(saved.consent), confirmed_at: saved.confirmed_at } : null;
    if (consent) armExpiry(consent.expires_at);
    return saved;
  }
  function persistedConsent() {
    if (!consent || typeof consent.consent_token !== "string" || !consent.consent_token) return null;
    return { consent_token: consent.consent_token, notice_version: NOTICE, model_session_id: modelSessionId,
      duration: DURATION_VALUES.has(consent.duration) ? consent.duration : "tab", expires_at: consent.expires_at };
  }
  async function saveAuth(expectedGeneration = generation) {
    if (expectedGeneration !== generation || !storage || !modelSessionId || !modelIdentity) return;
    const value = { version: 1, model_identity: modelIdentity, model_session_id: modelSessionId,
      confirmed_at: consent?.confirmed_at || storedAuth?.confirmed_at || Date.now(), consent: persistedConsent() };
    await storageWrite(storage, value);
    if (expectedGeneration === generation && !disposed) storedAuth = normalizedAuth(value) || (consent ? value : null);
  }
  async function digestOf(fields) {
    const bytes = new TextEncoder().encode(JSON.stringify(fields));
    return [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(byte => byte.toString(16).padStart(2, "0")).join("");
  }
  const lineDigest = value => digestOf([value.provider, value.model, value.reasoning_effort || null, value.credential]);
  async function contextImpl(characterId) {
    const startedGeneration = generation;
    const value = await adapter.context(characterId);
    if (startedGeneration !== generation || disposed) return { ...value, model_session_id: modelSessionId };
    lettersEnabled = value.letters?.enabled === true && value.letters.notice_version === NOTICES[1];
    NOTICE = lettersEnabled ? NOTICES[1] : NOTICES[0];
    const digest = await lineDigest(value);
    const retention = retentionPolicy(value), kind = storageKindFor(retention), identityChanged = digest !== modelIdentity;
    const retentionChanged = Boolean(authRetention) && retention !== authRetention;
    const forceFresh = invalidatedGeneration === startedGeneration;
    if (identityChanged || retentionChanged || !modelSessionId || forceFresh) {
      const previousIdentity = modelIdentity, previousKind = authRetention, previousStorage = storage;
      modelIdentity = digest; modelSessionId = ""; consent = null; storedAuth = null; clearExpiryTimer(); authRetention = retention;
      const restored = forceFresh || retentionChanged ? null : await restoreAuth(kind, digest, startedGeneration);
      if (startedGeneration !== generation || disposed) return { ...value, model_session_id: modelSessionId };
      if (!restored) {
        const currentStorage = await storageFor(kind);
        await storageClear(currentStorage);
        if (previousStorage && previousStorage !== currentStorage && (previousIdentity || previousKind)) {
          await storageClear(previousStorage);
        }
        if (startedGeneration !== generation || disposed) return { ...value, model_session_id: modelSessionId };
        modelSessionId = crypto.randomUUID(); await saveAuth(startedGeneration);
      } else if (retentionChanged && previousStorage && previousStorage !== storage) {
        await storageClear(previousStorage);
      }
      if (forceFresh && invalidatedGeneration === startedGeneration) invalidatedGeneration = -1;
    }
    defaultEnabled = value.default_enabled === true;
    serverEnabled = value.enabled === true && (lettersEnabled || value.notice_version === NOTICE);
    if (consent && Date.parse(consent.expires_at) <= Date.now()) {
      consent = null; modelSessionId = ""; clearExpiryTimer(); await clearAuthStorage();
      if (startedGeneration !== generation || disposed) return { ...value, model_session_id: modelSessionId };
      modelSessionId = crypto.randomUUID(); await saveAuth(startedGeneration);
    }
    return { ...value, model_session_id: modelSessionId };
  }
  function context(characterId) {
    const pending = contextQueue.then(() => contextImpl(characterId), () => contextImpl(characterId));
    contextQueue = pending.catch(() => {});
    return pending;
  }
  function exclusive(work) {
    if (operation) return Promise.resolve(fail("busy"));
    const pending = Promise.resolve().then(work); operation = pending;
    return pending.finally(() => { if (operation === pending) operation = null; emit(); });
  }
  function invalidate() {
    generation += 1; invalidatedGeneration = generation; consent = null; modelIdentity = ""; modelSessionId = "";
    authRetention = ""; clearExpiryTimer();
    const pending = clearAuthStorage(); emit(); return pending;
  }
  async function refresh() {
    if (disposed) return preferences();
    const captured = token();
    await context(snapshot().selected);
    if (!current(captured)) consent = null;
    emit(); return preferences();
  }
  function enable(options = {}) {
    return exclusive(async () => {
      if (options.acceptedCostNotice !== true) return fail("cost_confirmation_required");
      const captured = token(), value = await context(snapshot().selected);
      if (!current(captured) || !visible()) return fail("inactive");
      if (!serverEnabled) return fail("server_disabled");
      if (!value.ready || !value.credential) return fail("model_required");
      if (options.automatic && (value.default_enabled !== true
          || adapter.preferences()?.proactivePreferences?.enabled === false)) return fail("disabled");
      if (value.default_enabled && !options.automatic) {
        await preference(true);
        if (!current(captured)) return fail("inactive");
      }
      const duration = options.duration === "30d" ? "7d" : DURATION_VALUES.has(options.duration) ? options.duration : "tab";
      const response = await adapter.request("/rendezvous/consent", { method: "POST", body: JSON.stringify({
        provider: value.provider, model: value.model, reasoning_effort: value.reasoning_effort || null,
        credential: value.credential, model_session_id: value.model_session_id,
        notice_version: NOTICE, accepted_cost_notice: true, duration }) });
      if (!current(captured)) return fail("inactive");
      const latest = await context(snapshot().selected);
      if (!current(captured) || latest.model_session_id !== value.model_session_id) return fail("model_changed");
      if (!response?.consent_token || response.notice_version !== NOTICE || response.model_session_id !== value.model_session_id
          || !Number.isFinite(Date.parse(response.expires_at)) || Date.parse(response.expires_at) <= Date.now()) return fail("invalid_response");
      await adapter.savePreferences({ proactivePreferences: { enabled: true } });
      if (!current(captured)) return fail("inactive");
      consent = { ...clone(response), confirmed_at: Date.now() };
      consent.duration = DURATION_VALUES.has(response.duration) ? response.duration : duration;
      const maxExpiry = new Date(consent.confirmed_at + MAX_CONFIRMATION_MS).toISOString();
      if (Date.parse(consent.expires_at) > Date.parse(maxExpiry)) consent.expires_at = maxExpiry;
      armExpiry(consent.expires_at); await saveAuth(); return { ok: true, ...preferences() };
    });
  }
  async function preference(enabled) {
    return adapter.request("/proactive/preference", { method: "POST",
      body: JSON.stringify({ channel: "single", enabled }) });
  }
  async function disable() {
    if (disposed || snapshot().writerOwned === false) return preferences();
    if (defaultEnabled) await preference(false);
    await invalidate();
    if (!disposed && snapshot().writerOwned !== false) await adapter.savePreferences({ proactivePreferences: { enabled: false } });
    return preferences();
  }
  const keyFor = reminder => `${PREFIX}${reminder.dayKey}:${reminder.characterId}:${reminder.rendezvousId}`;
  function validReminder(reminder) {
    const state = snapshot(), world = state.rendezvous;
    if (!reminder?.rendezvousId || reminder.status !== "fired" || reminder.dayKey !== state.localDayKey
        || !world?.authoritative || world.dayKey !== state.localDayKey) return false;
    const active = adapter.activeReminders().find(item => item.id === reminder.id && item.status === "fired"
      && item.rendezvousId === reminder.rendezvousId && item.characterId === reminder.characterId);
    return Boolean(active && world.items.some(item => item.character_id === reminder.characterId
      && item.rendezvous_id === reminder.rendezvousId && item.location_id === reminder.locationId
      && item.schedule_date === state.localDayKey));
  }
  async function retainUnknown(record, captured) {
    if (!current(captured)) return fail("inactive");
    const updated = { ...record, status: "unknown" };
    updated.usageReceipt = receiptFor(updated);
    await adapter.saveState(updated.usageReceipt.key, updated.usageReceipt);
    if (!current(captured)) return fail("inactive");
    await adapter.saveState(record.key, updated);
    adapter.emit?.("usage-saved", clone(updated.usageReceipt));
    return { ok: false, reason: "result_unknown", ...publicRecord(updated) };
  }
  async function accept(response, record, captured) {
    if (!current(captured)) return fail("inactive");
    if (response?.request_id !== record.envelope.request_id || response.character_id !== record.envelope.character_id
        || response.source !== (record.letter ? "letter" : "proactive_reminder") || !["completed", "failed", "unknown"].includes(response.status)) {
      return retainUnknown(record, captured);
    }
    const updated = { ...record, status: response.status, usage: safeUsage(response.usage),
      modelCalled: typeof response.model_called === "boolean" ? response.model_called : null };
    updated.usageReceipt = receiptFor(updated);
    if (response.status === "completed") {
      if (!response.message_id || !Array.isArray(response.content_blocks) || !response.content_blocks.length
          || response.content_blocks.some(block => block?.type !== "message" || typeof block.text !== "string" || !block.text.trim())) {
        return retainUnknown(record, captured);
      }
      await adapter.commit(clone(response), clone(settled(updated)));
    } else {
      await adapter.saveState(updated.usageReceipt.key, updated.usageReceipt);
      if (!current(captured)) return fail("inactive");
      await adapter.saveState(record.key, settled(updated));
    }
    adapter.emit?.("usage-saved", clone(updated.usageReceipt));
    return { ok: response.status === "completed", ...publicRecord(updated) };
  }
  /** A finished letter only needs to be recognised again, not repeated. */
  function settled(record) {
    if (!record.letter || record.status === "unknown") return record;
    const { request_id, character_id, model } = record.envelope;
    return { ...record, envelope: { request_id, character_id, model } };
  }
  async function dispatch(record, captured, authorization, recovery) {
    let result;
    try {
      result = await adapter.request(record.letter ? "/letters" : "/rendezvous/message", { method: "POST", timeoutMs: 180000,
        ...(recovery ? { headers: { "X-Snow-Recovery-Only": "1" } } :
          authorization?.headers ? { redirect: "error", headers: { ...adapter.conversationHeaders?.(record.envelope.character_id), ...authorization.headers } } :
          adapter.conversationHeaders ? { headers: adapter.conversationHeaders(record.envelope.character_id) } : {}),
        body: JSON.stringify({ ...record.envelope, credential: authorization?.credential || "", consent_token: authorization?.consent_token || "" }) });
    } catch (error) {
      const gone = recovery && error?.message === "request_result_unavailable";
      const rejectedLook = !recovery && record.envelope.look_id && error?.message === "invalid_look" &&
        error.httpStatus === 422 && !error.usage;
      if (rejectedLook || record.letter && (gone || REFUSED.has(error?.message))) {
        if (!current(captured)) return fail("inactive");
        await adapter.saveState(record.key, settled({ ...record, status: gone ? "expired" : "failed", modelCalled: gone ? null : false }));
        return fail(error.message);
      }
      // Never generate a second request after an uncertain provider outcome.
      return retainUnknown(record, captured);
    }
    return accept(result, record, captured);
  }
  function send(reminder) {
    return exclusive(async () => {
      const captured = token();
      if (!current(captured) || !visible() || adapter.quiet?.() || !validReminder(reminder)) return fail("inactive");
      if (!savedEnabled() || !consent) return fail("cost_confirmation_required");
      return adapter.withRequest(reminder.characterId, async () => {
        const value = await context(reminder.characterId);
        if (!current(captured) || !visible() || adapter.quiet?.() || !validReminder(reminder)) return fail("inactive");
        if (!serverEnabled) return fail("server_disabled");
        if (!value.ready || !consent || !savedEnabled()) return fail("cost_confirmation_required");
        const key = keyFor(reminder), existing = await adapter.loadState(key);
        if (!current(captured)) return fail("inactive");
        if (existing) return { ok: existing.status === "completed", reason: "recovery_required", ...publicRecord(existing) };
        const record = { key, status: "prepared", dispatched: false, createdAt: Date.now(), envelope: {
          request_id: crypto.randomUUID(), character_id: reminder.characterId, rendezvous_id: reminder.rendezvousId,
        ...adapter.wornLook?.(reminder.characterId),
          segment_id: value.segment_id, state_package: value.state_package, session_context_package: value.session_context_package,
          provider: value.provider, model: value.model, reasoning_effort: value.reasoning_effort || null,
          model_session_id: value.model_session_id, notice_version: NOTICE } };
        await adapter.saveState(key, clone(record));
        const latest = await context(reminder.characterId);
        if (!current(captured) || !visible() || adapter.quiet?.() || !validReminder(reminder) || !consent || !savedEnabled()
            || latest.model_session_id !== value.model_session_id || !serverEnabled) return fail("inactive");
        record.dispatched = true; record.status = "pending";
        await adapter.saveState(key, clone(record));
        const dispatchContext = await context(reminder.characterId);
        if (!current(captured) || !visible() || adapter.quiet?.() || !consent || !savedEnabled() || !validReminder(reminder)
            || !serverEnabled || !dispatchContext.ready || dispatchContext.model_session_id !== value.model_session_id
            || adapter.contextCurrent?.(dispatchContext) === false) return fail("inactive");
        return dispatch(record, captured, { credential: dispatchContext.credential, consent_token: consent.consent_token }, false);
      });
    });
  }
  /** She writes first. Runs beside the visitor's own conversation, one at a time, and is saved before it is sent. */
  // A separate phone client can only read the exact consent issued on the foreground
  // line. Do not call contextImpl here: it can replace a session and arm a timer.
  const phone = adapter.phoneLetter;
  let letterReason = "consent";
  // This is a separate, letters-only grant. Neither the general proactive
  // preference nor a legacy phone permit is a substitute for this decision.
  const localBinding = value => digestOf([LOCAL_NOTICE, letterScope(), value.session, value.retention,
    value.expires, value.provider, value.model, value.reasoning_effort || null, value.credential]);
  const localReady = value => phone?.local === true && !phone.managed() && savedEnabled() && letterScope() &&
    value?.session && value.ready && value.enabled && value.letters?.enabled &&
    value.letters.local_notice_version === LOCAL_NOTICE && value.retention !== "tab" &&
    RETENTION_VALUES.has(value.retention) && value.expires > Date.now() && adapter.contextCurrent(value);
  // The confirmation binds the account session and its revision at the time
  // the cost sheet opens. No model is involved in issuing or retiring it.
  const closingKey = LOCAL_KEY + ":closing";
  const devicePath = "/letters/device/android/";
  const localOwner = session => digestOf([LOCAL_NOTICE, letterScope(), session]);
  const sameSession = session => !!session && phone?.account()?.session_id === session;
  const localHeaders = session => ({ "X-Snow-Record-Session": session, "X-Snow-Phone-Letters": "1" });
  const postLocal = (session, path, body) => {
    if (!sameSession(session)) throw Error("record_session_changed");
    return phone.v2(path, { method: "POST", timeoutMs: 15000, cache: "no-store", redirect: "error",
      headers: localHeaders(session), body: JSON.stringify(body) });
  };
  // A close outlives connectivity. Store only an opaque identifier, account
  // digest and deadline. A wake can finish a close but cannot grant approval.
  let retiring = null;
  function pendingClose() {
    if (phone?.local !== true || phone.cold) return Promise.resolve(true);
    if (retiring) return retiring;
    const session = phone.account()?.session_id, pending = phone.localStorage.getItem(closingKey);
    if (!pending) return Promise.resolve(true);
    if (!session) return Promise.resolve(false);
    const retire = (async () => {
      try {
        const data = JSON.parse(pending);
        if (!data || !Number.isSafeInteger(data.expires) || typeof data.owner !== "string" ||
            typeof data.installation_id !== "string") return false;
        const identity = await localOwner(session);
        if (!sameSession(session) || phone.localStorage.getItem(closingKey) !== pending) return false;
        // A crash can leave the marker and the corresponding permit together.
        const previous = phone.localStorage.getItem(LOCAL_KEY);
        if (previous && JSON.parse(previous).model_session_id === data.installation_id) {
          phone.localStorage.removeItem(LOCAL_KEY);
          if (phone.localStorage.getItem(LOCAL_KEY)) return false;
        }
        if (identity === data.owner && data.expires > Date.now()) {
          const reply = await postLocal(session, devicePath + "revoke", { installation_id:data.installation_id });
          if (reply?.enabled !== false) return false;
        }
        if (sameSession(session) && phone.localStorage.getItem(closingKey) === pending) {
          phone.localStorage.removeItem(closingKey);
          return !phone.localStorage.getItem(closingKey);
        }
      } catch { /* A future active check can reconcile a lost revoke reply. */ }
      return false;
    })();
    retiring = retire;
    return retire.finally(() => { if (retiring === retire) retiring = null; });
  }
  async function prepareLocal(value, current) {
    if (phone?.cold || !localReady(value) || !current() || !await pendingClose()) return null;
    if (!current() || !localReady(value)) return null;
    if (phone.localStorage.getItem(LOCAL_KEY) && !await revokeLocal()) return null;
    const session = value.session, model_session_id = crypto.randomUUID();
    const owner = await localOwner(session), binding = await localBinding(value);
    if (!localReady(value) || !current()) return null;
    const reply = await postLocal(session, devicePath + "challenge", {
      installation_id: model_session_id, provider:value.provider, model:value.model, credential:value.credential });
    if (typeof reply?.nonce !== "string" || !reply.nonce || !localReady(value) || !current()) return null;
    return { session, owner, model_session_id, binding, nonce:reply.nonce };
  }
  async function confirmLocal(value, current, challenge) {
    if (phone?.cold || !challenge || !localReady(value) || !current() ||
        challenge.session !== value.session || challenge.binding !== await localBinding(value)) return false;
    const { session, owner, model_session_id, binding, nonce } = challenge;
    const saved = phone.localStorage;
    if (!localReady(value) || !current() || saved.getItem(closingKey) || saved.getItem(LOCAL_KEY)) return false;
    const pending = JSON.stringify({ installation_id:model_session_id, owner, expires:value.expires });
    saved.setItem(closingKey, pending);
    if (saved.getItem(closingKey) !== pending) return false;
    let approved = false;
    try {
      const result = await postLocal(session, "/rendezvous/consent", {
        provider: value.provider, model: value.model, reasoning_effort: value.reasoning_effort || null,
        credential: value.credential, model_session_id, notice_version: LOCAL_NOTICE, accepted_cost_notice: true,
        local_nonce: nonce, duration: value.retention });
      const expires = Date.parse(result?.expires_at);
      if (result?.notice_version !== LOCAL_NOTICE || result.model_session_id !== model_session_id ||
          result.duration !== value.retention || typeof result.consent_token !== "string" || !result.consent_token ||
          !(expires > Date.now() && expires <= value.expires) || !localReady(value) ||
          !current() || saved.getItem(closingKey) !== pending) return false;
      const token = JSON.stringify({ owner, binding, model_session_id, expires, token:result.consent_token });
      saved.setItem(LOCAL_KEY, token);
      if (saved.getItem(LOCAL_KEY) !== token) return false;
      saved.removeItem(closingKey);
      approved = !saved.getItem(closingKey);
      return approved;
    } finally {
      if (!approved && sameSession(session) && saved.getItem(closingKey) === pending) {
        saved.removeItem(LOCAL_KEY);
        void pendingClose();
      }
    }
  }
  async function localContext(value) {
    if (!localReady(value) || phone.localStorage.getItem(closingKey)) return null;
    try {
      const raw = phone.localStorage.getItem(LOCAL_KEY), grant = JSON.parse(raw || "null");
      if (!grant || !Number.isSafeInteger(grant.expires) || grant.expires > value.expires ||
          !(grant.expires > Date.now()) || typeof grant.token !== "string" || !grant.token ||
          !grant.model_session_id || grant.owner !== await localOwner(value.session) ||
          grant.binding !== await localBinding(value)) return null;
      const binding = await digestOf([grant.binding, grant.model_session_id, grant.expires, grant.token]);
      if (!localReady(value) || raw !== phone.localStorage.getItem(LOCAL_KEY) ||
          phone.localStorage.getItem(closingKey)) return null;
      return { ...value, binding, permitExpires: grant.expires, model_session_id: grant.model_session_id,
        headers:localHeaders(value.session),
        permit: { consent_token: grant.token, notice_version: LOCAL_NOTICE, duration: value.retention } };
    } catch { return null; }
  }
  function revokeLocal(close = null) {
    if (!phone?.local || phone.cold) return Promise.resolve(false);
    const retire = () => {
      const saved = phone.localStorage;
      let grant;
      try { grant = JSON.parse(saved.getItem(LOCAL_KEY) || "null"); } catch { /* Ignore old storage. */ }
      if (grant?.owner && grant.model_session_id && Number.isSafeInteger(grant.expires)) {
        saved.setItem(closingKey, JSON.stringify({
          installation_id:grant.model_session_id, owner:grant.owner, expires:grant.expires }));
      }
      saved.removeItem(LOCAL_KEY);
      return pendingClose();
    };
    if (!close) return retire();
    const alias = typeof phone.localAlias === "function" ? phone.localAlias() : "";
    if (!alias || alias !== close.alias || typeof close.binding !== "string" ||
        typeof close.model_session_id !== "string") return Promise.resolve({state:"mismatch"});
    let grant;
    try { grant = JSON.parse(phone.localStorage.getItem(LOCAL_KEY) || "null"); } catch { grant = null; }
    if (!grant || grant.model_session_id !== close.model_session_id) return Promise.resolve({state:"mismatch"});
    return Promise.resolve(retire()).then(done => ({state: done === true ? "revoked" : "pending"}),
      () => ({state:"pending"}));
  }
  async function phoneContext() {
    const value = phone.line(), kind = storageKindFor(retentionPolicy(value));
    letterReason = "consent";
    if (!value?.ready || !value.enabled || !value.letters?.enabled || value.letters.notice_version !== NOTICES[1] ||
        !savedEnabled() || !value.session || !letterScope()) return null;
    if (phone.managed?.() && value.letters.hosted?.enabled) {
      try {
        const { resolveGrant } = await import("/modules/hosted-phone.mjs");
        const managed = await resolveGrant(phone, value, adapter.preferences());
        if (!adapter.contextCurrent(value)) return null;
        if (managed) return managed;
      } catch (error) {
        letterReason = error.message === "expired" ? "expired" : "unavailable";
        return null;
      }
    }
    if (phone.local && !phone.managed()) return localContext(value);
    if (kind === "tab" && phone.cold) return null;
    const source = await adapter.storageForRetention(kind);
    const saved = normalizedAuth(await storageRead(source), NOTICES[1]);
    if (!saved?.consent || saved.confirmed_at > Date.now() || (phone.cold && saved.consent.duration === "tab") ||
        saved.model_identity !== await lineDigest(value)) return null;
    const binding = await digestOf([letterScope(), value.session, value.retention, value.expires,
      saved.model_identity, saved.model_session_id, saved.confirmed_at, saved.consent.consent_token,
      kind === "tab" || saved.consent.duration === "tab" ? phone.documentId : null]);
    const expires = Math.min(value.expires, Date.parse(saved.consent.expires_at));
    if (!(expires > Date.now()) || !adapter.contextCurrent(value)) return null;
    return { ...value, binding, permitExpires: expires, model_session_id: saved.model_session_id, permit: saved.consent };
  }
  async function inspectLetter() {
    const line = await phoneContext();
    return line ? { binding: line.binding, expires: line.permitExpires,
      persistent: line.managed === true || (line.retention !== "tab" && line.permit.duration !== "tab"),
      ...(line.managed ? { managed: true } : {}) } : null;
  }
  async function recoverPhoneLetter() {
    const captured = token(), id = phone.requestId(), record = await adapter.loadState(LETTER_PREFIX + id);
    if (!record?.letter || record.scope !== letterScope() || record.envelope?.request_id !== id ||
        !["pending", "unknown"].includes(record.status) || !record.dispatched || !record.envelope.state_package ||
        !current(captured) || !phone.allowed()) return fail("inactive");
    return dispatch(record, captured, null, true);
  }
  function letter(characterId, { history = [], localHour = null, stillEligible = () => true } = {}) {
    if (letterOperation) return Promise.resolve(fail("busy"));
    const pending = (async () => {
      const read = phone ? phoneContext : context, allowed = phone ? phone.allowed : visible;
      const captured = token(), value = await read(characterId);
      if (!value || !current(captured) || !allowed() || adapter.quiet?.()) return fail("inactive");
      if (!phone && (!lettersEnabled || !serverEnabled)) return fail("server_disabled");
      if (!stillEligible()) return fail("inactive");
      if (!savedEnabled() || !(phone ? value.permit : consent) || !value.ready) return fail("cost_confirmation_required");
      const requestId = phone ? phone.requestId() : crypto.randomUUID();
      if (phone && (value.binding !== phone.binding() || await adapter.loadState(LETTER_PREFIX + requestId))) return fail("busy");
      const record = { key: LETTER_PREFIX + requestId, letter: true, scope: letterScope(), status: "pending", dispatched: true, createdAt: Date.now(), envelope: {
        request_id: requestId, character_id: characterId, state_package: value.state_package, recent_history: clone(history), ...(Number.isInteger(localHour) ? { local_hour: localHour } : {}),
        provider: value.provider, model: value.model, reasoning_effort: value.reasoning_effort || null, model_session_id: value.model_session_id,
        ...(!phone && adapter.wornLook?.(characterId)),
        notice_version: phone ? value.permit.notice_version === LOCAL_NOTICE ? LOCAL_NOTICE : NOTICES[1] : NOTICE } };
      await adapter.saveState(record.key, clone(record));
      const latest = await read(characterId);
      if (!latest || !current(captured) || !allowed() || adapter.quiet?.() || !(phone ? latest.binding === value.binding : consent) || !savedEnabled() || !stillEligible()
          || latest.model_session_id !== value.model_session_id || latest.state_package !== value.state_package || adapter.contextCurrent?.(latest) === false) {
        if (current(captured)) await adapter.saveState(record.key, settled({ ...record, status: "failed", dispatched: false, modelCalled: false }));
        return fail("inactive");
      }
      return dispatch(record, captured, { ...(latest.managed ? {} : { credential: latest.credential }),
        ...(latest.headers ? { headers: latest.headers } : {}),
        consent_token: (phone ? latest.permit : consent).consent_token }, false);
    })();
    letterOperation = pending;
    return pending.finally(() => { letterOperation = null; });
  }
  /** Ask once for the result of letters whose answer never arrived. This never writes a new one. */
  async function recoverLetters() {
    const scope = letterScope();
    if (!scope) return;
    const records = (await adapter.readLetters?.() || []).filter(record => record?.letter &&
      (record.scope || "guest") === scope && ["pending", "unknown"].includes(record.status) && record.envelope?.state_package);
    for (const record of records) {
      const captured = token();
      if (!current(captured) || !visible() || scope !== letterScope()) return;
      await dispatch(record, captured, null, true);
    }
  }
  async function requests() {
    const captured = token(), records = await adapter.readRequests();
    return current(captured) ? records.filter(record => record?.key?.startsWith(PREFIX) && record.envelope).map(publicRecord) : [];
  }
  function recover(requestId) {
    return exclusive(async () => {
      const captured = token();
      if (!current(captured) || !visible()) return fail("inactive");
      const records = await adapter.readRequests(), record = records.find(item => item.envelope?.request_id === requestId);
      if (!current(captured) || !record?.key?.startsWith(PREFIX)) return fail("missing");
      if (record.status === "completed") return { ok: true, ...publicRecord(record) };
      if (!record.dispatched) return { ...fail("not_dispatched"), ...publicRecord(record) };
      return adapter.withRequest(record.envelope.character_id, () => current(captured) && visible()
        ? dispatch(record, captured, null, true) : fail("inactive"));
    });
  }
  if (phone) return { inspectLetter, recoverPhoneLetter, letter, letterReason: () => letterReason, prepareLocal, confirmLocal, revokeLocal, pendingClose };
  return { preferences, enable, disable, refresh, send, letter, recoverLetters, requests, recover, invalidate, clear: invalidate,
    setPreferences: patch => patch?.enabled === true ? enable(patch) : disable(),
    dispose() { disposed = true; clearExpiryTimer(); void invalidate(); } };
}
