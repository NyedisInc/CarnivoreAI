
import { afterEach, describe, expect, it, vi } from 'vitest';
import { authFetch, decideBootState } from './auth.svelte';

describe('decideBootState', () => {
  it('opens signed-out when neither token is held', () => {
    expect(decideBootState(false, false)).toBe('signed-out');
  });

  it('opens signed-in when an access token is held, optimistically, with no refresh token', () => {
    expect(decideBootState(true, false)).toBe('signed-in');
  });

  it('opens signed-in when both tokens are held', () => {
    expect(decideBootState(true, true)).toBe('signed-in');
  });

  it('opens signed-out when only a refresh token is held: nothing to present to a read today', () => {
    expect(decideBootState(false, true)).toBe('signed-out');
  });
});

describe('widget reads while the page loads', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('leave the browser queue after the live session list; a write, and a read after the load, are untouched', async () => {
    let loading = true;
    const run = (_key: string, _init: RequestInit, start: () => Promise<unknown>): Promise<unknown> => start();
    vi.stubGlobal('BootFetchDedupe', { run, isOpen: () => loading });
    const sent = vi.fn(async (_url: string, _init?: RequestInit) => new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } }));
    vi.stubGlobal('fetch', sent);
    await authFetch('/projects');
    await authFetch('/projects', { method: 'POST' });
    loading = false;
    await authFetch('/projects');
    expect(sent.mock.calls.map(([, init]) => init?.priority)).toEqual(['low', undefined, undefined]);
  });
});

describe('a read that left with a token that was replaced meanwhile', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('is sent again with the new token and renews nothing', async () => {
    const held = new Map([['claude_tunnel_token', 'old'], ['claude_tunnel_refresh_token', 'r']]);
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => held.get(key) ?? null,
      setItem: (key: string, value: string) => void held.set(key, value),
      removeItem: (key: string) => void held.delete(key),
    });
    const sent: [string, string | null][] = [];
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      const bearer = new Headers(init?.headers).get('Authorization');
      sent.push([url, bearer]);
      held.set('claude_tunnel_token', 'new');
      return new Response('{}', { status: bearer === 'Bearer new' ? 200 : 401, headers: { 'content-type': 'application/json' } });
    }));
    await authFetch('/projects');
    expect(sent.map(([, bearer]) => bearer)).toEqual(['Bearer old', 'Bearer new']);
    expect(sent.some(([url]) => url.includes('refresh'))).toBe(false);
  });
});
