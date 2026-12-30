(() => {
  "use strict";
  const channel = window.webkit?.messageHandlers?.projectSnowIOS;
  const trusted = () => window === window.top && location.origin === "https://snow.xiaob.dev" &&
    ["/", "/index.html"].includes(location.pathname) && !location.username && !location.password && !location.search;
  if (!trusted() || typeof channel?.postMessage !== "function") return;

  const commands = new Set(["ready", "session", "vault", "notifications", "audio", "update", "asset"]);
  async function send(action, args) {
    if (!trusted() || !args || typeof args !== "object" || Array.isArray(args)) return null;
    try {
      const result = await channel.postMessage({ v: 1, action, args });
      return trusted() ? result : null;
    } catch { return null; }
  }
  const fields = value => value && typeof value === "object" && !Array.isArray(value) ? Object.keys(value).sort().join(",") : null;
  function quietArgs(quiet) {
    const time = value => typeof value === "string" && /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value);
    return fields(quiet) === "enabled,end,start,timeZone" && typeof quiet.enabled === "boolean" &&
      time(quiet.start) && time(quiet.end) && quiet.start !== quiet.end &&
      typeof quiet.timeZone === "string" && /^[A-Za-z0-9_+/-]{1,80}$/.test(quiet.timeZone);
  }
  function recordArgs(body) {
    const shape = fields(body);
    if (shape === "" || shape === "enabled" && body.enabled === false ||
        shape === "paused" && body.paused === true) return true;
    if (!["filters", "cursor,filters", "cursor,enabled,filters", "cursor,filters,handoff"].includes(shape)) return false;
    if (shape === "cursor,enabled,filters" && body.enabled !== true) return false;
    if (shape === "cursor,filters,handoff" && (typeof body.handoff !== "string" ||
        !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(body.handoff))) return false;
    if (shape !== "filters" && (typeof body.cursor !== "string" ||
        !/^[a-f0-9]{12}\.(?:0|[1-9][0-9]{0,18})$/.test(body.cursor) ||
        body.cursor.length === 32 && body.cursor.slice(13) > "9223372036854775807")) return false;
    if (fields(body.filters) !== "muted,quiet") return false;
    const { muted, quiet } = body.filters;
    return Array.isArray(muted) && muted.length <= 512 && new Set(muted).size === muted.length &&
      muted.every(id => typeof id === "string" && /^[A-Za-z0-9_-]{1,56}$/.test(id)) && quietArgs(quiet);
  }
  async function localLetters(args) {
    const shape = fields(args);
    if (shape === "") {
      const value = await send("localLetters", {});
      return fields(value) === "available,enabled,expiresAt,pending,reason" &&
        ["available","enabled","pending"].every(k => typeof value[k] === "boolean") &&
        Number.isSafeInteger(value.expiresAt) && value.expiresAt >= 0 &&
        ["off","ready","system","line","revoked","expired","pending","clock"].includes(value.reason) ? value : null;
    }
    if (shape === "enabled" && args.enabled === false)
      return await send("localLetters", { enabled:false }) === true;
    if ((shape !== "quiet" && !(shape === "enabled,quiet" && args.enabled === true)) || !quietArgs(args.quiet))
      return false;
    const { enabled, start, end, timeZone } = args.quiet;
    if (timeZone !== "local") {
      try { new Intl.DateTimeFormat("en", {timeZone}); } catch { return false; }
    }
    const quiet = { enabled, start, end, timeZone };
    return await send("localLetters", shape === "quiet" ? { quiet } : { enabled:true, quiet }) === true;
  }
  async function call(action, args = {}) {
    if (action === "localLetters") return localLetters(args);
    if (action === "takeNotice") {
      if (!args || typeof args !== "object" || Array.isArray(args) || Object.keys(args).join() !== "ticket" ||
          typeof args.ticket !== "string" || !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(args.ticket))
        return null;
      return send(action, { ticket: args.ticket });
    }
    if (action === "records") return recordArgs(args) ? send(action, args) : null;
    if (action === "noticeState" || action === "reminder") {
      if (!args || typeof args !== "object" || Array.isArray(args)) return null;
      const keys = Object.keys(args);
      if (action === "noticeState") return keys.length === 0 ? send(action, {}) : null;
      if (keys.length !== 1) return false;
      if (keys[0] === "enabled" && typeof args.enabled === "boolean")
        return await send(action, { enabled: args.enabled }) === true;
      if (keys[0] === "at" && Number.isSafeInteger(args.at) && args.at >= 0)
        return await send(action, { at: args.at }) === true;
      return false;
    }
    return commands.has(action) ? send(action, args) : null;
  }

  // Keep local exports out of the generic command API. The native controller
  // asks the user before accepting bytes and alone owns the picker and paths.
  const formats = new Map([
    ["text/plain", "txt"], ["text/plain;charset=utf-8", "txt"], ["application/json", "json"],
    ["image/png", "png"], ["application/octet-stream", "snow"],
  ]);
  // Foundation may escape every slash in Base64. Stay below the 24 KiB
  // argument limit even when the entire chunk contains 0xff.
  const chunk = 8 * 1024;
  let exporting = false;
  async function saveFile(blob, name) {
    if (exporting || !trusted() || !(blob instanceof Blob) || typeof name !== "string") return "failed";
    const ext = formats.get(blob.type);
    if (!ext || !name.endsWith("." + ext) || name.length > 255 || /[\\/\x00-\x1f\x7f]/.test(name) ||
        !Number.isSafeInteger(blob.size) || blob.size < 1 || blob.size > 80 * 1024 * 1024 + (ext === "snow" ? 51 : 0))
      return "failed";
    const stem = Array.from(name.slice(0, -ext.length - 1).replace(/[^\p{L}\p{N} _-]/gu, "_").trim())
      .slice(0, 60).join("").trim() || "小吉终端";
    const mime = blob.type.split(";")[0];
    let id;
    exporting = true;
    try {
      const ticket = await send("export", { op: "begin", name: stem + "." + ext, mime, size: blob.size });
      if (ticket === "cancelled") return ticket;
      if (typeof ticket !== "string" || !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(ticket))
        return "failed";
      id = ticket;
      for (let offset = 0; offset < blob.size; offset += chunk) {
        const data = new Uint8Array(await blob.slice(offset, offset + chunk).arrayBuffer());
        const encoded = btoa(String.fromCharCode(...data));
        if (await send("export", { op: "write", id, offset, encoded }) !== true) return "failed";
      }
      const result = await send("export", { op: "finish", id });
      if (result !== "saved" && result !== "cancelled" && !(result === "shared" && ext === "png")) return "failed";
      id = null;
      return result;
    } catch { return "failed"; }
    finally {
      if (id) await send("export", { op: "abort", id });
      exporting = false;
    }
  }

  async function read(path, image) {
    if (typeof path !== "string" || path.length > 378 || path.includes("..") ||
        !/^\/(?:assets|media|spine-stage|wardrobe|shared\/brand)\/(?:[\w-][\w.-]*\/)*[\w-][\w.-]*\.(?:webp|png|json|atlas)$/.test(path)) return null;
    const mime = { webp: "image/webp", png: "image/png", atlas: "text/plain", json: "application/json" }[path.split(".").at(-1)];
    if (image && !mime.startsWith("image/")) return null;
    const result = await call("asset", { path });
    if (result?.mime !== mime || typeof result.base64 !== "string" || !result.base64.length ||
        result.base64.length > 22369624 || result.base64.length % 4) return null;
    if (image) return "data:" + mime + ";base64," + result.base64;
    const raw = atob(result.base64);
    if (raw.length > 16 * 1024 * 1024) return null;
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    return new Response(bytes, { headers: { "Content-Type": mime, "Content-Length": String(bytes.length) } });
  }

  // Serialise byte transfers. Parallel character loads should wait for the
  // local reader instead of turning valid hits into network misses.
  let tail = Promise.resolve();
  function queued(path, image) {
    const result = tail.then(() => read(path, image)).catch(() => null);
    tail = result.then(() => {});
    return result;
  }

  Object.defineProperty(window, "ProjectSnowIOS", {
    value: Object.freeze({
      version: 1, localLetters: true, call, saveFile,
      asset: path => queued(path, false),
      image: path => queued(path, true),
    }),
    configurable: false, enumerable: false, writable: false,
  });
})();
