
export const BOTTOM_SLACK = 48;
export const EXACT_BOTTOM = 2;
export const TOP_TRIGGER = 80;

export interface Metrics {
  height: number;
  top: number;
  view: number;
}

export function atBottom(m: Metrics): boolean {
  return m.height - m.top - m.view <= BOTTOM_SLACK;
}

export function nearTop(m: Metrics): boolean {
  return m.top <= TOP_TRIGGER;
}

export function followAfterScroll(m: Metrics, prevTop: number, own: boolean, following: boolean, intent: boolean): boolean {
  if (own) return following;
  const gap = m.height - m.top - m.view;
  if (gap <= EXACT_BOTTOM) return true;
  if (m.top >= prevTop && gap <= BOTTOM_SLACK) return true;
  return intent ? false : following;
}

export function holdLine(top: number, wasOffset: number, nowOffset: number): number {
  return top + (nowOffset - wasOffset);
}

export function isOwnScroll(top: number, written: number | null): boolean {
  return written !== null && Math.abs(top - written) < 1.5;
}

export function centerTop(top: number, offset: number, height: number, view: number): number {
  return Math.max(0, top + offset - Math.max(0, (view - height) / 2));
}

export const HAND_MS = 400;

export class Hand {
  private until = 0;
  private undrawn = false;

  touch(now: number): void {
    this.until = now + HAND_MS;
    this.undrawn = true;
  }

  drawn(now: number): void {
    if (this.undrawn) this.until = now + HAND_MS;
    this.undrawn = false;
  }

  scrolled(now: number): boolean {
    const on = this.undrawn || now <= this.until;
    if (on) this.until = now + HAND_MS;
    return on;
  }

  clear(): void {
    this.until = 0;
    this.undrawn = false;
  }
}
