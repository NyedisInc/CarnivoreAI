/** @vitest-environment jsdom */
import { describe, expect, it } from 'vitest';
import { installResizeLineHover, LINE_LIT_ATTR } from './resize-line';

function sep(parent: HTMLElement, orientation: string, box: { left: number; top: number; width: number; height: number }): HTMLElement {
  const el = document.createElement('div');
  el.setAttribute('role', 'separator');
  el.setAttribute('aria-orientation', orientation);
  el.getBoundingClientRect = () => ({ ...box, right: box.left + box.width, bottom: box.top + box.height, x: box.left, y: box.top, toJSON: () => ({}) }) as DOMRect;
  parent.appendChild(el);
  return el;
}

describe('resize line hover (#3417)', () => {
  it('hovering one edge lights every edge on the same line and puts them out together', () => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    const drawer = sep(host, 'vertical', { left: 296, top: 0, width: 12, height: 800 });
    const widget = sep(host, 'vertical', { left: 300, top: 40, width: 8, height: 300 });
    const other = sep(host, 'vertical', { left: 600, top: 40, width: 8, height: 300 });
    const row = sep(host, 'horizontal', { left: 300, top: 300, width: 400, height: 8 });
    const stop = installResizeLineHover(document);

    widget.dispatchEvent(new Event('pointerover', { bubbles: true }));
    expect(drawer.hasAttribute(LINE_LIT_ATTR)).toBe(true);
    expect(widget.hasAttribute(LINE_LIT_ATTR)).toBe(true);
    expect(other.hasAttribute(LINE_LIT_ATTR)).toBe(false);
    expect(row.hasAttribute(LINE_LIT_ATTR)).toBe(false);

    widget.dispatchEvent(new Event('pointerout', { bubbles: true }));
    expect(drawer.hasAttribute(LINE_LIT_ATTR)).toBe(false);

    drawer.dispatchEvent(new Event('pointerover', { bubbles: true }));
    expect(widget.hasAttribute(LINE_LIT_ATTR)).toBe(true);
    stop();
    host.remove();
  });

  it('a divider lights only the edges collinear with it, never the drawer edge across it', () => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    const grip = sep(host, 'vertical', { left: 1587, top: 0, width: 8, height: 1089 });
    const inner = sep(host, 'horizontal', { left: 1592, top: 692, width: 470, height: 9 });
    const strip = sep(host, 'horizontal', { left: 2062, top: 692, width: 36, height: 9 });
    const barSide = sep(host, 'vertical', { left: 2062, top: 0, width: 8, height: 1089 });
    const bGrip = sep(host, 'horizontal', { left: 419, top: 762, width: 1173, height: 8 });
    const bInner = sep(host, 'vertical', { left: 997, top: 767, width: 9, height: 286 });
    const bBar = sep(host, 'horizontal', { left: 419, top: 762, width: 1173, height: 8 });
    for (const [el, name, value] of [[grip, 'data-rail-grip', 'side'], [inner, 'data-split-divider', 'y'], [strip, 'data-split-divider', 'y'], [barSide, 'data-bar-edge', 'side'], [bGrip, 'data-rail-grip', 'bottom'], [bInner, 'data-split-divider', 'x'], [bBar, 'data-bar-edge', 'bottom']] as const) el.setAttribute(name, value);
    const stop = installResizeLineHover(document);
    const lit = (el: HTMLElement): boolean => el.hasAttribute(LINE_LIT_ATTR);

    inner.dispatchEvent(new Event('pointerover', { bubbles: true }));
    expect([inner, strip].every(lit)).toBe(true);
    expect([grip, barSide, bGrip, bInner].some(lit)).toBe(false);
    inner.dispatchEvent(new Event('pointerout', { bubbles: true }));

    bInner.dispatchEvent(new Event('pointerover', { bubbles: true }));
    expect(lit(bInner)).toBe(true);
    expect([grip, barSide, bGrip, inner, strip].some(lit)).toBe(false);
    bInner.dispatchEvent(new Event('pointerout', { bubbles: true }));

    bGrip.dispatchEvent(new Event('pointerover', { bubbles: true }));
    expect([bGrip, bBar].every(lit)).toBe(true);
    expect([inner, strip, bInner, grip].some(lit)).toBe(false);
    stop();
    host.remove();
  });
});
