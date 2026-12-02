import { describe, expect, it } from 'vitest';
import { headerSendState } from './header-send';
import type { Draft } from './tray-model';

const full: Draft = { revision: 'r3', answers: [{ prompt: 'layout', option: 'a' }] as unknown as Draft['answers'], anchor_notes: [], note: '', client_round_id: 'x' } as unknown as Draft;
const empty: Draft = { revision: 'r3', answers: [], anchor_notes: [], note: '  ', client_round_id: 'x' } as unknown as Draft;
const base = { payload: false, hasLatest: true, onNewest: true, draft: full, sending: false };

describe('headerSendState', () => {
  it('is ready with a draft that holds something', () => expect(headerSendState(base)).toBe('ready'));
  it('is disabled for a null or empty draft', () => {
    expect(headerSendState({ ...base, draft: null })).toBe('disabled');
    expect(headerSendState({ ...base, draft: empty })).toBe('disabled');
  });
  it('is sending while a send posts', () => expect(headerSendState({ ...base, sending: true })).toBe('sending'));
  it('is hidden off the newest revision, on a payload board, and with no revision', () => {
    expect(headerSendState({ ...base, onNewest: false })).toBe('hidden');
    expect(headerSendState({ ...base, payload: true })).toBe('hidden');
    expect(headerSendState({ ...base, hasLatest: false })).toBe('hidden');
  });
});
