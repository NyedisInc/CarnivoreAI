import fs from 'node:fs';
import path from 'node:path';
import { expect, test } from 'vitest';

const read = (rel: string): string => fs.readFileSync(path.join(__dirname, rel), 'utf8');
const QUERY = '@media (pointer: coarse) and (max-width: 1023.98px)';

function blockAfter(css: string, query: string): string {
  const at = css.indexOf(query);
  expect(at, `${query} must exist`).toBeGreaterThan(-1);
  const end = css.indexOf('\n  }\n', at);
  return css.slice(at, end);
}

test('the touch field size is one token of 16px', () => {
  expect(read('../../opscenter/tokens.css')).toMatch(/--oc-fs-field-touch:\s*16px;/);
});

test('the base field and .oc-field read it on a phone, and keep their dense size elsewhere', () => {
  const base = read('elements.css');
  expect(blockAfter(base, QUERY)).toContain('font-size: var(--oc-fs-field-touch)');
  expect(base).toContain('font-size: var(--oc-fs-control);');
  const fields = read('../../opscenter/fields.css');
  expect(blockAfter(fields, QUERY)).toContain('font-size: var(--oc-fs-field-touch)');
  expect(fields).toContain('font-size: 13px;');
});

test('the toolbar lets its search field shrink below the field\'s own width, so a 16px field cannot push the end slot out of the bar', () => {
  const toolbar = read('toolbar.css');
  const rule = toolbar.slice(toolbar.indexOf('.oc-toolbar__search .oc-page__search {'));
  expect(rule.slice(0, rule.indexOf('}'))).toMatch(/min-width:\s*0;/);
});
