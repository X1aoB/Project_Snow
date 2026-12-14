// Same-origin module worker; no network, storage, or runtime imports.
self.onmessage = event => {
  try { self.postMessage({value:JSON.parse(new TextDecoder().decode(event.data))}); }
  catch { self.postMessage({error:'stage_skeleton_json'}); }
};
