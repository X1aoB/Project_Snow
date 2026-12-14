import { consumeSteps } from './preparation.mjs';
export const MiB = 1024 * 1024;
// Room for three people and a fourth getting ready, each on her original 2048 page with mipmaps,
// drawn at the screen's own pixel ratio up to 3 (a 4K monitor or a phone). 12-09: no quality cut.
export const TOTAL_LIMIT = 448 * MiB, TEXTURE_LIMIT = 128 * MiB, MAX_PIXELS = 16 * MiB, MAX_DPR = 3;
/** GPU bytes of one square page; a power-of-two page also carries its mipmaps (a third more). */
export const textureEstimate = tier => Math.ceil(tier * tier * 4 * 4 / 3);

// Account retained JS graphs, with cycle/shared-object deduplication. Object overhead is
// an explicit estimate; typed arrays are exact. GL/browser/DOM objects are budgeted separately.
export function retainedBytes(root) {
  return consumeSteps(retainedByteSteps(root));
}
export function* retainedByteSteps(root) {
  const seen = new Set(), skip = new Set(['texture', 'image', 'context', 'gl', 'canvas', 'page']);
  const stack=[root];let bytes=0;
  while(stack.length){
    const value=stack.pop();yield;
    if (value == null) continue;
    if (typeof value === 'number') {bytes+=8;continue;}
    if (typeof value === 'boolean') {bytes+=4;continue;}
    if (typeof value === 'string') {bytes+=16+value.length*2;continue;}
    if (typeof value !== 'object' || seen.has(value)) continue;
    seen.add(value);
    if (ArrayBuffer.isView(value)) {bytes+=32+value.byteLength;continue;}
    if (value instanceof Set) {bytes+=32;for(const item of value){bytes+=8;stack.push(item);}continue;}
    const array=Array.isArray(value);bytes+=array?24:32;
    for(const [key,item] of Object.entries(value))if(!skip.has(key)){bytes+=8+(array?0:key.length*2);stack.push(item);}
  }
  return bytes;
}

export function memoryEstimate({ textureBytes, decodedBytes = textureBytes, cacheBytes = 0, encodedBytes = 0, skeletonBytes = 0, width = 0, height = 0 }) {
  // depth/stencil/MSAA are disabled explicitly: RGBA8 drawing + compositor allowance.
  const canvasBytes = width * height * 8, bufferBytes = 2 * MiB;
  const totalBytes = textureBytes + decodedBytes + cacheBytes + encodedBytes + skeletonBytes + canvasBytes + bufferBytes;
  return { textureBytes, decodedBytes, cacheBytes, encodedBytes, skeletonBytes, canvasBytes, bufferBytes, totalBytes,
    textureLimit: TEXTURE_LIMIT, totalLimit: TOTAL_LIMIT, withinBudget: textureBytes <= TEXTURE_LIMIT && totalBytes <= TOTAL_LIMIT };
}

export function planSurface(base, cssWidth, cssHeight, requestedDpr = 1, maxViewport = [16384, 16384]) {
  const width = Math.max(1, cssWidth), height = Math.max(1, cssHeight);
  const requested = Number.isFinite(requestedDpr) && requestedDpr > 0 ? requestedDpr : 1;
  const fixed = memoryEstimate(base);
  if (!fixed.withinBudget || TOTAL_LIMIT - fixed.totalBytes < 8) throw Error('stage_residency_budget');
  const pixels = Math.min(MAX_PIXELS, Math.floor((TOTAL_LIMIT - fixed.totalBytes) / 8));
  const preferred = Math.min(requested, MAX_DPR, Math.sqrt(MAX_PIXELS / (width * height)), maxViewport[0] / width, maxViewport[1] / height);
  const ratio = Math.min(preferred, Math.sqrt(pixels / (width * height)));
  const pixelWidth = Math.max(1, Math.floor(width * ratio)), pixelHeight = Math.max(1, Math.floor(height * ratio));
  const memory = memoryEstimate({ ...base, width: pixelWidth, height: pixelHeight });
  if (!memory.withinBudget) throw Error('stage_residency_budget');
  return { width: pixelWidth, height: pixelHeight, requestedDpr: requested, effectiveDpr: Math.min(pixelWidth / width, pixelHeight / height),
    resolutionLimited: ratio < requested, budgetLimited: ratio < preferred, memory };
}
