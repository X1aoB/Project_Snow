export const MAX_VISIBLE_MESSAGES = 200;

export function historyWindow<T extends { id: string }>(messages: T[], endId = "", limit = MAX_VISIBLE_MESSAGES) {
  const anchor = endId ? messages.findIndex(message => message.id === endId) : -1;
  const end = anchor < 0 ? messages.length : anchor + 1;
  const start = Math.max(0, end - Math.min(MAX_VISIBLE_MESSAGES, Math.max(1, limit)));
  return { messages: messages.slice(start, end), start, end, hasNewer: end < messages.length };
}

const renderedNodes = new WeakMap<HTMLElement, Map<string, { node: Element; markup: string }>>();
const renderedMarkup = new WeakMap<HTMLElement, { markup: string; children: ChildNode[] }>();

/** Take over what differs between the previous and the next markup. Everything else keeps its node. */
function settle(live: Element[], prior: Element[], next: Element[], add: (item: Element) => void): void {
  const before = prior.map(item => item.outerHTML);
  next.forEach((item, index) => {
    const current = live[index];
    if (current && before[index] === item.outerHTML) return;
    if (!current) return add(item);
    const focused = current.contains(current.ownerDocument.activeElement);
    current.replaceWith(item);
    if (focused) (item as HTMLElement).focus({ preventScroll: true });
  });
  for (const extra of live.slice(next.length)) extra.remove();
}

/** The same for the siblings before and after a node that stays, such as the buttons beside a message. */
function settleAround(live: Element, prior: Element, next: Element): void {
  const sides = (middle: Element) => {
    const all = Array.from(middle.parentElement!.children), at = all.indexOf(middle);
    return [all.slice(0, at), all.slice(at + 1)] as const;
  };
  const now = sides(live), had = sides(prior), wanted = sides(next);
  settle(now[0], had[0], wanted[0], item => live.before(item));
  settle(now[1], had[1], wanted[1], item => live.parentElement!.append(item));
}

/** Reuse unchanged rows so streaming elsewhere preserves focus, images and selection. */
export function reconcileMarkup(root: HTMLElement, markup: string): void {
  const previousMarkup = renderedMarkup.get(root);
  // Unchanged history is common when returning from the stage. Preserve live
  // rows without reparsing them; an external structural change invalidates it.
  if (previousMarkup?.markup === markup
      && previousMarkup.children.length === root.childNodes.length
      && previousMarkup.children.every((node, index) => root.childNodes[index] === node)) return;
  const template = root.ownerDocument.createElement("template");
  template.innerHTML = markup;
  const previous = renderedNodes.get(root) ?? new Map();
  const next = new Map<string, { node: Element; markup: string }>();
  let position: ChildNode | null = root.firstChild;
  for (const candidate of Array.from(template.content.children)) {
    const key = candidate.getAttribute("data-message-id") || candidate.getAttribute("data-ui-key") || candidate.id;
    const candidateMarkup = candidate.outerHTML;
    const cached = key ? previous.get(key) : undefined;
    let node = cached?.markup === candidateMarkup && cached.node.parentNode === root ? cached.node : candidate;
    if (cached && node === candidate && cached.node.parentNode === root && candidate.hasAttribute("data-message-id")) {
      const previousTemplate = root.ownerDocument.createElement("template");
      previousTemplate.innerHTML = cached.markup;
      const row = previousTemplate.content.firstElementChild!;
      const [live, prior, incoming] = [cached.node, row, candidate].map(item => item.querySelector(".message-body > .message-content-stack"));
      // Committed replies retain existing text selections, image decodes and focus.
      if (live && prior && incoming) {
        settle(Array.from(live.children), Array.from(prior.children), Array.from(incoming.children), item => live.append(item));
        settleAround(live, prior, incoming);
        settleAround(live.parentElement!, prior.parentElement!, incoming.parentElement!);
        cached.node.setAttribute("class", candidate.getAttribute("class") || "");
        node = cached.node;
      }
    }
    if (node !== position) root.insertBefore(node, position);
    position = node.nextSibling;
    if (key) next.set(key, { node, markup: candidateMarkup });
  }
  while (position) {
    const unwanted = position;
    position = position.nextSibling;
    unwanted.remove();
  }
  renderedNodes.set(root, next);
  renderedMarkup.set(root, { markup, children: Array.from(root.childNodes) });
}

export function focusWithin(event: KeyboardEvent, panel: HTMLElement): boolean {
  if (event.key !== "Tab") return false;
  const controls = Array.from(panel.querySelectorAll<HTMLElement>('button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'))
    .filter(item => !item.hidden && !item.closest("[hidden], [inert]") && item.getClientRects().length > 0);
  if (!controls.length) return false;
  const first = controls[0]!;
  const last = controls[controls.length - 1]!;
  if (event.shiftKey && (document.activeElement === first || !panel.contains(document.activeElement))) {
    event.preventDefault(); last.focus(); return true;
  }
  if (!event.shiftKey && (document.activeElement === last || !panel.contains(document.activeElement))) {
    event.preventDefault(); first.focus(); return true;
  }
  return false;
}
