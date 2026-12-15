// The imported collection belongs to the current signed-in administrator, never to the device.
export function privateVoice(host) {
  const me = host.state.account, shelf = me?.private_voice;
  return me?.signed_in && me.session_id && me.account?.role === "admin" && shelf?.expires_ms > Date.now() ? shelf : null;
}
export const hasVoices = host => Boolean(privateVoice(host) || host.state.config?.voice_draw?.characters?.length);
export const hasVoice = (host, id) => Boolean(privateVoice(host)?.voices?.[id] ||
  (host.state.config?.voice_draw?.characters || []).some(item => item.character_id === id));
