import fs from 'node:fs';
import path from 'node:path';
import { expect, test } from 'vitest';

const read = (rel: string): string => fs.readFileSync(path.join(__dirname, rel), 'utf8');

test.each(['chat.css', 'work.css', 'delivery-line.css'])('%s reads only tokens that tokens.css defines', (file) => {
  const defined = new Set([...read('../../opscenter/tokens.css').matchAll(/(--oc-[a-z0-9-]+)\s*:/g)].map((m) => m[1]));
  const used = new Set([...read(file).matchAll(/var\((--oc-[a-z0-9-]+)/g)].map((m) => m[1]));
  expect(used.size).toBeGreaterThan(8);
  expect([...used].filter((token) => !defined.has(token)).sort()).toEqual([]);
});
