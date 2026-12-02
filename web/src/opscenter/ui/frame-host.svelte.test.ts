/** @vitest-environment jsdom */
import { flushSync, mount, unmount, type Snippet } from 'svelte';
import { describe, expect, test, vi } from 'vitest';
import { FrameHost } from './frame-host.svelte';
import KeyOrderFixture from './fixtures/KeyOrderFixture.svelte';

const snip = (): Snippet => (() => {}) as unknown as Snippet;

describe('FrameHost claim stack', () => {
    test('a later claim shows, and releasing it uncovers the earlier claim', () => {
        const host = new FrameHost();
        const a = snip();
        const b = snip();
        const releaseA = host.claim({ bar: a });
        const releaseB = host.claim({ bar: b });
        expect(host.bar).toBe(b);
        releaseB.release();
        expect(host.bar).toBe(a);
        releaseA.release();
        expect(host.bar).toBeUndefined();
    });

    test('the detail slot stacks like a row and keeps its head fields (one-body slice 3)', () => {
        const host = new FrameHost();
        const close = vi.fn();
        const a = { body: snip(), title: 'first', fill: true, onClose: close };
        const b = { body: snip(), title: 'second' };
        const claimA = host.claim({ detail: a });
        const claimB = host.claim({ detail: b });
        expect(host.detail).toBe(b);
        claimB.release();
        expect(host.detail).toBe(a);
        expect(host.detail?.onClose).toBe(close);
        claimA.update({});
        expect(host.detail).toBeUndefined();
    });

    test('releasing the older claim first leaves the newer one showing', () => {
        const host = new FrameHost();
        const a = snip();
        const b = snip();
        const releaseA = host.claim({ tabs: a, notes: a });
        const releaseB = host.claim({ tabs: b });
        releaseA.release();
        expect(host.tabs).toBe(b);
        expect(host.notes).toBeUndefined();
        releaseB.release();
        expect(host.tabs).toBeUndefined();
    });

    test('a claim without a row leaves that slot alone and a second release is harmless', () => {
        const host = new FrameHost();
        const a = snip();
        const releaseA = host.claim({ bar: a });
        const releaseB = host.claim({ notes: snip() });
        releaseB.release();
        releaseB.release();
        expect(host.bar).toBe(a);
        expect(host.notes).toBeUndefined();
        releaseA.release();
    });

    test('a claimant that updates its rows keeps its place: it does not jump above a newer sibling', () => {
        const host = new FrameHost();
        const a = snip();
        const a2 = snip();
        const b = snip();
        const claimA = host.claim({ bar: a });
        const claimB = host.claim({ bar: b });
        claimA.update({ bar: a2 });
        expect(host.bar).toBe(b);
        claimB.release();
        expect(host.bar).toBe(a2);
        claimA.update({});
        expect(host.bar).toBeUndefined();
        claimA.update({ bar: a });
        expect(host.bar).toBe(a);
    });

    test('keys pressed in a host row go to the claim that row shows and stop when it releases', () => {
        const host = new FrameHost();
        const first = vi.fn();
        const second = vi.fn();
        const row = document.createElement('div');
        const detach = host.keys('bar')(row);
        const releaseFirst = host.claim({ bar: snip(), onkeydown: first });
        const releaseSecond = host.claim({ bar: snip(), onkeydown: second });
        row.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
        expect(second).toHaveBeenCalledTimes(1);
        expect(first).not.toHaveBeenCalled();
        releaseSecond.release();
        row.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
        expect(first).toHaveBeenCalledTimes(1);
        releaseFirst.release();
        row.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
        expect(first).toHaveBeenCalledTimes(1);
        expect(second).toHaveBeenCalledTimes(1);
        detach();
    });

    test('a row forwards keys to ITS claim, never a newer claim of another row (red before: the newest claimant took every key)', () => {
        const host = new FrameHost();
        const manager = vi.fn();
        const tabsRow = document.createElement('div');
        const barRow = document.createElement('div');
        const detachTabs = host.keys('tabs')(tabsRow);
        const detachBar = host.keys('bar')(barRow);
        host.claim({ bar: snip(), onkeydown: manager });
        host.claim({ tabs: snip() });
        tabsRow.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
        expect(manager).not.toHaveBeenCalled();
        barRow.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
        expect(manager).toHaveBeenCalledTimes(1);
        detachTabs();
        detachBar();
    });

    test('the tool row shape follows the claim it belongs to', () => {
        const host = new FrameHost();
        const line = host.claim({ bar: snip(), barShape: { toolRow: 'line', toolAlign: 'center' } });
        expect(host.barShape).toEqual({ toolRow: 'line', toolAlign: 'center' });
        const plain = host.claim({ bar: snip() });
        expect(host.barShape).toBeUndefined();
        plain.release();
        expect(host.barShape).toEqual({ toolRow: 'line', toolAlign: 'center' });
        line.update({ bar: snip(), barShape: { toolRow: 'wrap', toolAlign: 'end' } });
        expect(host.barShape).toEqual({ toolRow: 'wrap', toolAlign: 'end' });
        line.release();
        expect(host.barShape).toBeUndefined();
    });

    test('an inner control own keydown runs before the key is forwarded (red before: native addEventListener ran first)', () => {
        const host = new FrameHost();
        const seen: boolean[] = [];
        const target = document.createElement('div');
        document.body.append(target);
        const app = mount(KeyOrderFixture, { target, props: { host, inner: (event: KeyboardEvent) => event.preventDefault() } });
        flushSync();
        const claim = host.claim({ bar: snip(), onkeydown: (event: KeyboardEvent) => seen.push(event.defaultPrevented) });
        target.querySelector('[data-inner]')?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
        expect(seen).toEqual([true]);
        claim.release();
        unmount(app);
        target.remove();
    });
});
