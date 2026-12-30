import { PreparationWork } from './preparation.mjs';
import { ios } from '../native-ios.mjs';
import { parseAssetJson } from './parse-json.mjs';
const HASH = /^[a-f0-9]{64}$/;
export async function sha256(bytes) {
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), n => n.toString(16).padStart(2, '0')).join('');
}
export function assetURL(root, path) {
  const base = new URL(root);
  if (!/^https?:$/.test(base.protocol) || !base.pathname.endsWith('/') || base.search || base.hash || base.username || base.password
    || !/^[a-zA-Z0-9_./-]+$/.test(path) || path.startsWith('/') || path.split('/').some(p => !p || p === '.' || p === '..')) throw Error('stage_asset_path');
  const url = new URL(path, base);
  if (url.origin !== base.origin || !url.pathname.startsWith(base.pathname)) throw Error('stage_asset_path');
  return url.href;
}
export async function verifiedBytes(root, file, signal, { fetcher = fetch, timeout = 12000 } = {}) {
  if (!file || !HASH.test(file.sha256) || !Number.isSafeInteger(file.bytes) || file.bytes <= 0 || file.bytes > 16 * 1024 * 1024) throw Error('stage_asset_descriptor');
  const url = assetURL(root, file.path);
  // Never trust bytes merely because they came from the installed bundle.
  // A stale or corrupt copy gets the same size + hash checks as the network.
  if (ios.available && fetcher === fetch && new URL(url).origin === location.origin && !signal?.aborted) {
    const path = new URL(url).pathname;
    const bundle = async (_, { signal: request }) => {
      const stopped = new Promise((_, reject) => {
        const stop = () => reject(new DOMException('Aborted', 'AbortError'));
        if (request.aborted) stop();
        else request.addEventListener('abort', stop, { once: true });
      });
      const local = await Promise.race([ios.asset(path), stopped]);
      if (!local) throw Error('stage_asset_missing');
      return local;
    };
    try { return await verifiedBytes(root, file, signal, { fetcher: bundle, timeout }); }
    catch (error) { if (signal?.aborted) throw error; }
  }
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.addEventListener('abort', abort, { once: true });
  if (signal?.aborted) abort();
  // Concurrent portraits can take longer than 12 s while still receiving
  // data. End a stalled transfer promptly, with a finite ceiling even if
  // a peer keeps dripping data. Neither timer delays the first request.
  let idle = setTimeout(abort, timeout);
  const deadline = setTimeout(abort, timeout * 4);
  let reader;
  try {
    // The private catalog and its hashed files share the site's HttpOnly gate.
    const response = await fetcher(url, { signal: controller.signal, credentials: 'same-origin', redirect: 'error', cache: 'force-cache' });
    if (!response.ok || !response.body || Number(response.headers.get('content-length')) > file.bytes) throw Error('stage_asset_unavailable');
    reader = response.body.getReader();
    const output = new Uint8Array(file.bytes); let offset = 0;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (offset + value.length > file.bytes) throw Error('stage_asset_size');
      output.set(value, offset); offset += value.length;
      if (value.length) {
        clearTimeout(idle);
        idle = setTimeout(abort, timeout);
      }
    }
    if (offset !== file.bytes || await sha256(output) !== file.sha256) throw Error('stage_asset_integrity');
    if (controller.signal.aborted) throw new DOMException('Aborted', 'AbortError');
    return output;
  } finally {
    controller.abort(); await reader?.cancel().catch(() => {});
    clearTimeout(idle); clearTimeout(deadline); signal?.removeEventListener('abort', abort);
  }
}

// Cache encoded verified bytes only. GPU textures/context are always released on roster replacement.
// A timer enforces the 60 s maximum even when no further request arrives.
export class ByteCache {
  constructor({ maxBytes = 32 * 1024 * 1024, ttl = 60000, now = () => performance.now(), schedule = (fn, ms) => setTimeout(fn, ms), cancel = id => clearTimeout(id) } = {}) {
    this.maxBytes = maxBytes; this.ttl = ttl; this.now = now; this.schedule = schedule; this.cancel = cancel;
    this.entries = new Map(); this.bytes = 0; this.timer = null;
  }
  prune() {
    for (const [key, item] of this.entries) if (item.expires <= this.now()) this.drop(key);
  }
  drop(key) { const item = this.entries.get(key); if (item) { this.bytes -= item.bytes.length; this.entries.delete(key); } }
  arm() {
    if (this.timer !== null) this.cancel(this.timer);
    this.timer = null;
    if (this.entries.size) this.timer = this.schedule(() => { this.timer = null; this.prune(); this.arm(); }, Math.max(1, Math.min(...[...this.entries.values()].map(v => v.expires)) - this.now()));
  }
  get(key) {
    this.prune(); const item = this.entries.get(key); if (!item) return null;
    this.entries.delete(key); this.entries.set(key, item); return item.bytes;
  }
  put(key, bytes) {
    this.prune(); this.drop(key); if (bytes.length > this.maxBytes) return;
    while (this.bytes + bytes.length > this.maxBytes) this.drop(this.entries.keys().next().value);
    this.entries.set(key, { bytes, expires: this.now() + this.ttl }); this.bytes += bytes.length; this.arm();
  }
  trim(maxBytes) { while (this.bytes > maxBytes && this.entries.size) this.drop(this.entries.keys().next().value); this.arm(); }
  dispose() { if (this.timer !== null) this.cancel(this.timer); this.timer = null; this.entries.clear(); this.bytes = 0; }
}

