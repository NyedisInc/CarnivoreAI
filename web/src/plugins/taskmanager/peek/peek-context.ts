/* the Task Manager */

export const PEEK_CONTEXT = Symbol('task-manager-peek');

export interface PeekContext {
  landed(answer: unknown): void;
  reread(): void;
}
