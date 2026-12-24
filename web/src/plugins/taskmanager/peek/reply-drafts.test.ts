import { describe, expect, test } from 'vitest';
import { MAX_DRAFTS, readDraft, refusedWords, restoreDraft, saveDraft, watchDraft, forgetDraft, watchCleared } from './reply-drafts';

describe('reply drafts', () => {
  test('a saved draft is read back, per task, and an unknown task reads empty', () => {
    saveDraft(1, 'one');
    saveDraft(2, 'two');
    expect([readDraft(1), readDraft(2), readDraft(3)]).toEqual(['one', 'two', '']);
  });

  test('saving an empty text forgets the draft (a send or a cleared box leaves nothing behind)', () => {
    saveDraft(4, 'words');
    saveDraft(4, '');
    expect(readDraft(4)).toBe('');
  });

  test('only the newest drafts are kept: the oldest goes first', () => {
    for (let i = 0; i < MAX_DRAFTS + 3; i += 1) saveDraft(1000 + i, `draft ${i}`);
    expect(readDraft(1000)).toBe('');
    expect(readDraft(1000 + MAX_DRAFTS + 2)).toBe(`draft ${MAX_DRAFTS + 2}`);
  });
});

describe('a refused reply that comes back', () => {
  test('with nothing newer it becomes the draft, and says so', () => {
    expect(restoreDraft(21, 'the refused words')).toBe('restored');
    expect(readDraft(21)).toBe('the refused words');
  });

  test('with a newer draft BOTH are kept, the refused words in front (RED before: the refused words were dropped)', () => {
    saveDraft(22, 'typed since');
    expect(restoreDraft(22, 'the refused words')).toBe('merged');
    expect(readDraft(22)).toBe('the refused words\ntyped since');
  });

  test('the same refusal reported twice does not double the words', () => {
    saveDraft(23, 'newer');
    restoreDraft(23, 'refused');
    expect(restoreDraft(23, 'refused')).toBe('none');
    expect(readDraft(23)).toBe('refused\nnewer');
  });

  test('an open box is told once, and a box that already starts with the words is left alone', () => {
    const heard: string[] = [];
    const stop = watchDraft(24, (text) => heard.push(text));
    restoreDraft(24, 'words');
    stop();
    expect(heard).toEqual(['words']);
  });

  test('the notice quotes only the start of long words', () => {
    expect(refusedWords('short')).toBe('short');
    expect(refusedWords('x'.repeat(90))).toBe(`${'x'.repeat(60)}...`);
  });
});

describe('a send forgets the draft in every open box', () => {
  test('forgetDraft empties the kept draft and tells each open box of that task only', () => {
    saveDraft(31, 'sent');
    let mine = 0;
    let other = 0;
    const stopMine = watchCleared(31, () => { mine += 1; });
    const stopOther = watchCleared(32, () => { other += 1; });
    forgetDraft(31);
    stopMine();
    stopOther();
    expect([readDraft(31), mine, other]).toEqual(['', 1, 0]);
  });
});
