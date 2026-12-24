import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const css = readFileSync(fileURLToPath(new URL('./large-layout.css', import.meta.url)), 'utf8');

function rule(selector: string): string {
  const match = css.match(new RegExp(`(?:^|\\n)\\s*\\${selector}\\s*\\{([^}]*)\\}`));
  return match?.[1] ?? '';
}

describe('the large view keeps its tabs on screen (#2943)', () => {
  for (const selector of ['.lv', '.lv-main']) {
    it(`${selector} never shrinks below its content`, () => {
      expect(rule(selector)).toMatch(/flex:\s*1 0 auto/);
    });
  }
});

describe('the large view body reads at the body size (#2946 check on staging c77519104a)', () => {
  it('.lv-body sets the body font size, so no tab falls back to the browser default 16px', () => {
    expect(rule('.lv-body')).toMatch(/font-size:\s*var\(--oc-fs-body\)/);
  });
});

