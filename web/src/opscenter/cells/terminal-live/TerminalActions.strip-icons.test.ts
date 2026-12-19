/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { createRawSnippet, flushSync, mount, unmount } from 'svelte';
import TerminalActions from './TerminalActions.svelte';
import { planFolds } from './toolbar';
import { rowMenuBridge } from '../../../lib/item-menu/row-bridge';
import { closeItemMenu } from '../../../lib/item-menu/open.svelte';
import { installPopoverPolyfill } from '../../../lib/popover-jsdom-polyfill';

installPopoverPolyfill();

vi.mock('./actions', () => ({ terminalAction: vi.fn(), toolShowing: () => false }));
vi.mock('../../api', () => ({
  sessions: { data: [{ session: { id: 'one' }, tmux_session: 'cloude_one', agent_type: 'claude', agent_family: 'claude' }], refresh: vi.fn() },
  asleep: { refresh: vi.fn() },
  sleepSession: vi.fn(),
}));
vi.mock('../../api/host', async (importOriginal) => ({ ...(await importOriginal<typeof import('../../api/host')>()), primarySessionId: () => '' }));

const ALL_CLAUDE_KEBAB = ['search', 'theme', 'background', 'bookmarks', 'keep-awake', 'sleep', 'size-master'];
const KEPT = ['search', 'utilities', 'sleep', 'size-master'];
const UTILITIES = createRawSnippet(() => ({ render: () => '<span class="stub-utility"></span>' }));

const mounted: ReturnType<typeof mount>[] = [];
afterEach(async () => {
  closeItemMenu();
  for (const component of mounted.splice(0)) await unmount(component);
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

function draw(width: number): { strip: string[]; kebab: string[] } {
  vi.stubGlobal('CloudeWeb', { rowMenu: rowMenuBridge });
  const target = document.createElement('div');
  document.body.append(target);
  mounted.push(mount(TerminalActions, { target, props: { slot: 'terminal:@primary', sessionId: 'one', width, utilities: UTILITIES, sessionName: 'cloude_one', agentFamily: 'claude' } }));
  flushSync();
  (target.querySelector('[data-tool="overflow"]') as HTMLButtonElement).click();
  flushSync();
  const strip = [...target.querySelectorAll('.cell-tools [data-tool]')]
    .map((el) => el.getAttribute('data-tool') ?? '')
    .filter((id) => id !== 'overflow');
  const kebab = [...document.querySelectorAll('[data-menu-icon-row] [data-tool]')]
    .map((el) => el.getAttribute('data-tool') ?? '');
  closeItemMenu();
  return { strip, kebab };
}

test('a wide strip draws the kept icons, and the kebab top icon row ALWAYS holds all terminal icons without skills/plugins/files/notes/sound', () => {
  const { strip, kebab } = draw(1000);
  expect(strip).toEqual(KEPT);
  expect(kebab).toEqual(ALL_CLAUDE_KEBAB);
  for (const removed of ['skills', 'plugins', 'files', 'notes', 'sound']) {
    expect(strip).not.toContain(removed);
    expect(kebab).not.toContain(removed);
  }
});

test('at every width the kebab top icon row holds the full set of terminal icons even when already on the strip', () => {
  for (const width of [1000, 636, 520, 400, 300, 200, 0]) {
    const { kebab } = draw(width);
    expect(kebab, `width ${width}px`).toEqual(ALL_CLAUDE_KEBAB);
  }
});

test('the least used strip icons fold first and search stays longest', () => {
  const folded = planFolds(0, 28, KEPT.map((id) => ({ id, width: 28, active: false })));
  expect(folded).toEqual(['utilities', 'size-master', 'sleep', 'search']);
});
