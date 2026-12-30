// The deployed web client currently downloads local Blobs through anchor.click().
// Keep the site's own save/confirmation behavior. Route only those browser
// downloads to Android, without retrieving a URL or reading app storage.
(() => {
  if (window !== top || location.origin !== "https://snow.xiaob.dev"
      || !["/", "/index.html"].includes(location.pathname)
      || !document.getElementById("chat-app") || !window.SnowNative?.postMessage
      || window.SnowMobileBridge || window.SnowSiteFiles) return;

  const channel = window.SnowNative;
  const files = new Map(), pending = new Map();
  let serial = 1100000000, busy = false;
  const originalCreate = URL.createObjectURL.bind(URL), originalRevoke = URL.revokeObjectURL.bind(URL);
  const types = new Set(["application/json", "text/plain", "image/png", "text/csv", "application/octet-stream"]);
  const reset = url => files.delete(url);

  URL.createObjectURL = object => {
    const url = originalCreate(object);
    if (object instanceof Blob && types.has(object.type.split(";")[0])) {
      // Blob URLs for character art can be long lived. Hold at most the
      // short gap until the web page clicks its download anchor.
      files.set(url, object);
      if (files.size > 12) reset(files.keys().next().value);
      setTimeout(reset, 10000, url);
    }
    return url;
  };
  URL.revokeObjectURL = url => { reset(url); originalRevoke(url); };

  function response(event) {
    try {
      const result = JSON.parse(event.data);
      pending.get(result.id)?.(result.ok === true);
    } catch { /* wait for a valid acknowledgement or time out */ }
  }
  if (channel.addEventListener) channel.addEventListener("message", response);
  else channel.onmessage = response;

  function send(op, args = {}, timeout = 12000) {
    const id = ++serial;
    return new Promise(resolve => {
      const finish = ok => { clearTimeout(timer); pending.delete(id); resolve(ok); };
      const timer = setTimeout(() => finish(false), timeout);
      pending.set(id, finish);
      try { channel.postMessage(JSON.stringify({ v: 1, id, op, args })); }
      catch { finish(false); }
    });
  }

  async function save(blob, name) {
    if (busy) return;
    busy = true;
    let began = false;
    try {
      const mime = blob.type.split(";")[0];
      began = await send("begin", { name, mime, size: blob.size });
      if (!began) throw Error();
      const step = 48 * 1024;
      for (let start = 0; start < blob.size; start += step) {
        const data = new Uint8Array(await blob.slice(start, start + step).arrayBuffer());
        let chunk = "";
        for (let i = 0; i < data.length; i += 4096)
          chunk += String.fromCharCode(...data.subarray(i, i + 4096));
        if (!await send("chunk", {data: btoa(chunk)})) throw Error();
      }
      if (!await send("finish", {}, 300000)) throw Error();
    } catch {
      void send("fileNotSaved");
    } finally {
      if (began) await send("abort");
      busy = false;
    }
  }

  document.addEventListener("click", event => {
    if (event.defaultPrevented || window.SnowMobileBridge) return;
    const anchor = event.target?.closest?.("a[download]");
    if (!anchor || !files.has(anchor.href)) return;
    const blob = files.get(anchor.href);
    reset(anchor.href);
    event.preventDefault();
    void save(blob, anchor.download);
  }, true);
  window.SnowSiteFiles = Object.freeze({
    back() {
      const dialogs = document.querySelectorAll("dialog[open]");
      const dialog = dialogs[dialogs.length - 1];
      if (dialog) {
        if (typeof dialog.requestClose === "function") dialog.requestClose();
        else if (dialog.dispatchEvent(new Event("cancel", { cancelable:true }))) dialog.close();
        return true;
      }
      const target = document.activeElement || document;
      const handled = !target.dispatchEvent(new KeyboardEvent("keydown",
        {key:"Escape", code:"Escape", bubbles:true, cancelable:true}));
      return handled || null;
    }
  });
})();
