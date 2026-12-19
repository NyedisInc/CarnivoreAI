/** @vitest-environment jsdom */
import { describe, expect, it, vi } from 'vitest';
const offer = vi.hoisted(() => ({ on: true }));
vi.mock('../../opscenter/cells/terminal-group/open-session-chat', () => ({ chatOfferable: () => offer.on, openSessionChat: vi.fn() }));
import { openSessionChat } from '../../opscenter/cells/terminal-group/open-session-chat';
import { ROW_ITEMS } from './menus/row-items';
import { run } from './run';
import type { RowMenuCtx } from './row-context';
import { registeredKey } from '../menu-keys/menu-keys';

const item = ROW_ITEMS.find((entry) => entry.id === 'open-chat')!;
const ctx = { name: 'cloude_a', sessionId: 'ses_a', hostKey: 'local', agentFamily: 'claude' } as unknown as RowMenuCtx;

describe('open chat in the row menu', () => {
    it('is drawn when the chat can show the session, and left out when it cannot', () => {
        offer.on = true;
        expect(item.available(ctx)).toBe(true);
        offer.on = false;
        expect(item.available(ctx)).toBe(false);
    });

    it('has its own letter (x), one letter in every menu', () => {
        expect(registeredKey('open-chat')).toBe('x'); // share read only
    });

    it('runs through the one open-chat path with the session id and its tmux name', async () => {
        await run('open-chat', ctx);
        expect(openSessionChat).toHaveBeenCalledWith('ses_a', 'cloude_a');
    });
});
