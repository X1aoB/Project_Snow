"use strict";

// Metadata only. No IPC, access to files, session secrets, or native methods.
if (process.isMainFrame && location.origin === "https://snow.xiaob.dev" &&
    ["/", "/index.html"].includes(location.pathname) && !location.search &&
    !location.username && !location.password) {
  const value = process.argv.findLast(s => s.startsWith("--snow-version="))?.slice("--snow-version=".length);
  if (/^\d+\.\d+\.\d+$/.test(value)) {
    require("electron").contextBridge.exposeInMainWorld("SnowDesktop", {
      v: 1, platform: process.platform, version: value,
    });
  }
}
