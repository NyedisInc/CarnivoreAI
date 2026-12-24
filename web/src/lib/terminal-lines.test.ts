/** @vitest-environment node */
import { readFileSync } from 'node:fs';
import { expect, test } from 'vitest';
import { SCROLLBACK_ROWS } from './terminal-lines';

const read = (path: string): string => readFileSync(new URL(path, import.meta.url), 'utf8');

test('the compiled tree keeps the same line limit as every other terminal', () => {
    const shared = /var SCROLLBACK_ROWS = (\d+);/.exec(read('../../../client/js/terminal-client-factory.js'));
    expect(SCROLLBACK_ROWS).toBe(Number(shared![1]));
    for (const viewer of ['../opscenter/cells/terminal-viewer/Cell.svelte', '../spectate/SpectatePage.svelte']) {
        expect(read(viewer), viewer).toMatch(/scrollback: SCROLLBACK_ROWS,/);
    }
});
