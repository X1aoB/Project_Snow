"use strict";

// mac/package.cjs selects one matching Electron distribution per invocation.
// Signing is a separate gated step, never discovered from a builder's keychain.
module.exports = {
  mac: {
    target: [{ target: "dmg", arch: ["arm64", "x64"] }],
    icon: "assets/xiaoji-icon.png",
    category: "public.app-category.social-networking",
    type: "distribution",
    identity: null,
    notarize: false,
    hardenedRuntime: true,
    strictVerify: true,
    preAutoEntitlements: false,
    entitlements: "mac/entitlements.plist",
    entitlementsInherit: "mac/entitlements.plist",
  },
  dmg: {
    artifactName: "Xiaoji-${version}-darwin-${arch}.dmg",
    format: "UDZO",
    sign: false,
    writeUpdateInfo: false,
    contents: [
      { type: "file", x: 130, y: 220 },
      { type: "link", path: "/Applications", x: 410, y: 220 },
    ],
  },
};
