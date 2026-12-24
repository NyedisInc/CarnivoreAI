/** @vitest-environment jsdom */
import { afterEach, describe, expect, test } from 'vitest';

import { askLastSessionLead } from './confirm';

afterEach(() => {
    document.body.innerHTML = '';
});

/** Let Svelte's effects and any queued microtasks run. */
async function settle(): Promise<void> {
    for (let i = 0; i < 6; i += 1) await Promise.resolve();
}

function choice(value: string): HTMLElement {
    const button = document.querySelector<HTMLElement>(`[data-last-session-lead-choice="${value}"]`);
    if (!button) throw new Error(`no ${value} button`);
    return button;
}

describe('askLastSessionLead', () => {
    test('names the project and offers the three choices', async () => {
        const answer = askLastSessionLead({ project: 'Fleet' });
        await settle();
        expect(document.querySelector('[data-last-session-lead]')?.textContent).toContain('Fleet');
        expect(['archive_project', 'sleep_instead', 'archive_anyway'].every((v) => document.querySelector(`[data-last-session-lead-choice="${v}"]`))).toBe(true);
        choice('sleep_instead').click();
        expect(await answer).toBe('sleep_instead');
    });

    test.each(['archive_project', 'archive_anyway'])('a click on %s answers it', async (value) => {
        const answer = askLastSessionLead({ project: 'Fleet' });
        await settle();
        choice(value).click();
        expect(await answer).toBe(value);
    });

    test('the cancel button answers null', async () => {
        const answer = askLastSessionLead({ project: 'Fleet' });
        await settle();
        const cancel = [...document.querySelectorAll('button')].find((b) => b.textContent?.includes('cancel'));
        cancel!.click();
        expect(await answer).toBeNull();
    });
});
