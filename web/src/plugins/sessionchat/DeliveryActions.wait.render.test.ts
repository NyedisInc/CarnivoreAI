/** @vitest-environment jsdom */
import { afterEach, describe, expect, test } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import DeliveryActions from './DeliveryActions.svelte';
import { row } from './fixtures/chat';
import { waitingSince } from './format';
import type { RowAction } from './api';

const apps: Array<ReturnType<typeof mount>> = [];
afterEach(() => {
  for (const app of apps.splice(0)) unmount(app);
  document.body.innerHTML = '';
});

function draw(fields: Record<string, unknown>): RowAction[] {
  const pressed: RowAction[] = [];
  apps.push(mount(DeliveryActions, { target: document.body, props: { row: row('r1', 'queued', fields), onAction: (a: RowAction) => pressed.push(a) } }));
  flushSync();
  return pressed;
}

const buttons = (): string[] => [...document.querySelectorAll('[data-sc-acts] button')].map((b) => b.textContent?.trim() ?? '');

describe('a waiting message', () => {
  test('a plain wait has a drop key and says why in words, with no send now', () => {
    const pressed = draw({ reason: 'input_box_busy' });
    expect(buttons()).toEqual(['drop']);
    (document.querySelector('[data-sc-acts] button') as HTMLButtonElement).click();
    expect(pressed).toEqual(['drop']);
  });

  test('after the hour it asks with the time it started waiting, offers send now and drop, in the failure tone', () => {
    const since = 1_700_000_000;
    const pressed = draw({ reason: 'waiting_for_your_ok', created_at: since });
    const box = document.querySelector('[data-sc-acts]') as HTMLElement;
    expect(buttons()).toEqual(['send now', 'drop']);
    expect(box.dataset.tone).toBe('bad');
    expect(box.textContent).toContain(waitingSince(since));
    expect(box.textContent).toContain('send it now or drop it?');
    (document.querySelectorAll('[data-sc-acts] button')[0] as HTMLButtonElement).click();
    expect(pressed).toEqual(['send-now']);
  });

  test('the time of an earlier day carries its day', () => {
    expect(waitingSince(1_700_000_000, 1_700_000_000_000 + 3 * 86_400_000)).toMatch(/nov 1[45]/);
  });
});
