import { readFileSync } from 'node:fs';
import { describe, expect, test } from 'vitest';

const css = readFileSync(new URL('../mk2/mk2-design.css', import.meta.url), 'utf8');

function declarations(selector: string): string {
  const match = css.split('\n').find((line) => line.startsWith(`${selector} {`));
  return match ?? '';
}

describe('the larger view has no row wrapper to give back', () => {
  test('`[data-mk2-large]` resets the row give-back margin so the view is centred in its dialog', () => {
    expect(declarations('.mk2-design[data-mk2-large]')).toMatch(/margin-inline:\s*0\b/);
  });

  test('`[data-mk2-large] .tn-tabbody` has a zero flex basis so a body taller than the dialog cannot squeeze the tab strip and cut its labels (RED BEFORE: basis auto shrank the strip 31px to 24px)', () => {
    expect(declarations('.mk2-design[data-mk2-large] .tn-tabbody')).toMatch(/flex:\s*1 1 0\b/);
  });
});
