import config from "./config.mjs";

if (config?.enabled && globalThis.SnowPhone?.letterWorker !== true) {
  import("./bootstrap.mjs").then(({ installAnalytics }) => {
    installAnalytics(config);
    // A slow optional import may finish after the privacy page has opened.
    const settings = document.querySelector("#page-surface #snow-statistics-settings-host");
    if (settings?.childElementCount) settings.hidden = false;
  }).catch(() => { /* Optional statistics must never interrupt the application. */ });
}
