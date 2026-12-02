
export const LINE_LIT_ATTR = 'data-line-lit';

export const LINE_TOLERANCE_PX = 4;

interface LineKey {
  vertical: boolean;
  at: number;
}

function lineOf(el: Element): LineKey | null {
  const box = el.getBoundingClientRect();
  if (box.width <= 0 && box.height <= 0) return null;
  const vertical = el.getAttribute('aria-orientation') !== 'horizontal';
  return { vertical, at: vertical ? box.left + box.width / 2 : box.top + box.height / 2 };
}

function clear(root: Document): void {
  for (const el of root.querySelectorAll(`[${LINE_LIT_ATTR}]`)) el.removeAttribute(LINE_LIT_ATTR);
}

export function lightLine(root: Document, origin: Element): void {
  clear(root);
  const key = lineOf(origin);
  for (const el of root.querySelectorAll('[role="separator"]')) {
    const other = lineOf(el);
    if (!other) continue;
    const sameLine = key !== null && other.vertical === key.vertical && Math.abs(other.at - key.at) <= LINE_TOLERANCE_PX;
    if (sameLine) el.setAttribute(LINE_LIT_ATTR, '');
  }
}

export function installResizeLineHover(root: Document = document): () => void {
  const over = (event: Event): void => {
    const target = event.target instanceof Element ? event.target.closest('[role="separator"]') : null;
    if (target) lightLine(root, target);
  };
  const out = (event: Event): void => {
    const target = event.target instanceof Element ? event.target.closest('[role="separator"]') : null;
    if (target) clear(root);
  };
  root.addEventListener('pointerover', over);
  root.addEventListener('pointerout', out);
  return () => {
    root.removeEventListener('pointerover', over);
    root.removeEventListener('pointerout', out);
    clear(root);
  };
}
