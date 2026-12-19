import { beforeEach, describe, expect, test, vi } from 'vitest';
import { fetchStep, fetchSteps } from './api';
import { MAX_STEP_IDS } from './step-types';
import type { StepAnswer } from './step-types';

const calls: string[] = [];
vi.mock('../sdk', () => ({
  authFetch: async (path: string): Promise<unknown> => {
    calls.push(path);
    return { session_uuid: 's', steps: [] };
  },
}));

beforeEach(() => { calls.length = 0; });

describe('fetchSteps', () => {
  test('joins the ids, asks for relative paths only when told, and encodes the session', async () => {
    await fetchSteps('adopted:my name', ['a:main:1:0:aa', 'a:main:2:0:bb']);
    await fetchSteps('ses_1', ['a:main:1:0:aa'], true);
    expect(calls[0]).toBe('/sessions/adopted%3Amy%20name/timeline/steps?ids=a%3Amain%3A1%3A0%3Aaa%2Ca%3Amain%3A2%3A0%3Abb');
    expect(calls[1]).toContain('relative=true');
  });

  test('refuses more than the server answers, before any call', () => {
    const ids = Array.from({ length: MAX_STEP_IDS + 1 }, (_, n) => `a:main:${n}:0:aa`);
    expect(() => fetchSteps('ses_1', ids)).toThrow(RangeError);
    expect(calls).toEqual([]);
  });
});

describe('fetchStep', () => {
  test('reads one step by its event id', async () => {
    const got: StepAnswer = (await fetchStep('ses_1', 'a:main:1:0:aa', true)) as StepAnswer;
    expect(calls[0]).toBe('/sessions/ses_1/timeline/steps/a%3Amain%3A1%3A0%3Aaa?relative=true');
    expect(got).toBeDefined();
  });
});
