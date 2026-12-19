import { describe, expect, test } from 'vitest';
import { actionFor, chatLinkUuid, type LinkRow } from './chat-link';

const live: LinkRow = { session_uuid: 'u1', tmux_session: 'carnivore_a', session: { id: 'ses_a' } };

describe('chatLinkUuid', () => {
  test.each([['#chat/u1', 'u1'], ['#chat/a%20b', 'a b'], ['#chat/', null], ['#sessions/u1', null], ['#chat/%E0%A4%A', null], [null, null]])('%s is %s', (hash, expected) => {
    expect(chatLinkUuid(hash)).toBe(expected);
  });
});

describe('actionFor', () => {
  test('a live local session opens its chat', () => {
    expect(actionFor('u1', [live])).toEqual({ kind: 'open-chat', sessionId: 'ses_a', tmuxName: 'carnivore_a' });
  });
  test('an asleep session is never woken: it opens its panel on the sessions page', () => {
    expect(actionFor('u1', [{ ...live, asleep: true }])).toEqual({ kind: 'sessions-page', hash: '#sessions/u1' });
  });
  test('another computer\'s session and an unknown one go to the sessions page', () => {
    expect(actionFor('u1', [{ ...live, host_key: 'peer-2' }]).kind).toBe('sessions-page');
    expect(actionFor('nope', [live])).toEqual({ kind: 'sessions-page', hash: '#sessions/nope' });
  });
});
