// Presentation metadata only. Native permissions and account ownership are
// checked at their respective trust boundaries.
export function desktopName(win = globalThis.window) {
  const info = win?.SnowDesktop;
  if (info?.v !== 1 || typeof info.version !== "string" || !/^\d+\.\d+\.\d+$/.test(info.version)) return "";
  return info.platform === "win32" ? "Windows" : info.platform === "darwin" ? "macOS" : "";
}

export function clientDevice(host, win = globalThis.window) {
  const name = desktopName(win);
  if (name) return { platform: "desktop", device: name + " · 小吉终端" };
  if (host?.phoneLetters) return { platform: "android", device: "Android · 小吉终端" };
  // Preserve the existing account protocol for WKWebView.
  if (host?.nativeNotifications) return { platform: "web", device: "iOS · 小吉终端" };
  return null;
}
