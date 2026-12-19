
type VisibilityCheck = (options?: { visibilityProperty?: boolean; contentVisibilityAuto?: boolean }) => boolean;

function drawnByStyle(el: Element): boolean {
  const view = el.ownerDocument.defaultView;
  for (let node: Element | null = el; node; node = node.parentElement) {
    if (node.hasAttribute('hidden') || node.hasAttribute('inert')) return false;
    const style = view?.getComputedStyle(node);
    if (style && (style.display === 'none' || style.visibility === 'hidden')) return false;
  }
  return true;
}

export function isDrawn(el: Element): boolean {
  if (!el.isConnected || el.closest('[inert]') !== null) return false;
  const check = (el as Element & { checkVisibility?: VisibilityCheck }).checkVisibility;
  if (typeof check !== 'function') return drawnByStyle(el);
  return check.call(el, { visibilityProperty: true, contentVisibilityAuto: true }) && el.getClientRects().length > 0;
}

export function waitUntilDrawn(check: () => boolean, ms: number): Promise<boolean> {
  if (check()) return Promise.resolve(true);
  return new Promise((resolve) => {
    const watcher = new MutationObserver(() => look());
    const bound = setTimeout(() => finish(false), ms);
    function finish(answer: boolean): void {
      watcher.disconnect();
      clearTimeout(bound);
      resolve(answer);
    }
    function look(): void {
      if (check()) finish(true);
    }
    watcher.observe(document.documentElement, { subtree: true, childList: true, attributes: true });
  });
}
