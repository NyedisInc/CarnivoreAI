/** @vitest-environment node */
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { expect, test } from 'vitest';

const ROOT = join(__dirname, '../../../..');
const BEGIN_CALL = /(?:NavigationGeneration\??\.begin|\bNG\.begin|\bnav\.begin)\(/g;

function jsFiles(dir: string): string[] {
  return readdirSync(dir).filter((name) => name.endsWith('.js')).map((name) => join(dir, name));
}

function callText(text: string, open: number): string {
  let depth = 0;
  for (let at = open; at < text.length; at += 1) {
    if (text[at] === '(') depth += 1;
    if (text[at] === ')' && --depth === 0) return text.slice(open, at + 1);
  }
  return text.slice(open);
}

test('every begin in client/js states whether the owner\'s gesture began it', () => {
  const unmarked: string[] = [];
  let seen = 0;
  for (const file of jsFiles(join(ROOT, 'client/js'))) {
    const text = readFileSync(file, 'utf8');
    for (const match of text.matchAll(BEGIN_CALL)) {
      const at = match.index ?? 0;
      const lineStart = text.lastIndexOf('\n', at) + 1;
      if (/function\s+$/.test(text.slice(Math.max(0, at - 16), at)) || /^\s*(\/\/|\*|\/\*)/.test(text.slice(lineStart, at + 1))) continue;
      seen += 1;
      const call = callText(text, at + match[0].length - 1);
      if (!/gesture\s*:/.test(call)) unmarked.push(`${relative(ROOT, file)}: ${call.slice(0, 70).replace(/\s+/g, ' ')}`);
    }
  }
  expect(seen, 'the scan found the callers').toBeGreaterThan(5);
  expect(unmarked).toEqual([]);
});

test('the navigation-begin event is dispatched with a detail that says who asked', () => {
  const sources = [
    ...jsFiles(join(ROOT, 'client/js')),
    join(ROOT, 'web/src/lib/session-faces/pane-face.svelte.ts'),
  ];
  let dispatches = 0;
  for (const file of sources) {
    const text = readFileSync(file, 'utf8');
    for (const match of text.matchAll(/new CustomEvent\((?:'carnivore:navigation-begin'|NAVIGATION_BEGIN_EVENT)([^)]*)\)/g)) {
      dispatches += 1;
      expect(match[1], relative(ROOT, file)).toMatch(/detail:\s*\{\s*gesture:/);
    }
  }
  expect(dispatches, 'the scan found both dispatchers').toBeGreaterThanOrEqual(2);
});
