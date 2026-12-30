// Used by the application, including packaged WebView 91 entries. Do not
// replace working browser APIs or change the IndexedDB format.
// A name can exist without being callable, for example after a broken shim.
const add = (object, name, value) => {
  if (!object || typeof object[name] === "function") return;
  try { Object.defineProperty(object, name, { configurable: true, writable: true, value }); } catch { /* A locked property stays. */ }
};
function at(offset) {
  const i = Math.trunc(Number(offset) || 0);
  const index = i < 0 ? this.length + i : i;
  return index >= 0 && index < this.length ? this[index] : undefined;
}
function lastIndex(test, receiver) {
  if (typeof test !== "function") throw TypeError("callback required");
  for (let i = this.length - 1; i >= 0; i--) if (test.call(receiver, this[i], i, this)) return i;
  return -1;
}

// Sync copies are needed while constructing retry snapshots. JSON round trips
// would lose undefined, sparse arrays, shared buffers and map entries. Only
// the data shapes the app actually stores are supported.
function copyData(value, options) {
  const seen = new Map();
  const reject = () => { throw new DOMException("Unsupported snapshot value", "DataCloneError"); };
  if (options?.transfer?.length) reject();
  function copy(data) {
    if (typeof data === "function" || typeof data === "symbol") reject();
    if (data === null || typeof data !== "object") return data;
    if (seen.has(data)) return seen.get(data);
    let out;
    if (data instanceof Date) out = new Date(data.getTime());
    else if (data instanceof RegExp) out = new RegExp(data.source, data.flags);
    else if (data instanceof ArrayBuffer) out = data.slice(0);
    else if (data instanceof DataView) out = new DataView(copy(data.buffer), data.byteOffset, data.byteLength);
    else if (ArrayBuffer.isView(data)) out = new data.constructor(copy(data.buffer), data.byteOffset, data.length);
    else if (typeof File !== "undefined" && data instanceof File)
      out = new File([data], data.name, { type: data.type, lastModified: data.lastModified });
    else if (typeof Blob !== "undefined" && data instanceof Blob) out = data.slice(0, data.size, data.type);
    else if (data instanceof Map) {
      out = new Map(); seen.set(data, out);
      for (const [key, item] of data) out.set(copy(key), copy(item));
    } else if (data instanceof Set) {
      out = new Set(); seen.set(data, out);
      for (const item of data) out.add(copy(item));
    } else {
      if (!Array.isArray(data) && Object.getPrototypeOf(data) !== Object.prototype &&
          Object.getPrototypeOf(data) !== null) reject();
      out = Array.isArray(data) ? new Array(data.length) : {};
      seen.set(data, out);
      for (const key of Object.keys(data)) {
        Object.defineProperty(out, key, { value: copy(data[key]), writable: true, enumerable: true, configurable: true });
      }
    }
    seen.set(data, out);
    return out;
  }
  return copy(value);
}

add(Object, "hasOwn", (object, key) => Object.prototype.hasOwnProperty.call(object, key));
add(Array.prototype, "at", at);
add(String.prototype, "at", at);
add(Object.getPrototypeOf(Uint8Array.prototype), "at", at);
add(Array.prototype, "findLastIndex", lastIndex);
add(Array.prototype, "findLast", function (test, receiver) {
  const index = lastIndex.call(this, test, receiver);
  return index < 0 ? undefined : this[index];
});
add(globalThis, "structuredClone", copyData);
if (globalThis.crypto?.getRandomValues) add(crypto, "randomUUID", () => {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
});
if (globalThis.AbortSignal && globalThis.AbortController) {
  add(AbortSignal.prototype, "throwIfAborted", function () {
    if (this.aborted) throw this.reason ?? new DOMException("Aborted", "AbortError");
  });
  add(AbortSignal, "timeout", ms => {
    if (!Number.isSafeInteger(ms) || ms < 0 || ms > 2147483647) throw RangeError("Invalid timeout");
    const controller = new AbortController();
    const reason = new DOMException("Timed out", "TimeoutError");
    setTimeout(() => {
      if (!("reason" in controller.signal)) Object.defineProperty(controller.signal, "reason", { value: reason });
      controller.abort(reason);
    }, ms);
    return controller.signal;
  });
}
if (globalThis.HTMLElement && !("inert" in HTMLElement.prototype)) {
  Object.defineProperty(HTMLElement.prototype, "inert", {
    configurable: true, get() { return this.hasAttribute("inert"); },
    set(on) {
      this.toggleAttribute("inert", !!on);
      if (on && this.contains(document.activeElement)) document.activeElement.blur();
    }
  });
  const stop = e => {
    if (!e.target.closest?.("[inert]")) return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (e.type === "focusin") e.target.blur?.();
  };
  for (const type of ["focusin", "click", "keydown", "beforeinput"]) document.addEventListener(type, stop, true);
}
