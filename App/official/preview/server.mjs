import { once } from 'node:events';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { join } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { loadCandidate } from './files.mjs';
import { prepareMount } from './inventory.mjs';
import { confirmInTerminal, createGate } from './gate.mjs';

const HOST = '127.0.0.1';
const SITE = fileURLToPath(new URL('../site/', import.meta.url));
const DOWNLOADS = '/downloads/android/';
const HTML = 'text/html; charset=utf-8';
const HEADERS = {
  'Cache-Control': 'no-store',
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'Cross-Origin-Resource-Policy': 'same-origin',
  'X-Frame-Options': 'DENY',
  'X-DNS-Prefetch-Control': 'off',
  'Content-Security-Policy': "default-src 'none'; script-src 'self'; img-src 'self'; style-src 'self'; connect-src 'self'; media-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'none'",
};

function reply(res, status, body = '', type = 'text/plain; charset=utf-8') {
  res.writeHead(status, { 'Content-Type': type, 'Content-Length': Buffer.byteLength(body) });
  res.end(body);
}

function allowedSource(req) {
  const authority = HOST + ':' + req.socket.localPort;
  const h = req.headers;
  return h.host === authority &&
    (!h.origin || h.origin === 'http://' + authority) &&
    (!h.referer || h.referer.startsWith('http://' + authority + '/')) &&
    (!h['sec-fetch-site'] || ['same-origin', 'none'].includes(h['sec-fetch-site']));
}

// Single byte ranges allow seeking a future trailer and resuming a local APK.
function getRange(range, size) {
  if (!range) return { start: 0, end: size - 1 };
  const match = /^bytes=(\d*)-(\d*)$/.exec(range);
  if (!match || (!match[1] && !match[2])) return null;
  const start = match[1] ? Number(match[1]) : Math.max(0, size - Number(match[2]));
  const end = match[1] && match[2] ? Math.min(Number(match[2]), size - 1) : size - 1;
  return start <= end ? { start, end } : null;
}

async function streamFile(req, res, { file, info }, type) {
  try {
    const size = Number(info.size);
    const range = req.headers.range;
    const bounds = getRange(range, size);
    res.setHeader('Accept-Ranges', 'bytes');
    if (!bounds) {
      res.setHeader('Content-Range', 'bytes */' + size);
      return reply(res, 416);
    }
    const { start, end } = bounds;
    if (range) res.setHeader('Content-Range', 'bytes ' + start + '-' + end + '/' + size);
    res.writeHead(range ? 206 : 200, { 'Content-Type': type, 'Content-Length': end - start + 1 });
    if (req.method === 'HEAD' || !size) return res.end();
    await pipeline(file.createReadStream({ start, end, autoClose: false }), res);
  } finally {
    await file.close();
  }
}

async function route(req, res, mount, candidate, gate) {
  for (const [key, value] of Object.entries(HEADERS)) res.setHeader(key, value);
  if (!allowedSource(req)) return reply(res, 403);
  if (!['GET', 'HEAD'].includes(req.method)) {
    res.setHeader('Allow', 'GET, HEAD');
    return reply(res, 405);
  }
  const path = req.url.split('?', 1)[0];
  if (path === '/') {
    return reply(res, 200, '<!doctype html><html lang="zh-CN"><meta charset="utf-8">' +
      '<meta name="viewport" content="width=device-width, initial-scale=1">' +
      '<title>小吉终端 · 本地预览</title><p>此处仅提供官网预览，未接入专属游玩服务。</p>' +
      '<a href="/official/">返回官网预览</a></html>', HTML);
  }
  if (path === '/official') {
    res.setHeader('Location', '/official/');
    return reply(res, 308);
  }
  if (!gate.check(req, res, path, reply)) return;
  if (path.startsWith('/official/')) {
    const name = path.slice('/official/'.length) || 'index.html';
    const resource = await mount.open(name);
    if (resource) {
      if (name === 'index.html' && mount.hasFilm) res.setHeader('X-Snow-Film', 'ready');
      if (name === 'stage.js' && !mount.hasStage) res.setHeader('X-Snow-Stage', 'static');
      return streamFile(req, res, resource, resource.type);
    }
  }
  if (candidate && path === DOWNLOADS + 'current.json') {
    const apk = await candidate.openApk();
    await apk.file.close();
    return reply(res, 200, JSON.stringify(candidate.feed), 'application/json; charset=utf-8');
  }
  if (candidate && path === DOWNLOADS + candidate.name) {
    const apk = await candidate.openApk();
    res.setHeader('Content-Disposition', 'attachment; filename="' + candidate.name + '"');
    return streamFile(req, res, apk, 'application/vnd.android.package-archive');
  }
  reply(res, 404);
}

export async function startPreview({ siteDir = SITE, androidDir, port = 0, authorize } = {}) {
  const mount = await prepareMount(siteDir, siteDir === SITE);
  const candidate = await loadCandidate(androidDir).catch(() => null);
  const gate = createGate(authorize);
  const server = createServer((req, res) => {
    route(req, res, mount, candidate, gate).catch(() => {
      if (res.headersSent) res.destroy();
      else reply(res, 404);
    });
  });
  server.once('close', gate.clear);
  server.listen({ host: HOST, port, exclusive: true });
  await once(server, 'listening');
  const url = 'http://' + HOST + ':' + server.address().port + '/official/';
  return { server, url, hasAndroid: Boolean(candidate), hasStage: mount.hasStage };
}

function openBrowser(url) {
  const command = process.platform === 'win32'
    ? [join(process.env.SystemRoot, 'System32', 'rundll32.exe'), 'url.dll,FileProtocolHandler']
    : [process.platform === 'darwin' ? 'open' : 'xdg-open'];
  const child = spawn(command[0], [...command.slice(1), url], { stdio: 'ignore', windowsHide: true });
  child.on('error', () => console.warn('请在浏览器中打开上面的预览地址。'));
  child.unref();
}

async function main() {
  const { values } = parseArgs({ options: {
    port: { type: 'string', default: '0' }, open: { type: 'boolean' }, 'android-dir': { type: 'string' },
  } });
  if (!/^\d{1,5}$/.test(values.port) || Number(values.port) > 65535) throw Error();
  const androidDir = values['android-dir'];
  if (!process.stdin.isTTY || !process.stdout.isTTY) {
    console.error('需要本机交互终端确认预览。');
    process.exitCode = 1;
    return;
  }
  const { url, hasAndroid, hasStage } = await startPreview({ port: Number(values.port), androidDir, authorize: confirmInTerminal });
  console.log(hasStage ? '已核验三位角色的本地舞台资源。' : '未载入完整舞台资源，本次显示静态立绘。');
  console.log('小吉终端 · 本地预览   ' + url + '\n按 Ctrl+C 结束。');
  if (androidDir && !hasAndroid) console.warn('安卓候选未通过校验，下载已关闭。');
  if (hasAndroid) console.log('已映射本地安卓候选，仅供预览。');
  if (values.open) openBrowser(url);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch(() => {
    console.error('无法启动预览。请检查官网文件和端口。');
    console.error('node server.mjs [--port 0] [--android-dir "目录"] [--open]');
    process.exitCode = 1;
  });
}
