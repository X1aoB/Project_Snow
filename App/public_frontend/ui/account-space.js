// One live document owns exactly one set of databases. Keep aliases in IndexedDB:
// clearing localStorage alone must never return a claimed guest archive to the next visitor.
const REGISTRY = "project-snow-public-spaces", ORIGINAL = "project-snow-public";
const OWNER = /^[a-f0-9]{64}$/;
const fresh = () => ":" + Array.from(crypto.getRandomValues(new Uint8Array(16)), x => x.toString(16).padStart(2, "0")).join("");
export function ownerOf(account) {
  if (!account?.signed_in) return "";
  const tag = account.history_scope || account.records?.owner_tag;
  if (!OWNER.test(tag) || (account.records?.owner_tag && tag !== account.records.owner_tag)) throw Error("record_session_changed");
  return tag;
}

function open(name, init) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(name);
    let cancelled = false;
    const timer = setTimeout(() => { cancelled = true; reject(Error("storage_unavailable")); }, 4000);
    request.onupgradeneeded = event => {
      if (init && !cancelled) init(request.result);
      else event.target.transaction.abort();
    };
    request.onsuccess = () => {
      clearTimeout(timer);
      if (cancelled) request.result.close();
      else resolve(request.result);
    };
    request.onerror = request.onblocked = () => {
      clearTimeout(timer);
      cancelled = true;
      if (!init && request.readyState === "done" && request.error?.name === "AbortError") resolve(null);
      else reject(Error("storage_unavailable"));
    };
  });
}

async function earlier() {
  const names = indexedDB.databases ? new Set((await indexedDB.databases()).map(d => d.name)) : null;
  async function inspect(name, read) {
    if (names && !names.has(name)) return null;
    const db = await open(name);
    if (!db) return null;
    try { return await read(db); } finally { db.close(); }
  }
  const old = await inspect(ORIGINAL + "-cloud", db => new Promise((resolve, reject) => {
    if (!db.objectStoreNames.contains("meta")) return resolve(null);
    const tx = db.transaction("meta"), one = tx.objectStore("meta").get("state");
    tx.oncomplete = () => resolve(one.result?.owner || "");
    tx.onabort = () => reject(Error("storage_unavailable"));
  }));
  if (old && !OWNER.test(old)) throw Error("storage_unavailable");
  const hasOld = !!old || (names ? names.has(ORIGINAL) || names.has(ORIGINAL + "-groups") :
    await inspect(ORIGINAL, () => true) || await inspect(ORIGINAL + "-groups", () => true));
  // A pre-upgrade unmarked library can still be exported by its visitor. Never
  // assume the next person who signs in owns it or may upload it automatically.
  return { guest: old ? fresh() : "", legacy: Boolean(hasOld && !old), owners: old ? { [old]: "" } : {} };
}

async function locate(owner, claim) {
  const db = await open(REGISTRY, target => target.createObjectStore("spaces"));
  try {
    const found = await new Promise((resolve, reject) => {
      const tx = db.transaction("spaces"), one = tx.objectStore("spaces").get("directory");
      tx.oncomplete = () => resolve(one.result);
      tx.onabort = () => reject(Error("storage_unavailable"));
    });
    const initial = found ? null : await earlier();
    return await new Promise((resolve, reject) => {
      const tx = db.transaction("spaces", "readwrite"), table = tx.objectStore("spaces"), one = table.get("directory");
      let slot;
      one.onsuccess = () => {
        const directory = one.result || initial;
        if (!directory || !directory.owners) return tx.abort();
        if (owner && !Object.hasOwn(directory.owners, owner)) {
          if (claim === directory.guest && !directory.legacy) {
            directory.owners[owner] = directory.guest;
            directory.guest = fresh();
          } else directory.owners[owner] = fresh();
        }
        const name = owner ? directory.owners[owner] : directory.guest;
        if (typeof name !== "string" || (name && !/^:[0-9a-f]{32}$/.test(name)) ||
            new Set([directory.guest, ...Object.values(directory.owners)]).size !== Object.keys(directory.owners).length + 1) return tx.abort();
        slot = { name, owner, legacy: !owner && directory.legacy };
        table.put(directory, "directory");
      };
      tx.oncomplete = () => resolve(slot);
      tx.onabort = () => reject(Error("storage_unavailable"));
    });
  } finally { db.close(); }
}

// Only the initiating tab may finish a new registration after switching archives.
export function resumeSync(account, mode) {
  if (!account?.signed_in) return "";
  const key = "project-snow-public:sync-after-login:" + ownerOf(account);
  try {
    if (mode) { sessionStorage.setItem(key, JSON.stringify([mode, Date.now()])); return ""; }
    const value = JSON.parse(sessionStorage.getItem(key) || "null");
    sessionStorage.removeItem(key);
    return value && Date.now() - value[1] < 60000 ? value[0] : "";
  } catch { return ""; }
}

export async function openSpace(account) {
  const owner = ownerOf(account);
  let slot;
  try { slot = await locate(owner); }
  catch { slot = { owner, name: fresh(), temporary: true }; }
  return {
    ...slot,
    resumeSync,
    async accepts(next, interactive) {
      const tag = ownerOf(next);
      if (tag === slot.owner) return true;
      if (!tag || slot.owner || !interactive || slot.legacy) return false;
      // The still-open guest workspace may be marked for its FIRST owner.
      // All later visits by any other owner start another document.
      if (!slot.temporary && (await locate(tag, slot.name)).name !== slot.name) return false;
      slot.owner = tag;
      return true;
    },
  };
}

// Publish only a nonce, never the account identifier, on sign-in/out. The next
// document reads its own signed-in identity from the same-origin endpoint.
export function watchSession(recheck, leave) {
  const key = "project-snow-public:session-change";
  let bus = null, suspended = false, generation = 0;
  // Hide a cached document before it freezes. A same-owner return must not
  // re-open the database, reset the composer or start another cloud pull.
  function protect() {
    suspended = true;
    document.documentElement.style.visibility = "hidden";
    document.body.inert = true;
    return ++generation;
  }
  async function verify() {
    const ticket = protect();
    let accepted = false;
    try { accepted = await recheck(true); } catch {}
    if (ticket !== generation) return;
    if (!accepted) { leave(); return; }
    document.body.inert = false;
    document.documentElement.style.visibility = "";
    suspended = false;
  }
  try { bus = new BroadcastChannel(key); bus.onmessage = verify; } catch {}
  addEventListener("storage", e => { if (e.key === key) void verify(); });
  addEventListener("pagehide", e => { if (e.persisted) protect(); });
  addEventListener("pageshow", e => { if (e.persisted) void verify(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && !suspended) void recheck(false); });
  return () => {
    if (bus) bus.postMessage("changed");
    else try { localStorage.setItem(key, fresh()); } catch {}
  };
}
