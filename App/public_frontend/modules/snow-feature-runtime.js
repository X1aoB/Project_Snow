import { createProactiveClient } from "/modules/snow-proactive-client.js";
import { invitationTime } from "/modules/proactive-clock.mjs";

// Browser lifecycle only: when the reader pauses, when reminders are checked, when a due one may be sent.
export async function installFeatureRuntime(logic, adapter) {
  const cleanups = [], listen = (target, type, listener) => {
    target.addEventListener(type, listener); cleanups.push(() => target.removeEventListener(type, listener));
  };
  const on = (type, listener) => cleanups.push(adapter.on(type, listener));
  const safely = action => { void Promise.resolve().then(action).catch(() => {}); };
  const visible = adapter.visible || (() => !document.hidden);
  const proactive = createProactiveClient({ ...adapter, visible, quiet: () => invitationTime(adapter.preferences()).quiet, activeReminders: () => logic.reminders.active() });
  logic.proactive = proactive;
  let typing = false, typingTimer, environmentKey = "";
  function environment() {
    const state = adapter.snapshot(), shell = document.getElementById("chat-app");
    // The visible gathering can have a private text thread in the background.
    const channel = shell?.dataset?.channel || state.channel;
    const hidden = !visible();
    const next = { hidden, modalOpen: Boolean(document.querySelector("dialog[open]")),
      uiHidden: shell?.classList.contains("ui-hidden") || false,
      typing, paused: hidden || channel !== "in_person" || state.writerOwned === false };
    const key = JSON.stringify(next);
    if (key !== environmentKey) { environmentKey = key; logic.reading.environment(next); }
  }
  function reconcile() {
    if (!adapter.suspended?.()) return logic.reminders.reconcile(adapter.snapshot().rendezvous);
  }
  function check() { environment(); safely(reconcile); }
  function wake() { check(); safely(() => proactive.refresh()); }
  listen(document, "visibilitychange", wake); listen(window, "focus", wake);
  listen(document, "input", event => {
    if (!event.target.matches?.("textarea,input,[contenteditable='true']")) return;
    typing = true; clearTimeout(typingTimer); environment();
    typingTimer = setTimeout(() => { typing = false; environment(); }, 700);
  });
  listen(document, "focusout", () => { typing = false; clearTimeout(typingTimer); environment(); });
  const observer = new MutationObserver(environment);
  observer.observe(document.body, { subtree: true, attributes: true, attributeFilter: ["open", "class"] });
  on("surface-changed", environment);
  on("phone-visibility", () => {
    environment();
    if (adapter.suspended?.()) logic.reminders.stop();
    else safely(async () => {
      // Re-check today's world before restarting the original deadlines.
      await reconcile();
      if (!adapter.suspended?.()) await logic.reminders.start();
    });
  });
  on("selected-changed", () => { logic.reading.cancel(); check(); });
  on("channel-changed", () => { logic.reading.cancel(); check(); });
  on("history-changed", () => { proactive.invalidate(); check(); });
  on("world-changed", check);
  on("rendezvous-settled", detail => safely(() => logic.reminders.settle(detail)));
  on("reminder-due", ({ reminder }) => { if (visible()) safely(() => proactive.send(reminder)); });
  const dispose = logic.dispose;
  logic.dispose = () => { clearTimeout(typingTimer); observer.disconnect(); cleanups.forEach(cleanup => cleanup?.());
    proactive.dispose(); dispose(); };
  environment();
  if (!adapter.suspended?.()) await logic.reminders.start();
}
