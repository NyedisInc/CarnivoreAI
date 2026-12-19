/** @vitest-environment jsdom */
import { afterEach, describe, expect, test } from 'vitest';
import { unmount } from 'svelte';
import { draw, det, rows, settle } from './fixtures/work-draw.test-helpers';
import { ev, summaryOf } from './fixtures/chat';
import { drafts } from './drafts.svelte';
import { sends } from './sends.svelte';
import type { StepQuestion } from './step-types';

afterEach(() => {
  document.body.innerHTML = '';
  drafts.clear();
  sends.reset();
});

const asked = (n: number): StepQuestion[] => Array.from({ length: n }, (_, i) => ({ header: `Q${i + 1}`, question: `which thing ${i + 1}?`, answer: i === 1 ? null : `pick ${i + 1}` }));
const events = [ev(10, 'prompt'), ev(20, 'tool_call', { name: 'AskUserQuestion' }), ev(30, 'reply')];

async function open(questions: StepQuestion[]): ReturnType<typeof draw> {
  const d = await draw(events, (api) => {
    api.stepsAnswer = (ids) => ids.map((id) => summaryOf(id, { kind: 'question', name: 'AskUserQuestion', target: questions[0]!.question, questions } as never));
    api.stepAnswer = (id) => det(id, { kind: 'question', name: 'AskUserQuestion', target: questions[0]!.question, questions, input: { questions: 'raw json' }, result: { text: 'User has answered', truncated: false, chars: 17 } } as never);
  });
  (d.target.querySelector('.sc-wk-sum') as HTMLElement | null)?.click();
  await settle();
  return d;
}

describe('an ask with several questions', () => {
  test('is titled "asked 3 questions", not with its first question', async () => {
    const { target, app } = await open(asked(3));
    const row = rows(target)[0]!;
    expect(row.textContent).toContain('asked 3 questions');
    expect(row.textContent).not.toContain('which thing 1?');
    unmount(app, { outro: false });
  });

  test('lists every question with its answer when opened, and says so for one with none', async () => {
    const { target, app } = await open(asked(3));
    rows(target)[0]!.click();
    await settle();
    const lines = [...target.querySelectorAll('[data-sc-question]')].map((el) => el.textContent!.replace(/\s+/g, ' ').trim());
    expect(lines).toHaveLength(3);
    expect(lines[0]).toContain('which thing 1?');
    expect(lines[0]).toContain('pick 1');
    expect(lines[1]).toContain('no answer');
    unmount(app, { outro: false });
  });

  test('a single question keeps today\'s title and today\'s detail', async () => {
    const { target, app } = await open(asked(1));
    const row = rows(target)[0]!;
    expect(row.textContent).toContain('which thing 1?');
    row.click();
    await settle();
    expect(target.querySelectorAll('[data-sc-question]')).toHaveLength(0);
    unmount(app, { outro: false });
  });
});
