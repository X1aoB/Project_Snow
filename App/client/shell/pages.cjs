"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { HOME, LOCAL } = require("./policy.cjs");
const { version } = require("../package.json");

const ASSETS = path.join(__dirname, "..", "assets");
const ICON_PATH = path.join(ASSETS, process.platform === "win32" ? "xiaoji-icon.ico" : "xiaoji-icon.png");
const pages = {
  connecting: ["正在连接小吉终端", "正在打开正式站点。你的登录和记录保存在这个桌面版使用的独立空间。"],
  offline: ["暂时连不上小吉终端", "请检查网络、系统时间和代理设置，恢复连接后再试。本机记录和已安装的素材都保留在这里。"],
  resources: ["小吉终端需要修复素材", "部分文件缺失或校验未通过。联网后重试，只校验并修复当前需要的文件。仍无法打开时，请用可信的同版安装包覆盖安装。"],
  interrupted: ["小吉终端意外中断", "请重新连接。刚才发出的消息可能已送达，先核对记录与用量，避免重复发送。"],
};

function localPage(kind) {
  const [title, description] = pages[kind];
  return `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>小吉终端 · 桌面版</title><link rel="stylesheet" href="/screen.css"></head>
<body><main><header><img width="56" height="56" alt="" src="/icon.png">
<div><strong>小吉终端</strong><small>桌面版 v${version}</small></div></header>
<h1>${title}</h1><p>${description}</p>
${kind === "connecting" ? '<progress aria-label="正在连接"></progress>' : `
<a href="${HOME}">重新连接</a>
<details><summary>如何恢复使用？</summary>
<p>断网时不能登录、收信或生成回复。重新连接只打开首页，已发出的请求请先核对记录与用量。</p>
<p>更新出现问题时，退出终端，使用核验过的上一版安装包。保留数据文件和备份，不要先卸载或清空记录。旧本地预览版的记录不会自动合并或上传。</p></details>`}
</main></body></html>`;
}

const css = `
:root{font:16px/1.7 system-ui,"Microsoft YaHei",sans-serif;color:#132e4d;background:#eef4fa}
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px}
main{width:min(510px,100%);padding:clamp(24px,6vw,42px);border-radius:24px;background:white;box-shadow:0 16px 48px #40689216}
header{display:flex;gap:14px;align-items:center}small{display:block;color:#56708d}
h1{line-height:1.3;font-size:clamp(22px,5vw,30px);margin:32px 0 12px}
p{color:#405976;margin:0 0 20px}a{display:inline-block;background:#1254ba;color:#fff;border-radius:12px;text-decoration:none;padding:10px 28px;font-weight:bold}
a:focus-visible,summary:focus-visible{outline:3px solid #55abe9;outline-offset:4px}progress{width:100%}
details{margin-top:25px;border-top:1px solid #dee7ef;padding-top:18px;font-size:14px}
summary{cursor:pointer;color:#1254ba}details p{margin:12px 0 0}
@media(prefers-color-scheme:dark){:root{background:#101c2e;color:#fff}main{background:#182a42}p,small{color:#c1d3e7}summary{color:#97c6ff}details{border-color:#344963}}
`;

function installPages(session) {
  const icons = fs.readFileSync(path.join(ASSETS, "xiaoji-icon.png"));
  const routes = new Map([
    [LOCAL + "/screen.css", ["text/css", css]], [LOCAL + "/icon.png", ["image/png", icons]],
    ...Object.keys(pages).map(kind => [LOCAL + "/" + kind, ["text/html; charset=utf-8", localPage(kind)]]),
  ]);
  session.protocol.handle("snow-desktop", req => {
    const route = routes.get(req.url);
    if (req.method !== "GET" || !route) return new Response(null, { status: 404 });
    return new Response(route[1], { headers: {
      "Content-Type": route[0], "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
      "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    } });
  });
}

module.exports = { installPages, ICON_PATH };
