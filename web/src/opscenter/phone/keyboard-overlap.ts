
export const KEYBOARD_MIN_PX = 120;

export interface ViewportLike {
  height: number;
  offsetTop: number;
  scale?: number;
}

const ZOOM_EPSILON = 0.01;

export function isZoomed(viewport: ViewportLike | null): boolean {
  return viewport?.scale !== undefined && Math.abs(viewport.scale - 1) > ZOOM_EPSILON;
}

export function keyboardOverlap(paneBottom: number, layoutHeight: number, viewport: ViewportLike | null): number {
  if (!viewport || isZoomed(viewport) || layoutHeight - viewport.height < KEYBOARD_MIN_PX) return 0;
  return Math.max(0, Math.round(paneBottom - (viewport.offsetTop + viewport.height)));
}

export function keyboardLift(covered: number, barHeight: number): number {
  return covered > 0 ? covered + Math.max(0, barHeight) : 0;
}

export function barLift(naturalBottom: number, layoutHeight: number, viewport: ViewportLike | null): number {
  if (!viewport || isZoomed(viewport) || layoutHeight - viewport.height < KEYBOARD_MIN_PX) return 0;
  return Math.max(0, Math.round(naturalBottom - (viewport.offsetTop + viewport.height)));
}

export function watchKeyboardOverlap(el: HTMLElement, box: HTMLElement, name: string, bar: HTMLElement | null = null): () => void {
  const vv = globalThis.visualViewport ?? null;
  let barShift = 0;
  const apply = (): void => {
    const covered = keyboardOverlap(box.getBoundingClientRect().bottom, globalThis.innerHeight, vv);
    el.style.setProperty(name, `${keyboardLift(covered, bar?.offsetHeight ?? 0)}px`);
    if (!bar) return;
    barShift = barLift(bar.getBoundingClientRect().bottom + barShift, globalThis.innerHeight, vv);
    bar.style.setProperty(name, `${barShift}px`);
  };
  apply();
  vv?.addEventListener('resize', apply);
  vv?.addEventListener('scroll', apply);
  return () => {
    vv?.removeEventListener('resize', apply);
    vv?.removeEventListener('scroll', apply);
    el.style.removeProperty(name);
    bar?.style.removeProperty(name);
  };
}
