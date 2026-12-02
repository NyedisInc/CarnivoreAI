import { readFileSync } from 'node:fs';
import { describe, expect, test } from 'vitest';
import { cssRules, type CssRule } from '../lib/base/css-rules';

const rules: CssRule[] = cssRules(readFileSync(`${process.cwd()}/src/opscenter/page-tools.css`, 'utf8'));

function phoneLineRowSelectors(value: string): string[] {
  return rules
    .filter((r) => r.decls['flex-wrap'] === value && r.within.some((w) => w.includes('max-width: 767px')))
    .flatMap((r) => r.selector.split(',').map((s) => s.trim()))
    .filter((s) => s.endsWith("[data-tool-row='line']"));
}

describe('the phone one-line tool row', () => {
  test('a line row is nowrap by default', () => {
    expect(phoneLineRowSelectors('nowrap')).toContain(".oc-page__bar[data-tool-row='line']");
  });

  test('the wrap exception covers an embedded row and a hosted row', () => {
    const wraps = phoneLineRowSelectors('wrap');
    expect(wraps).toContain(".oc-page--embedded .oc-page__bar[data-tool-row='line']");
    expect(wraps).toContain(".oc-page__bar[data-hosted][data-tool-row='line']");
  });

  test('the hosted row is in the container whose query gives its search the whole first row', () => {
    const container = rules.find((r) => r.decls.container === 'oc-embar / inline-size');
    expect(container?.selector).toContain('.oc-page__bar[data-hosted]');
  });
});
