/** @vitest-environment jsdom */
import { afterEach, describe, expect, test } from 'vitest';
import { flushSync, mount, tick, unmount } from 'svelte';
import PeekReplacedAnswers from './PeekReplacedAnswers.svelte';
import { harness } from './replaced-answers.harness.svelte';
import { dropAskDraft, saveAskDraft } from '../ask/ask-drafts';
import { setLocale } from '../../../lib/i18n/index.svelte';

setLocale('en');
const FORM = [{ id: 'a', type: 'short_text', prompt: 'Which plan?', required: true }];
const ask = (id: number, answered: boolean) => ({ id, item_id: 1, author: 'claude', kind: 'question', text: 'q', answered, created_at: id, seq: id, form: FORM });
let app: ReturnType<typeof mount> | null = null;

afterEach(() => { if (app) unmount(app); app = null; dropAskDraft(31); document.body.innerHTML = ''; harness.item = { id: 1, thread: [] } as never; harness.shown = null; });

function draw(): HTMLElement {
  const host = document.createElement('div');
  document.body.appendChild(host);
  app = mount(PeekReplacedAnswers, { target: host, props: harness });
  flushSync();
  return host;
}

describe('the replaced-answers line', () => {
  test('a draft saved after the first draw shows once the question is replaced', async () => {
    harness.item = { id: 1, thread: [ask(31, false)] } as never;
    harness.shown = 31;
    const host = draw();
    saveAskDraft(31, { values: { a: { text: 'my typed words' } }, extra: '' });
    harness.item = { id: 1, thread: [ask(31, false), ask(32, false)] } as never;
    harness.shown = 32;
    await tick();
    flushSync();
    expect(host.querySelector('[data-task-manager-peek-replaced="31"]')).not.toBeNull();
    expect(host.textContent).toContain('my typed words');
  });

  test('a form whose question was answered elsewhere is not called replaced', async () => {
    saveAskDraft(31, { values: { a: { text: 'my typed words' } }, extra: '' });
    harness.item = { id: 1, thread: [ask(31, false)] } as never;
    harness.shown = 31;
    const host = draw();
    harness.item = { id: 1, thread: [ask(31, true), { ...ask(40, true), kind: 'answer', author: 'joe', answers_to: 31 }] } as never;
    harness.shown = null;
    await tick();
    flushSync();
    expect(host.querySelector('[data-task-manager-peek-replaced]')).toBeNull();
  });
});
