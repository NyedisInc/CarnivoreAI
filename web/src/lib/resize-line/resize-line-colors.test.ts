/** @vitest-environment node */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const root = resolve(__dirname, '../../../..');
const read = (path: string): string => readFileSync(resolve(root, path), 'utf8');

function block(css: string, needle: string): string {
  const at = css.indexOf(needle);
  expect(at, `rule for ${needle}`).toBeGreaterThan(-1);
  const open = css.indexOf('{', at);
  return css.slice(open, css.indexOf('}', open));
}

const SPLIT = block(read('web/src/lib/split-divider/SplitDivider.svelte'), '.split-divider:hover::after');
const TOKEN = /var\((--oc-[a-z-]+)\)/.exec(SPLIT)?.[1];

describe('a lit resize line is one color end to end (#3417)', () => {
  const cases: [string, string, string][] = [
    ['rail edge line', 'web/src/lib/session-rail/RailResizeHandle.svelte', '.rail-grip:hover .rail-edge__line'],
    ['bar edge', 'web/src/lib/widget-bars/BarEdge.svelte', '.bar-edge:hover'],
    ['widget gutter', 'web/src/opscenter/engine/grid.css', '.oc-gutter:hover::before'],
    ['page drawer edge', 'web/src/opscenter/page.css', '.oc-page__resize:hover::after'],
    ['sidebar edge', 'client/css/session-sidebar-resize.css', '.session-sidebar-resize-handle:hover::after'],
  ];
  it.each(cases)('%s hover and lit rule paint the split divider token', (_name, file, needle) => {
    expect(TOKEN).toBeTruthy();
    const css = read(file);
    expect(block(css, needle)).toContain(`var(${TOKEN})`);
    const lit = css.slice(css.indexOf('data-line-lit'));
    expect(lit).toContain(`var(${TOKEN})`);
  });
});
