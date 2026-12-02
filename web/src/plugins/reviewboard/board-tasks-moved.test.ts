import { describe, expect, it } from 'vitest';
import { boardTasksMoved } from './closed-reviews-delta';
import type { TaskManagerDeltaWire } from '../sdk/task-manager-delta';

function frame(items: number[], deleted: number[] = []): TaskManagerDeltaWire {
  return { seq: 1, epoch: 'e', lists: [{ list: '18', items: items.map((id) => ({ id, list: '18', state: 'done' })), deleted }] } as unknown as TaskManagerDeltaWire;
}

describe('boardTasksMoved', () => {
  it('is true when a shown board task changed', () => expect(boardTasksMoved(frame([9]), new Set([9]))).toBe(true));
  it('is true when a shown board task left the live rows (completed or deleted)', () => expect(boardTasksMoved(frame([], [9]), new Set([9]))).toBe(true));
  it('is false for a task no listed board is linked to', () => expect(boardTasksMoved(frame([4], [5]), new Set([9]))).toBe(false));
  it('is false for a frame with no lists', () => expect(boardTasksMoved({ seq: 1, epoch: 'e' } as unknown as TaskManagerDeltaWire, new Set([9]))).toBe(false));
});
