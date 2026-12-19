/** @vitest-environment jsdom */
import { afterEach, expect, test } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

import OwnerIdentityPanel from './OwnerIdentityPanel.svelte';
import { parseAliases } from './owner-identity';

type G = { PreferenceBridge?: unknown };
type Entry = { field: string; value: unknown };

const mounted: ReturnType<typeof mount>[] = [];
afterEach(async () => {
  for (const c of mounted.splice(0)) await unmount(c);
  document.body.replaceChildren();
  delete (globalThis as G).PreferenceBridge;
});

function install(stored: Record<string, unknown> = {}, answer: unknown = { status: 'committed' }) {
  const state = { stored, writes: [] as Entry[][], follows: {} as Record<string, () => void> };
  (globalThis as G).PreferenceBridge = {
    read: (field: string, local: () => unknown) => (field in state.stored ? state.stored[field] : local()),
    write: async () => answer,
    writeMany: async (entries: Entry[]) => {
      state.writes.push(entries.map(({ field, value }) => ({ field, value })));
      if ((answer as { status: string }).status === 'committed') for (const e of entries) state.stored[e.field] = e.value;
      return answer;
    },
    follow: (field: string, apply: () => void) => {
      state.follows[field] = apply;
      return () => { delete state.follows[field]; };
    },
  };
  return state;
}

function render(): HTMLElement {
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(OwnerIdentityPanel, { target }));
  flushSync();
  return target;
}

const input = (root: HTMLElement, which: string) => root.querySelector(`[data-owner-identity="${which}"]`) as HTMLInputElement;
const save = (root: HTMLElement) => root.querySelector('[data-owner-identity="save"]') as HTMLButtonElement;

async function type(el: HTMLInputElement, value: string): Promise<void> {
  el.value = value;
  el.dispatchEvent(new Event('input', { bubbles: true }));
  await tick();
}

test('shows the stored name and handles, and save is off until something changes', () => {
  install({ owner_display_name: 'Ada', owner_aliases: ['owner1', 'jo'] });
  const root = render();
  expect(input(root, 'name').value).toBe('Ada');
  expect(input(root, 'aliases').value).toBe('owner1, jo');
  expect(save(root).disabled).toBe(true);
});

test('saving writes both fields in one call; an empty name saves as null and handles are split on commas', async () => {
  const state = install({ owner_display_name: 'Ada' });
  const root = render();
  await type(input(root, 'name'), '  ');
  await type(input(root, 'aliases'), ' owner1, jo ,,OWNER1');
  expect(save(root).disabled).toBe(false);
  save(root).click();
  await tick();
  await tick();
  expect(state.writes).toEqual([[{ field: 'owner_display_name', value: null }, { field: 'owner_aliases', value: ['owner1', 'jo'] }]]);
  expect(root.querySelector('[data-owner-identity="saved"]')).not.toBeNull();
});

test('a refused save keeps the typing and says why', async () => {
  install({}, { status: 'rejected_invalid', detail: 'owner_aliases holds at most 20 names' });
  const root = render();
  await type(input(root, 'name'), 'Ada');
  save(root).click();
  await tick();
  await tick();
  expect(root.querySelector('[role="alert"]')!.textContent).toContain('owner_aliases holds at most 20 names');
  expect(input(root, 'name').value).toBe('Ada');
});

test('a change from another device replaces what is shown when nothing is half typed', async () => {
  const state = install({ owner_display_name: 'Ada' });
  const root = render();
  state.stored.owner_display_name = 'Sam';
  state.follows.owner_display_name!();
  await tick();
  expect(input(root, 'name').value).toBe('Sam');
});

test('parseAliases trims, drops empties and repeats ignoring case', () => {
  expect(parseAliases(' owner1, jo ,,OWNER1')).toEqual(['owner1', 'jo']);
  expect(parseAliases('')).toEqual([]);
});
