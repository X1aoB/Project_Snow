// Keep the vault and media bridge off browsers and Android. The bridge checks
// the exact app origin and native message port before enabling any capability.
const bridge = globalThis.window?.ProjectSnowIOS ? await import("./ios-bridge.mjs") : null;
export const ios = bridge?.ios || Object.freeze({ available: false });
export const imageAttr = bridge?.pictures?.marker || "src";

export function setImage(img, path) {
  if (bridge?.pictures) return bridge.pictures.set(img, path);
  if (path === null) img.removeAttribute("src");
  else img.src = path;
}
