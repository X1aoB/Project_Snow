/** Windows owner handoff. Not part of the public connector download. */
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';
import { main, FRIENDLY, ConnectorError } from '../public_frontend/downloads/snow-codex-connector.mjs';

const SITE = 'https://snow.xiaob.dev';
const ALLOWED = new Set(['connect', 'poll', 'result'].map(action =>
  SITE + '/public/v1/subscription/connector/' + action));

export function siteFetch(owner, send = fetch) {
  if (!/^[0-9a-f]{64}$/.test(owner)) throw new ConnectorError('invalid_site');
  return (url, init) => {
    if (!ALLOWED.has(url) || init?.method !== 'POST' || init.redirect !== 'error' ||
        init.headers?.Origin !== SITE || init.headers?.['Content-Type'] !== 'application/json') {
      throw new ConnectorError('invalid_site');
    }
    return send(url, { ...init, headers: { ...init.headers, Cookie: '__Host-snow-owner=' + owner } });
  };
}

async function run() {
  if (process.stdin.isTTY || process.argv.length !== 2) throw new ConnectorError('invalid_arguments');
  let raw = '';
  for await (const data of process.stdin) {
    raw += data;
    if (raw.length > 256) throw new ConnectorError('invalid_arguments');
  }
  const handoff = JSON.parse(raw);
  raw = '';
  const fetcher = siteFetch(handoff.gate);
  delete handoff.gate;
  await main(['--site', SITE], { fetcher, askPairing: async () => {
    const code = handoff.code;
    delete handoff.code;
    return code;
  } });
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  run().catch(error => {
    console.error(FRIENDLY[error?.code] || '专属连接没有完成，请检查站点与本机连接器版本。');
    process.exitCode = 1;
  });
}
