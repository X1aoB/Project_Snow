// The signed WKWebView exposes verified public pictures by exact path. Avoid
// giving WebKit a speculative network src while an eligible read is pending.
// File inputs, user-supplied photos, media players and scripts never enter here.
export function residentPictures(win, ios) {
  const current = new WeakMap(), pending = new Map();
  const marker = "data-resident-src", selector = "img[" + marker + "]";
  const observer = win.IntersectionObserver && new win.IntersectionObserver(entries => {
    for (const { isIntersecting, target } of entries) {
      if (isIntersecting && target.isConnected) reveal(target);
    }
  }, { rootMargin: "96px" });

  function read(path) {
    if (!pending.has(path)) {
      // Only share in-flight reads. A new app launch or catalog revision
      // should never serve an older file from a second persistent cache.
      pending.set(path, ios.image(path).catch(() => null).finally(() => pending.delete(path)));
    }
    return pending.get(path);
  }

  function reveal(img) {
    observer?.unobserve(img);
    const path = img.getAttribute(marker);
    if (path !== null) return set(img, path, true);
  }

  function set(img, path, visible = false) {
    if (path === null) {
      observer?.unobserve(img);
      current.delete(img);
      img.removeAttribute(marker);
      img.removeAttribute("src");
      return;
    }
    if (!visible && observer && img.loading === "lazy" && !img.hasAttribute("src")) {
      current.delete(img);
      img.setAttribute(marker, path);
      if (img.isConnected) observer.observe(img);
      return;
    }
    observer?.unobserve(img);
    img.removeAttribute(marker);
    const last = current.get(img);
    if (last?.path === path) return last.ready;
    const ticket = { path };
    current.set(img, ticket);
    // A slow response for a previous outfit or an offscreen animation
    // must not replace the current selection or restart a cancelled read.
    ticket.ready = read(path).then(local => {
      if (current.get(img) === ticket) img.src = local || path;
    });
    return ticket.ready;
  }

  // HTML string renderers insert their image before binding load handlers.
  // Wait for insertion, then load only the marked public assets in view.
  function visit(root, added) {
    if (root.nodeType !== 1) return;
    const handle = img => {
      if (!added) observer?.unobserve(img);
      else if (observer && img.loading === "lazy") observer.observe(img);
      else reveal(img);
    };
    if (root.matches(selector)) handle(root);
    if (root.childElementCount) root.querySelectorAll(selector).forEach(handle);
  }
  const changes = new win.MutationObserver(records => {
    for (const row of records) {
      for (const node of row.removedNodes) visit(node, false);
      for (const node of row.addedNodes) visit(node, true);
    }
  });
  changes.observe(win.document.documentElement, { childList: true, subtree: true });
  return { set, marker };
}
