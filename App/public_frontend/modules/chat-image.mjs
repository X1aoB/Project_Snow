// Only this module knows the binary framing. No File, URL or image digest
// belongs in a request snapshot, the local history or a replay.
export const imageAccept = "image/jpeg,image/png,image/webp";
const limit = 12 * 1024 * 1024;
const invalid = (code = "image_invalid") => { throw Error(code); };

export function photoSupport(state, group = false) {
  const config = state.config, feature = config?.image_input;
  if (!feature?.enabled || feature.version !== 1 || config.offline_preview || config.simulated_review ||
    (group && !config.group_chat?.versions?.includes(2))) return "hidden";
  if (!state.credential || !state.model || !state.provider) return "connect";
  const route = config.providers?.find(p => p.provider_id === state.provider);
  if (!route || route.image_input_unsupported_models?.includes(state.model)) return "unsupported";
  if (route.image_input_models?.includes(state.model)) return "ready";
  return route.image_input_probe && feature.check ? "check" : "unsupported";
}

function size(width, height) {
  if (width < 1 || height < 1) invalid();
  if (width > 8192 || height > 8192 || width * height > 24000000) invalid("image_too_large");
  return [width, height];
}

// Reject oversized headers before asking a phone to allocate a bitmap.
// The server separately validates the whole file and removes metadata.
export async function pictureSize(file) {
  if (!file?.size || !imageAccept.split(",").includes(file.type)) invalid();
  if (file.size > limit) invalid("image_too_large");
  const data = new DataView(await file.arrayBuffer()), n = data.byteLength;
  const u8 = offset => data.getUint8(offset), u16 = offset => data.getUint16(offset);
  const u32 = offset => data.getUint32(offset);
  const le24 = offset => data.getUint16(offset, true) + (u8(offset+2) << 16);
  if (n < 24) invalid();
  if (file.type === "image/png" && u32(0) === 0x89504e47 && u32(4) === 0x0d0a1a0a &&
    u32(8) === 13 && u32(12) === 0x49484452) {
    for (let i = 8; i + 12 <= n; i += 12 + u32(i)) {
      if (u32(i+4) === 0x6163544c) invalid("image_animated");
      if (u32(i+4) === 0x49444154) return size(u32(16),u32(20));
    }
  }
  if (file.type === "image/webp" && u32(0) === 0x52494646 && u32(8) === 0x57454250 && n >= 30) {
    if (u32(12) === 0x56503858) {
      if (u8(20) & 2) invalid("image_animated");
      return size(le24(24)+1, le24(27)+1);
    }
    if (u32(12) === 0x56503820) return size(data.getUint16(26,true) & 16383, data.getUint16(28,true) & 16383);
    if (u32(12) === 0x5650384c && u8(20) === 0x2f) {
      const dims = data.getUint32(21,true);
      return size((dims & 16383)+1, ((dims >>> 14) & 16383)+1);
    }
  }
  if (file.type === "image/jpeg" && u16(0) === 0xffd8) {
    let p=2;
    while (p+3<n && u8(p)===255) {
      while (p<n && u8(p)===255) p++;
      if (p+2>=n) invalid();
      const marker = u8(p++), length = u16(p);
      if (length < 2 || p + length > n || marker === 0xda || marker === 0xd9) invalid();
      if ([0xc0,0xc1,0xc2].includes(marker) && length >= 8) return size(u16(p+5), u16(p+3));
      p += length;
    }
  }
  invalid();
}

export function photoPacket(route, json, file) {
  if (!["v1","v2","group"].includes(route) || !file?.size || file.size > limit) invalid();
  const header = new TextEncoder().encode(json);
  if (header.length > (route === "group" ? 2*1024*1024 : 65536)) invalid("request_too_large");
  return { endpoint:"/public/v2/chat/image/stream", body:new Blob([header,file]), headers:{
    "Content-Type":"application/octet-stream", "X-Snow-Chat-Route":route,
    "X-Snow-Envelope-Bytes":String(header.length), "X-Snow-Image-Consent":"1" } };
}
