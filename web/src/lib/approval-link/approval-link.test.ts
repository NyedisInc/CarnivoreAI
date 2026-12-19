import { expect, test } from 'vitest';
import { LINK_PREFIX, parseToken } from './approval-link';

test('a well formed fragment yields its token, anything else opens nothing', () => {
  const token = `${'a'.repeat(24)}B_-9`;
  expect(parseToken(`${LINK_PREFIX}${token}`)).toBe(token);
  for (const bad of ['', '#', '#approval-link/', '#approval-link/short', `#approval-link/${token}?x=1`, `#approval/${token}`, `${LINK_PREFIX}${'a'.repeat(201)}`]) {
    expect(parseToken(bad), bad).toBeNull();
  }
});
