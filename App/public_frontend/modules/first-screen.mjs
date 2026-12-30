// This small module can run while the main application is downloading.
// It may read public catalogues and warm static code, never accounts, local
// records or a provider. The app consumes each early promise at most once.
import "/modules/compatibility.mjs";
import { createHttpClient } from "/modules/runtime.js";
import { loadOptionalModule, loadStyles } from "/ui/dom.js";

export const apiRoot = "/public/v1";
export const publicHttp = createHttpClient(apiRoot);
const initial = new Map();
// An HTML fetch preload would follow a redirect before this policy runs.
const read = path => publicHttp.request(path, { redirect: "error" });
for (const path of ["/config", "/characters"]) {
  const task = read(path);
  task.catch(() => {}); // The consumer still handles the original error.
  initial.set(path, task);
}

export function takeBootRequest(path) {
  const task = initial.get(path);
  initial.delete(path);
  return task || read(path);
}

initial.get("/config").then(config => {
  if (globalThis.SnowPhone?.letterWorker === true) return;
  if (config.wardrobe) {
    void loadOptionalModule("/modules/character-stage/wardrobe-source.mjs")
      .then(module => module.warmWardrobe(config)).catch(() => {});
  }
  if (!config.group_chat?.enabled && !config.group_chat?.gathering_enabled) return;
  // Each module is shared with the normal import. Install groups and resolve
  // an interrupted erase only after checking the visitor and database lease.
  void Promise.allSettled([import("/modules/group-store.mjs"),
    import("/modules/group-backup.mjs"), import("/modules/group-protocol.mjs"),
    loadStyles("/ui/groups.css")]);
}).catch(() => {});
