// Loopback acceptance driver only. It connects the synthetic line and reads what the page did with its own worker.
// No real account, line, microphone or browser install prompt.
(function () {
  "use strict";
  if (location.hostname !== "127.0.0.1") return;
  const workers = navigator.serviceWorker;
  const probe = window.__snowPwaProbe = { state: "checking", changes: 0, restores: 0, connected: false };
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  addEventListener("pageshow", event => { if (event.persisted) probe.restores += 1; });

  async function connectDemo() {
    const host = window.__projectSnowTest && window.__projectSnowTest.host;
    if (!host || !host.state.characters.length || !window.__projectSnowTest.firstScreenSettled()) return false;
    if (!host.state.credential) {
      const response = await fetch("/__pwa__/demo", { method: "POST", cache: "no-store", credentials: "omit" });
      if (!response.ok) throw new Error("Synthetic line unavailable");
      const demo = await response.json();
      host.setLine({ provider: "deepseek", model: "deepseek-chat", retention: "tab",
        credential: demo.credential, expiresAt: Date.parse(demo.expires_at) });
    }
    return true;
  }
  /** Asks a worker which release it belongs to, without the page's own code. */
  function identify(target) {
    if (!target) return Promise.resolve(null);
    return new Promise(resolve => {
      const pair = new MessageChannel();
      const finish = value => { clearTimeout(timer); pair.port1.close(); resolve(value); };
      const timer = setTimeout(() => finish(null), 3500);
      pair.port1.onmessage = event => finish(event.data.type === "SNOW_VERSION" ? event.data.release : null);
      target.postMessage({ type: "SNOW_VERSION" }, [pair.port2]);
    });
  }
  async function follow() {
    if (!window.isSecureContext || !workers) return "unsupported";
    workers.addEventListener("controllerchange", () => { probe.changes += 1; });
    probe.registered = async () => (await workers.getRegistrations()).length;
    probe.active = () => identify(workers.controller);
    probe.waiting = async () => identify((await workers.getRegistration("/") || {}).waiting);
    const answer = await fetch("/pwa/version.json", { cache: "no-store", credentials: "omit" });
    if (!answer.ok || !(await answer.json()).worker_ready) return "unavailable";
    for (let left = 150; left; left -= 1) {
      if (await probe.registered()) return "ready";
      await wait(100);
    }
    return "missing";
  }
  addEventListener("load", () => {
    follow().then(state => { probe.state = state; }, () => { probe.state = "failed"; });
    void (async () => {
      for (let left = 200; left && !probe.connected; left -= 1) {
        probe.connected = await connectDemo().catch(() => false);
        await wait(100);
      }
    })();
  }, { once: true });
})();
