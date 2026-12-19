import type { StepReaders } from '../steps.svelte';
import type { StepAnswer, StepDetail, StepsAnswer } from '../step-types';
import { summaryOf } from './chat';

export const flush = async (): Promise<void> => { for (let i = 0; i < 6; i += 1) await Promise.resolve(); };

export function detail(id: string, state: StepDetail['state'] = 'done'): StepDetail {
  return { session_uuid: 's', id, available: true, kind: 'command', name: 'Bash', target: 'ls', started: null, ended: null, state, failed: false, input: {}, input_truncated: false, input_chars: 0, result: null, error: null, agent: null };
}

export function harness(): { readers: StepReaders; lists: string[][]; details: string[]; open: Array<() => void>; fail: { list: boolean; detail: Error | null }; state: { value: StepDetail['state'] }; listState: { value: StepDetail['state'] } } {
  const lists: string[][] = [];
  const details: string[] = [];
  const open: Array<() => void> = [];
  const fail = { list: false, detail: null as Error | null };
  const state = { value: 'done' as StepDetail['state'] };
  const listState = { value: 'done' as StepDetail['state'] };
  const readers: StepReaders = {
    async list(ids): Promise<StepsAnswer> {
      lists.push([...ids]);
      await new Promise<void>((resolve) => open.push(resolve));
      if (fail.list) throw new Error('down');
      return { session_uuid: 's', steps: ids.map((id) => (id.startsWith('gone') ? { id, available: false as const, reason: 'stale' as const } : summaryOf(id, { target: id, state: listState.value, started: '2026-12-11T10:00:00Z', ended: listState.value === 'running' ? null : '2026-12-11T10:00:03Z' }))) };
    },
    async detail(id): Promise<StepAnswer> {
      details.push(id);
      await new Promise<void>((resolve) => open.push(resolve));
      if (fail.detail) throw fail.detail;
      return detail(id, state.value);
    },
  };
  return { readers, lists, details, open, fail, state, listState };
}

export async function releaseAll(h: { open: Array<() => void> }): Promise<void> {
  for (let i = 0; i < 6; i += 1) {
    await flush();
    for (const release of h.open.splice(0)) release();
  }
  await flush();
}

