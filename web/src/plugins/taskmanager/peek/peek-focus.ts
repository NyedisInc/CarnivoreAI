/* the Task Manager */
import { tick } from 'svelte';

const PLACES = ['[data-task-manager-cell]', '[data-task-manager-all-cell]'];

function focusPlace(el: HTMLElement): void {
  if (el.tabIndex < 0 && !el.hasAttribute('tabindex')) el.setAttribute('tabindex', '-1');
  el.focus({ preventScroll: true });
}

function nearestPlace(id: number): HTMLElement | null {
  const row = document.querySelector<HTMLElement>(`[data-task-manager-row="${id}"]`);
  const head = row?.querySelector<HTMLElement>(`[data-task-manager-toggle="${id}"]`);
  if (head) return head;
  if (row) return row;
  for (const selector of PLACES) {
    const place = document.querySelector<HTMLElement>(selector);
    if (place) return place;
  }
  return null;
}

export function keepPeekFocus(id: number): () => void {
  const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  return () => {
    let moved = false;
    const note = (): void => { moved = true; };
    document.addEventListener('pointerdown', note, true);
    document.addEventListener('keydown', note, true);
    void tick().then(() => {
      document.removeEventListener('pointerdown', note, true);
      document.removeEventListener('keydown', note, true);
      const active = document.activeElement;
      if (moved || (active && active !== document.body)) return;
      if (opener?.isConnected) { opener.focus(); return; }
      const place = nearestPlace(id);
      if (place) focusPlace(place);
    });
  };
}
