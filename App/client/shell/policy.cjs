"use strict";

const path = require("node:path");
const { ORIGIN } = require("./resources.cjs");

const HOME = ORIGIN + "/";
const LOCAL = "snow-desktop://local";
const CHALLENGE = "https://challenges.cloudflare.com";
const PAGES = new Set(["/", "/index.html", "/official/", "/official/index.html", "/privacy/", "/privacy/index.html"]);
const CONNECTOR = HOME + "downloads/snow-codex-connector.mjs";
const EXTERNAL = new Set([
  "https://xiaob.dev/projects/project-snow/", "https://github.com/X1aoB/Project_Snow",
  "https://github.com/X1aoB/Project_Snow/releases", "https://github.com/X1aoB/MyWebsite",
  "https://www.cloudflare.com/turnstile-privacy-policy/", "https://learn.chatgpt.com/docs/auth",
  "https://learn.chatgpt.com/docs/app-server", "https://help.aliyun.com/zh/model-studio/model-pricing",
  "https://bailian.console.aliyun.com/cn-beijing/?tab=model#/api-key",
  "https://platform.openai.com/api-keys", "https://platform.deepseek.com/api_keys",
  "https://bailian.console.aliyun.com/?apiKey=1", "https://open.bigmodel.cn/usercenter/apikeys",
  "https://platform.moonshot.cn/console/api-keys", "https://console.anthropic.com/settings/keys",
  "https://console.x.ai/", "https://aistudio.google.com/app/apikey",
]);

// Keep the historical profile at the parent. Neither Electron's Local State
// nor the persistent partition opens the old loopback preview's database.
function profile(appData) {
  return path.join(appData, "project-snow-desktop", "profiles", "public-v1");
}

function parse(value) {
  try {
    const url = new URL(value);
    if (url.protocol === "https:" && !url.username && !url.password) return url;
  } catch { /* Invalid or opaque URLs are never trusted. */ }
}

function isSite(value, gameOnly = false) {
  const url = parse(value);
  return url?.origin === ORIGIN && !url.search &&
    (gameOnly ? ["/", "/index.html"].includes(url.pathname) : PAGES.has(url.pathname));
}

function challenge(url) {
  return url?.origin === CHALLENGE &&
    (url.pathname.startsWith("/turnstile/") || url.pathname.startsWith("/cdn-cgi/challenge-platform/"));
}

function allowedFrame(value, main) {
  return main ? isSite(value) : value === "about:blank" || challenge(parse(value));
}

function allowedRequest({ url: value, method, resourceType, initiatorOrigin }) {
  if (value.startsWith(LOCAL + "/")) return method === "GET" && !initiatorOrigin?.startsWith("https:");
  if (resourceType === "mainFrame") return method === "GET" && isSite(value);
  if (resourceType === "subFrame") return allowedFrame(value, false);
  if (value.startsWith("data:image/")) return resourceType === "image";
  if (value.startsWith("blob:" + HOME)) return method === "GET";
  const url = parse(value);
  if (challenge(url)) return ["GET", "HEAD", "POST", "OPTIONS"].includes(method);
  if (url?.origin !== ORIGIN || resourceType === "webSocket" || resourceType === "object") return false;
  if (initiatorOrigin && initiatorOrigin !== ORIGIN) return false;
  if (url.pathname.startsWith("/downloads/")) return value === CONNECTOR && method === "GET";
  if (method === "GET" || method === "HEAD") return true;
  return initiatorOrigin === ORIGIN && /^\/public\/v[12]\//.test(url.pathname) &&
    ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"].includes(method);
}

function exportAllowed(urls, name) {
  if (urls.length !== 1 || !name || name.length > 220 || /[\\/:\x00-\x1f\u202a-\u202e\u2066-\u2069]/.test(name)) return false;
  if (urls[0] === CONNECTOR) return name === "snow-codex-connector.mjs";
  return urls[0].startsWith("blob:" + HOME) && /\.(?:json|snow|txt|png|webp|jpe?g)$/i.test(name);
}

function samePage(contents, details, origin = ORIGIN) {
  return contents && !contents.isDestroyed() && details.isMainFrame === true && isSite(contents.getURL(), true) &&
    isSite(details.requestingUrl, true) && parse(origin)?.origin === ORIGIN;
}

function installPermissions(session, owner, supports, confirm) {
  // Session-only permission. A warning about system settings is intentional:
  // a browser permission cannot check Windows Focus Assist or macOS Focus.
  let permitted = false, prompting = false;
  const valid = (contents, details, origin) => contents === owner()?.webContents && samePage(contents, details, origin);
  session.setPermissionCheckHandler((contents, permission, origin, details) =>
    Boolean(valid(contents, details, origin) && (
      permission === "notifications" && permitted && supports() ||
      permission === "clipboard-sanitized-write" && owner().isFocused()
    )));
  session.setPermissionRequestHandler(async (contents, permission, callback, details) => {
    if (!valid(contents, details)) return callback(false);
    if (permission === "clipboard-sanitized-write") return callback(owner().isFocused());
    if (permission !== "notifications" || !supports() || prompting) return callback(false);
    if (permitted) return callback(true);
    if (!owner().isFocused()) return callback(false);
    prompting = true;
    try {
      permitted = Boolean(await confirm(owner()) && valid(contents, details));
    } catch { permitted = false; }
    finally { prompting = false; }
    callback(permitted);
  });
  session.setDevicePermissionHandler(() => false);
  session.setDisplayMediaRequestHandler((_request, respond) => respond({}));
  return () => { permitted = false; };
}

module.exports = { HOME, LOCAL, profile, isSite, allowedFrame, allowedRequest, exportAllowed, installPermissions,
  externalLink: value => EXTERNAL.has(value) };
