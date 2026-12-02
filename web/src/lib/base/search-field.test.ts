import { readFileSync } from 'node:fs';
import { describe, expect, test } from 'vitest';
import { cssRules, type CssRule } from './css-rules';

function sheet(rel: string): CssRule[] {
  return cssRules(readFileSync(`${process.cwd()}/src/${rel}`, 'utf8'));
}

describe('the clearable search keeps its clear key room', () => {
  test('the clearable search sets the room and its field reads it', () => {
    const rules = sheet('lib/base/search-field.css');
    expect(rules.find((r) => r.selector === '.oc-search-clearable')?.decls['--oc-search-end-pad']).toBe('var(--oc-space-5)');
    expect(rules.find((r) => r.selector === '.oc-search-clearable .oc-field')?.decls['padding-right']).toBe('var(--oc-search-end-pad)');
  });

  test('the phone omnibar bare field keeps that room at its end', () => {
    const omni = sheet('opscenter/page.css').find(
      (r) => r.selector === '.oc-titlebar__omni-row .oc-field' && r.within.some((w) => w.includes('max-width: 767px')),
    );
    expect(omni?.decls.padding).toBe('0 var(--oc-search-end-pad, 0) 0 0');
  });

  test('the clearable search names no page-kit class (review 2 minor 6)', () => {
    const selectors = sheet('lib/base/search-field.css').map((r) => r.selector).filter((s) => s.includes('.oc-search-clearable'));
    expect(selectors.length).toBeGreaterThan(0);
    expect(selectors.filter((s) => s.includes('.oc-page__'))).toEqual([]);
  });
});
