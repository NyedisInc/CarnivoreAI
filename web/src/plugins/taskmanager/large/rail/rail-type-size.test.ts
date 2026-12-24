import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { expect, test } from 'vitest';

const source = readFileSync(fileURLToPath(new URL('../LargeRail.svelte', import.meta.url)), 'utf8');

test('the rail root sets the row type size, so inheriting rows never take the page size', () => {
  const rule = /\.lr\s*\{([^}]*)\}/.exec(source)?.[1] ?? '';
  expect(rule, 'the .lr rule exists').not.toBe('');
  expect(rule).toMatch(/font-size:\s*var\(--oc-fs-body\)/);
});
