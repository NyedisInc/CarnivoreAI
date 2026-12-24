/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';

vi.mock('../../lib/resource-push/boot', () => ({
  resourcePush: () => ({ pushOrPoll: () => () => undefined, onChange: () => () => undefined, isLive: () => true }),
}));

import { registerRoundOpener, resetRoundOpener } from '../sdk/round-opener';
import Mk2Details from './mk2/Mk2Details.svelte';
import type { ComponentProps } from 'svelte';

describe('fix 5: a board in Details opens directly', () => {
  const item = { id: 1, list: 'all', text: 't', thread: [] } as unknown as ComponentProps<typeof Mk2Details>['item'];
  const board = { id: 'r:b::r2', type: 'board', name: 'bottom bar', rev: 'r2', source: 2, shared: { key: 'k', kind: 'round', name: 'bottom bar', messageId: 2, round: { slug: 'bottom-bar', round: '', revision: 'r2' } } };
  const task = { id: 1, title: 't', project: 'p', state: 'review', agent: 'claude', text: 't', messages: [], shared: [board] };
  let app: ReturnType<typeof mount> | null = null;
  afterEach(() => { if (app) unmount(app); app = null; document.body.innerHTML = ''; resetRoundOpener(); });

  async function draw(onResource: (id: string) => void, onSource = vi.fn()): Promise<HTMLElement> {
    const host = document.createElement('div');
    document.body.appendChild(host);
    app = mount(Mk2Details as never, { target: host, props: { task, item, onResource, onSource } });
    flushSync();
    await tick();
    return host;
  }

  test('clicking the board entry or its open key calls the board opener, never the in-between view, and the chat key stays', async () => {
    const opener = vi.fn(async () => undefined);
    registerRoundOpener(opener);
    const view = vi.fn();
    const host = await draw(view);
    (host.querySelector('.tm-shared-open') as HTMLButtonElement).click();
    (host.querySelector('[data-task-manager-open-board]') as HTMLButtonElement).click();
    expect(opener).toHaveBeenCalledTimes(2);
    expect(opener).toHaveBeenCalledWith({ slug: 'bottom-bar', revision: 'r2' });
    expect(view).not.toHaveBeenCalled();
    expect(host.querySelector('[data-task-manager-open-board]')?.getAttribute('aria-label')).toBe('open board bottom bar');
    expect(host.querySelector('.tm-shared-item .tn-chip[aria-label^="view bottom bar"]')).not.toBeNull();
  });

  test('with no board plugin the entry keeps its old view and there is no open key', async () => {
    const view = vi.fn();
    const host = await draw(view);
    (host.querySelector('.tm-shared-open') as HTMLButtonElement).click();
    expect(view).toHaveBeenCalledWith('r:b::r2');
    expect(host.querySelector('[data-task-manager-open-board]')).toBeNull();
  });
});