export function releaseImage(image) {
  if (typeof image?.close === 'function') image.close();
  else if (image) image.src = '';
}

export async function gpuImage(bytes, type, signal) {
  if (!['image/png', 'image/webp'].includes(type)) throw Error('stage_texture_type');
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  if (typeof createImageBitmap !== 'function') return dataImage(bytes, type, signal);
  // Pre-multiply at decode time. WebGL ignores UNPACK flags for ImageBitmap sources
  // and can upload these pixels without converting the entire atlas on the input thread.
  let bitmap;
  try { bitmap = await createImageBitmap(new Blob([bytes], { type }), { premultiplyAlpha: 'premultiply' }); }
  catch (error) { if (signal.aborted) throw new DOMException('Aborted', 'AbortError'); return dataImage(bytes, type, signal); }
  if (signal.aborted) { bitmap.close(); throw new DOMException('Aborted', 'AbortError'); }
  return bitmap;
}

export function dataImage(bytes, type, signal) {
  if (!['image/png', 'image/webp'].includes(type)) throw Error('stage_texture_type');
  return new Promise((resolve, reject) => {
    const img = new Image(), reader = new FileReader();
    let done = false;
    const finish = (error) => {
      if (done) return; done = true; clearTimeout(timer);
      signal?.removeEventListener('abort', aborted);
      img.onload = img.onerror = reader.onload = reader.onerror = null;
      if (reader.readyState === FileReader.LOADING) reader.abort();
      if (error) { img.src = ''; reject(error); } else resolve(img);
    };
    const aborted = () => finish(new DOMException('Aborted', 'AbortError'));
    const timer = setTimeout(() => finish(Error('stage_image_timeout')), 12000);
    signal?.addEventListener('abort', aborted, { once: true });
    img.decoding = 'async';
    img.onload = () => {
      if (typeof img.decode !== 'function') return finish();
      img.decode().then(() => finish(), () => finish(Error('stage_image_decode')));
    };
    img.onerror = reader.onerror = () => finish(Error('stage_image_decode'));
    reader.onload = () => { img.src = reader.result; };
    if (signal?.aborted) return aborted();
    // Keep decoding and data URL encoding off the input thread. CSP permits data: images.
    reader.readAsDataURL(new Blob([bytes], { type }));
  });
}

export function createAssetSource({ root, characters, cache = new ByteCache(), allowDraft = false, onPreparation = () => {} }) {
  const byId = new Map(characters.map(c => [c.characterId, c]));
  let disposed = false;
  async function read(file, signal) {
    if (disposed || signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    const key = `${assetURL(root, file.path)}:${file.sha256}`;
    const found = cache.get(key); if (found) return found;
    const bytes = await verifiedBytes(root, file, signal);
    if (disposed || signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    cache.put(key, bytes); return bytes;
  }
  return {
    async load(characterId, tier, signal) {
      const character = byId.get(characterId), variant = character?.variants[tier];
      if (!variant || ![1024, 2048].includes(tier)) throw Error('stage_character_unavailable');
      const files = [character.skeleton, variant.atlas, variant.geometry, variant.texture, ...(character.mapping ? [character.mapping] : [])];
      const [skeleton, atlas, geometry, texture, mapping] = await Promise.all(files.map(f => read(f, signal)));
      const preparation=[],work=new PreparationWork({signal,current:()=>!disposed,report:row=>{preparation.push(row);onPreparation({characterId,...row});}});
      const json=await parseAssetJson(skeleton,work);
      const sidecars=await work.run('sidecar_parse',()=>({atlas:new TextDecoder().decode(atlas),geometry:JSON.parse(new TextDecoder().decode(geometry)),
        mapping:mapping?JSON.parse(new TextDecoder().decode(mapping)).expressions:null}));
      return { characterId, tier, skeleton: json, ...sidecars, preparation, texture, textureType: variant.texture.mediaType,
        animation: character.animation, gameId: character.gameId, allowDraft, cache, jsonBytes: skeleton.length,
      };
    },
    dispose() { disposed = true; cache.dispose(); },
  };
}
