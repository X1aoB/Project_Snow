(() => {
  'use strict';

  const stage = document.getElementById('character-stage');
  const still = stage?.querySelector('[data-stage-still]');
  const local = ['http:', 'https:'].includes(location.protocol) &&
    (['127.0.0.1', 'localhost'].includes(location.hostname) ||
    (location.port && location.hostname === 'snow-preview-' + location.port + '.localhost'));
  // Capability only. The host must still authorize each protected resource.
  const bundled = location.origin === 'https://appassets.androidplatform.net' &&
    location.pathname === '/official/' && !location.search &&
    /(?:^|\s)XiaojiOfficialStage\/1$/.test(navigator.userAgent);
  if ((!local && !bundled && location.origin !== 'https://snow.xiaob.dev') ||
      !stage || !still) return;

  function unavailable() {
    document.dispatchEvent(new Event('official:stage-unavailable'));
  }
  const connection = navigator.connection;
  if (!window.WebGLRenderingContext || !window.IntersectionObserver ||
      (!window.createImageBitmap && !window.ImageDecoder) || !window.crypto?.subtle ||
      (navigator.deviceMemory && navigator.deviceMemory <= 1) ||
      connection?.saveData || ['2g', 'slow-2g'].includes(connection?.effectiveType)) return unavailable();

  // Private inputs are packed by stage/prepare.py. Camera coordinates refer to
  // the unscaled rig and stay fixed through the entire smile and breathing loop.
  const roster = [
    { key: 'mia', label: '米娅', camera: [-30, 1270, 2450],
      json: '9ade984449eda692fadc9ef320adff43a138c2bf3741959c8541f84186a42faf',
      webp: 'ac181b1b8a32b65afddfe9f003b9ff193d7622ab0485bae571764543f1cbafcf' },
    { key: 'fenny', label: '芬妮', camera: [-55, 1000, 2550],
      json: '0dffb1d3aa52c6032bf181527e93e369ca672dfcc0e4ac7b9f4240f500459d8d',
      webp: '29312917d76db69e1586b89a0a695360e19a26a4194d3e1777bd453e4c33fcf3' },
    { key: 'tess', label: '苔丝', camera: [-80, 1100, 2540],
      json: '786949a7f4e3e6735e1a748e9808dd51ff575d2e460cfb7139d5e885b27afce2',
      webp: '4a1b51a5eb631ae35a941df4ee6eb0d6fff16ee8b34efd66233bf82a3409ddee' },
  ];
  const reduce = matchMedia('(prefers-reduced-motion: reduce)');
  const low = connection?.effectiveType === '3g' || navigator.deviceMemory <= 2 ||
    navigator.hardwareConcurrency <= 2;
  // Leave room for the extended forearm without changing vertical framing.
  const bounds = 746 / 1024;
  const pageSize = 2048;
  // Draw once per refresh. Devices with a limited GPU reduce pixels, not timing precision.
  const maxHeight = low ? 1024 : navigator.deviceMemory <= 4 ? 1536 : 2160;
  const rotationSeconds = 8;
  const root = new URL('./media/stage/', document.currentScript.src);
  if (root.origin !== location.origin) return;

  // The loader separates a page-local opt-in from ambient site motion.
  let enabled = document.documentElement.hasAttribute('data-stage-motion');
  let visible = false, leaving = false, failed = false, welcomed = false;
  const greeted = new Set();
  const sources = new Map();
  let selected = 0;
  let display, active, loading, frame, transition, last = 0;
  const hello = document.createElement('span');
  hello.className = 'stage-hello';
  hello.textContent = '你好，欢迎回来！';
  hello.hidden = true;
  async function bytes(person, extension, signal) {
    const url = new URL(person.key + '.' + extension, root);
    const response = await fetch(url, { signal, cache: 'no-store', credentials: 'same-origin',
      mode: 'same-origin', redirect: 'error', referrerPolicy: 'no-referrer' });
    const limit = extension === 'webp' ? 720000 : 1100000;
    if (response.status !== 200 || Number(response.headers.get('content-length')) > limit) throw Error();
    const data = await response.arrayBuffer();
    if (signal.aborted || data.byteLength > limit) throw Error();
    const hash = await crypto.subtle.digest('SHA-256', data);
    const hex = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('');
    if (hex !== person[extension]) throw Error();
    return data;
  }

  // Reuse verified bytes across rotations, never three live rigs.
  function source(index) {
    if (sources.has(index)) return sources.get(index).data;
    const person = roster[index];
    const controller = new AbortController();
    const entry = { controller };
    sources.set(index, entry);
    const timeout = setTimeout(() => controller.abort(), 15000);
    entry.data = Promise.all([
      import('./media/stage/spine-webgl-3.8.95.mjs'), import('./media/stage/controller.mjs'),
      bytes(person, 'json', controller.signal), bytes(person, 'webp', controller.signal),
    ]).catch(error => {
      // Keep failures terminal for this document.
      if (sources.get(index) === entry) fallback();
      throw error;
    }).finally(() => clearTimeout(timeout));
    return entry.data;
  }

  async function decode(webp) {
    if (window.createImageBitmap) {
      try {
        return await createImageBitmap(new Blob([webp], { type: 'image/webp' }),
          { premultiplyAlpha: 'premultiply' });
      } catch (error) {
        if (!window.ImageDecoder) throw error;
      }
    }
    // Some WebViews expose the WebCodecs decoder but reject BitmapOptions.
    // Stay on the verified bytes without a second fetch or a blob: URL.
    const decoder = new ImageDecoder({ data: webp, type: 'image/webp' });
    try {
      const { image } = await decoder.decode();
      try {
        if (image.displayWidth !== pageSize || image.displayHeight !== pageSize) throw Error();
        const page = document.createElement('canvas');
        page.width = page.height = pageSize;
        page.getContext('2d').drawImage(image, 0, 0);
        return page;
      } finally { image.close(); }
    } finally { decoder.close(); }
  }

  // The approved full-size page and the mesh geometry now share pixel coordinates.
  function readRig(spine, input, texture) {
    const atlas = new spine.TextureAtlas(input.atlas, key => {
      if (key !== input.page) throw Error();
      return texture;
    });
    texture.setFilters(spine.TextureFilter.MipMapLinearLinear, spine.TextureFilter.Linear);
    // Preserve fine lines when meshes tilt. Leave the default on low-memory devices.
    const { gl } = display;
    const aniso = !low && gl.getExtension('EXT_texture_filter_anisotropic');
    if (aniso) {
      texture.bind();
      gl.texParameterf(gl.TEXTURE_2D, aniso.TEXTURE_MAX_ANISOTROPY_EXT,
        Math.min(2, gl.getParameter(aniso.MAX_TEXTURE_MAX_ANISOTROPY_EXT)));
    }
    for (const region of atlas.regions) {
      region.name = region.name.trim();
      const g = input.regions[region.name];
      if (g.page !== input.page) throw Error();
      Object.assign(region, {
        x: g.xy[0], y: g.xy[1], width: g.size[0], height: g.size[1],
        originalWidth: g.orig[0], originalHeight: g.orig[1],
        offsetX: g.offset[0], offsetY: g.offset[1], rotate: g.rotate, degrees: g.degrees,
      });
      region.u = region.x / pageSize;
      region.v = region.y / pageSize;
      region.u2 = (region.x + (region.rotate ? region.height : region.width)) / pageSize;
      region.v2 = (region.y + (region.rotate ? region.width : region.height)) / pageSize;
    }
    const loader = new spine.AtlasAttachmentLoader(atlas);
    for (const key of ['newMeshAttachment', 'newRegionAttachment']) {
      const load = loader[key];
      loader[key] = (skin, attachment, path) => load.call(loader, skin, attachment, path.trim());
    }
    return new spine.SkeletonJson(loader).readSkeletonData(input.rig);
  }

  function surface() {
    const canvas = document.createElement('canvas');
    const options = { alpha: true, premultipliedAlpha: true,
      antialias: false, depth: false, powerPreference: 'low-power' };
    const gl = canvas.getContext('webgl', options) || canvas.getContext('webgl2', options);
    if (!gl) throw Error();
    canvas.addEventListener('webglcontextlost', () => {
      if (display?.canvas === canvas) fallback();
    });
    canvas.setAttribute('role', 'img');
    stage.append(canvas);
    return { canvas, gl };
  }

  async function prepare(index, signal) {
    const [{ default: spine }, { default: Controller }, json, webp] = await source(index);
    if (signal.aborted) throw Error();
    const input = JSON.parse(new TextDecoder().decode(json));
    const image = await decode(webp);
    let texture;
    try {
      if (signal.aborted || image.width !== pageSize || image.height !== pageSize) throw Error();
      const { gl, canvas } = display;
      // Wait for the next page before dimming. Keep drawing the old actor
      // until the single-canvas handoff, never a blank or double exposure.
      if (active && canvas.animate) {
        const fade = canvas.animate([{ opacity: 1 }, { opacity: reduce.matches ? .9 : .55 }],
          { duration: 120, easing: 'ease-in' });
        signal.addEventListener('abort', () => fade.cancel(), { once: true });
        await fade.finished;
        if (signal.aborted || !playing()) throw Error();
      }
      display.context ||= new spine.webgl.ManagedWebGLRenderingContext(gl);
      display.scene ||= new spine.webgl.SceneRenderer(canvas, display.context, true);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
      texture = new spine.webgl.GLTexture(display.context, image, true);
      const data = readRig(spine, input, texture);
      const skeleton = new spine.Skeleton(data);
      const controller = new Controller(spine, data, input.character);
      controller.apply(skeleton, 0);
      controller.trigger('gentle_smile', 0);
      // A returning character goes straight to the original held smile. Use
      // the same post-reaction settling interval as the product stage.
      const smile = input.character.items.find(item => item.state === 'gentle_smile');
      const time = greeted.has(index) ? smile.duration + .6 : 0;
      return { index, skeleton, controller, texture, time, elapsed: 0 };
    } catch (error) {
      texture?.dispose();
      throw error;
    } finally {
      // Restoration uses the still portrait instead of retaining decoded pages.
      if (image.close) image.close();
      else image.width = image.height = 0;
    }
  }

  // CSS sizes the visible canvas. Avoid a synchronous layout read on every frame.
  let cssHeight = 0;
  const resize = window.ResizeObserver && new ResizeObserver(([entry]) => {
    cssHeight = entry.contentRect.height;
  });
  resize?.observe(stage);

  function draw() {
    const { gl, canvas, scene } = display;
    if (gl.isContextLost()) throw Error();
    const [centre, top, units] = roster[active.index].camera;
    const height = Math.max(1, Math.min(maxHeight,
      Math.round((cssHeight || stage.clientHeight) * Math.min(low ? 2 : 2.75, Math.max(low ? 1 : 1.5, devicePixelRatio)))));
    if (canvas.height !== height || canvas.width !== Math.round(height * bounds)) {
      canvas.height = height;
      canvas.width = Math.round(height * bounds);
    }
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    scene.camera.viewportWidth = units * bounds;
    scene.camera.viewportHeight = units;
    scene.camera.position.set(centre, top - units / 2, 0);
    const state = active.controller.apply(active.skeleton, active.time);
    scene.begin();
    scene.drawSkeleton(active.skeleton, true);
    scene.end();
    if (stage.dataset.phase !== state.phase) stage.dataset.phase = state.phase;
    if (!hello.hidden && active.time >= 3) hello.hidden = true;
  }

  function tick(now) {
    frame = 0;
    if (!active || !playing()) return;
    if (now > last) {
      const delta = last ? Math.min((now - last) / 1000, .1) : 0;
      active.time += delta;
      active.elapsed += delta;
      last = now;
      try { draw(); } catch { return fallback(); }
      if (!loading && active.elapsed >= rotationSeconds && stage.dataset.phase === 'emotion_idle') {
        choose((active.index + 1) % roster.length);
      }
    }
    frame = requestAnimationFrame(tick);
  }

  async function choose(index) {
    if (active) active.elapsed = 0;
    const request = { index, controller: new AbortController() };
    loading = request;
    stage.setAttribute('aria-busy', 'true');
    const timeout = setTimeout(() => {
      if (loading === request) fallback();
    }, 15000);
    try {
      display ||= surface();
      const actor = await prepare(index, request.controller.signal);
      if (loading !== request || !playing()) {
        actor.texture.dispose();
        return;
      }
      const switching = Boolean(active);
      active?.texture.dispose();
      active = actor;
      draw();
      if (switching) {
        transition?.cancel();
        transition = display.canvas.animate?.([{ opacity: reduce.matches ? .9 : .55 }, { opacity: 1 }],
          { duration: 200, easing: 'ease-out' });
      }
      selected = index;
      greeted.add(index);
      const person = roster[index];
      display.canvas.setAttribute('aria-label', person.label + '微笑致意');
      still.setAttribute('aria-hidden', 'true');
      stage.dataset.ready = 'true';
      stage.dataset.character = person.key;
      if (!hello.isConnected) stage.parentElement.append(hello);
      hello.hidden = welcomed;
      welcomed = true;
      last = 0;
      if (!frame) frame = requestAnimationFrame(tick);
    } catch {
      if (loading === request) fallback();
    } finally {
      clearTimeout(timeout);
      if (loading === request) {
        loading = null;
        stage.removeAttribute('aria-busy');
      }
    }
  }

  function stop() {
    cancelAnimationFrame(frame);
    transition?.cancel();
    transition = null;
    frame = last = 0;
    loading?.controller.abort();
    loading = null;
    stage.removeAttribute('aria-busy');
  }

  function release() {
    const old = display;
    display = null;
    stop();
    if (leaving || failed) {
      for (const entry of sources.values()) entry.controller.abort();
      sources.clear();
    }
    delete stage.dataset.ready;
    delete stage.dataset.character;
    delete stage.dataset.phase;
    hello.remove();
    still.removeAttribute('aria-hidden');
    if (!old) return;
    old.canvas.remove();
    active?.texture.dispose();
    active = null;
    old.scene?.dispose();
    old.gl.getExtension('WEBGL_lose_context')?.loseContext();
  }

  function fallback() {
    failed = true;
    release();
    unavailable();
  }

  function playing() {
    return enabled && visible && !failed && !leaving && !document.hidden &&
      !document.querySelector('dialog[open]');
  }

  function sync() {
    if (leaving) return release();
    // A newly reduced preference pauses on the last composited frame.
    if (!enabled) hello.hidden = true;
    if (!playing()) return active ? stop() : release();
    if (active) {
      if (!frame) frame = requestAnimationFrame(tick);
    } else if (!loading) choose(selected);
  }

  document.addEventListener('official:motion', event => {
    enabled = event.detail.stage === true;
    sync();
  });
  document.addEventListener('visibilitychange', sync);
  document.addEventListener('toggle', sync, true);
  document.addEventListener('official:dialog', sync);
  document.addEventListener('close', sync, true);
  window.addEventListener('pagehide', () => { leaving = true; sync(); });
  window.addEventListener('pageshow', () => { leaving = false; sync(); });
  new IntersectionObserver(([item]) => {
    visible = item.isIntersecting;
    sync();
  }).observe(stage);
})();
