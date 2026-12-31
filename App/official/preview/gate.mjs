import { createHash, randomBytes, randomInt } from 'node:crypto';
import { createInterface } from 'node:readline/promises';

const APPROVAL_MS = 90_000;
const SESSION_MS = 30 * 60_000;
const STYLE = 'body{margin:18vh auto;width:min(82%,28rem);color:#103760;background:#eff9ff;' +
  'font:1rem/1.8 system-ui}b{display:block;font:bold 2rem monospace;color:#0077c8;letter-spacing:.2em}';
const STYLE_HASH = createHash('sha256').update(STYLE).digest('base64');

export async function confirmInTerminal(id, signal) {
  const terminal = createInterface({ input: process.stdin, output: process.stdout });
  try {
    const answer = await terminal.question(
      '\n请核对浏览器中的申请编号 ' + id + '。一致请按 Enter，不一致请输入 N 再回车。\n',
      { signal });
    return answer === '';
  } finally {
    terminal.close();
  }
}

// One outstanding request per process. The displayed number is only for the
// person at the terminal. It cannot be submitted to the server to grant access.
export function createGate(authorize) {
  let session;
  function clear() {
    if (!session) return;
    clearTimeout(session.timer);
    session.controller.abort();
    session = undefined;
  }

  function requestApproval(res, key) {
    const id = randomInt(100000, 1000000);
    const controller = new AbortController();
    const pending = {
      id, controller, secret: randomBytes(32).toString('hex'),
      approved: false, timer: setTimeout(clear, APPROVAL_MS).unref(),
    };
    session = pending;
    res.setHeader('Set-Cookie', ['/official/', '/downloads/android/'].map(path =>
      key + '=' + pending.secret + '; HttpOnly; SameSite=Strict; Path=' + path +
      '; Max-Age=' + (APPROVAL_MS + SESSION_MS) / 1000));
    Promise.resolve().then(() => authorize(id, controller.signal)).then(result => {
      if (session !== pending) return;
      if (result !== true) return clear();
      clearTimeout(pending.timer);
      pending.approved = true;
      pending.timer = setTimeout(clear, SESSION_MS).unref();
    }, () => {
      if (session === pending) clear();
    });
  }

  function check(req, res, path, reply) {
    const key = 'SnowOfficialPreview' + req.socket.localPort;
    const own = session && req.headers.cookie?.split(/;\s*/).includes(key + '=' + session.secret);
    if (own && session.approved) return true;

    const navigation = path === '/official/' && req.method === 'GET' &&
      req.headers['sec-fetch-dest'] === 'document' && req.headers['sec-fetch-mode'] === 'navigate';
    if (!navigation || !authorize || (session && !own)) {
      reply(res, 403, '此预览仅限已获本机确认的浏览器。');
      return false;
    }
    // A refresh with an expired or rejected cookie must not initiate another
    // prompt automatically. The next manual navigation starts a new request.
    if (!session && req.headers['sec-fetch-site'] !== 'none') {
      reply(res, 403, '预览已结束。请从地址栏重新打开预览。');
      return false;
    }
    if (!session) requestApproval(res, key);
    res.setHeader('Content-Security-Policy', "default-src 'none'; style-src 'sha256-" + STYLE_HASH +
      "'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
    reply(res, 200, '<!doctype html><html lang="zh-CN"><meta charset="utf-8">' +
      '<meta name="viewport" content="width=device-width, initial-scale=1">' +
      '<meta http-equiv="refresh" content="1;url=/official/"><title>小吉终端 · 确认预览</title>' +
      '<style>' + STYLE + '</style>' +
      '<h1>小吉终端</h1><p>本机专属预览 · 申请编号</p><b>' + session.id + '</b>' +
      '<p>请核对启动窗口中的编号。一致时在启动窗口按回车键，此页将自动进入官网。</p>' +
      '<small>90 秒内有效。编号不同请拒绝申请。</small></html>', 'text/html; charset=utf-8');
    return false;
  }
  return { check, clear };
}
