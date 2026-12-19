/** @vitest-environment jsdom */
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

vi.mock('./client', () => ({ startLiveTerminal: () => null }));
vi.mock('./actions', () => ({ registerTerminalActions: () => () => {}, terminalAction: vi.fn(), toolShowing: () => false }));
vi.mock('../../../lib/terminal-search/cell-search', () => ({ cellSearchFor: () => null }));

import TerminalHead from './TerminalHead.svelte';

let app: ReturnType<typeof mount> | null = null;

beforeEach(() => {
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver = class {
    observe(): void {} unobserve(): void {} disconnect(): void {}
  };
});

afterEach(async () => {
  if (app) await unmount(app);
  app = null;
  document.body.replaceChildren();
});

function draw(statusSource: string | null): HTMLElement {
  const target = document.createElement('div');
  document.body.appendChild(target);
  app = mount(TerminalHead, {
    target,
    props: { hue: 'grey', sessionId: 'ses_1', controller: null, slot: 'terminal:ses_1', width: 600, name: 'alpha', statusWord: 'idle', agentFamily: 'claude', statusSource },
  });
  flushSync();
  return target;
}

describe('the terminal head of an agent that exited to its shell', () => {
  test('a live agent draws its dot and its word', () => {
    const head = draw('registry');
    expect(head.querySelector('.oc-tl-dot')).not.toBeNull();
    expect(head.textContent).toContain('idle');
  });

  test('an agent whose status_source is shell draws neither', () => {
    const head = draw('shell');
    expect(head.querySelector('.oc-tl-dot')).toBeNull();
    expect(head.textContent).not.toContain('idle');
  });
});

describe('the cells that draw the head', () => {
  test.each(['terminal-live/Cell.svelte', 'terminal/Cell.svelte'])('%s passes status_source through', (file) => {
    const src = fs.readFileSync(path.join(__dirname, '..', file), 'utf8');
    expect(src).toMatch(/statusSource=\{[a-zA-Z]*[Rr]ow\?\.status_source \?\? null\}/);
  });
});
