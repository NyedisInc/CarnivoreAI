import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, test } from 'vitest';

const here = new URL('.', import.meta.url).pathname;
const read = (name: string): string => readFileSync(join(here, name), 'utf8');

describe('dead code is gone', () => {
  test('the second grouping module and its store getter are gone (the model keeps the one grouping)', () => {
    expect(existsSync(join(here, 'work-runs.ts'))).toBe(false);
    expect(read('store.svelte.ts')).not.toContain('workRuns');
  });

  test('toolCounts, steps.reset and the three unused catalog keys are gone', () => {
    expect(read('format.ts')).not.toContain('toolCounts');
    expect(read('steps.svelte.ts')).not.toMatch(/\breset\(\)/);
    const catalog = read('catalog.en.js');
    for (const key of ['work.show_steps', 'work.hide_steps', 'work.no_input']) expect(catalog).not.toContain(`'cplug.sessionchat.${key}'`);
  });
});

describe('stale text is corrected', () => {
  test('the step types header does not say no screen draws them', () => {
    expect(read('step-types.ts')).not.toContain('no screen draws');
  });

  test('the section 20 title and the detail route docstring are current', () => {
    const docs = readFileSync(join(here, '../../../../docs/timeline.md'), 'utf8');
    expect(docs).not.toContain('(server and typed client only)');
    expect(readFileSync(join(here, '../../../../src/api/timeline/routes.py'), 'utf8')).toContain('(done, failed, running, interrupted, unknown)');
  });
});

describe('size', () => {
  test.each(['chat.css', 'work.css', 'delivery-line.css'])('%s stays under the 500 line guideline', (file) => {
    expect(read(file).split('\n').length).toBeLessThanOrEqual(500);
  });
});
