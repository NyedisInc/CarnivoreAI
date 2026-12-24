import { ApiError } from '../sdk';

export const OPEN_QUESTIONS_CODE = 'open_questions';
export const CONFIRM_FIELD = 'confirm_open_questions';

export function openQuestionCount(error: unknown): number | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const detail = (error.payload as { detail?: { code?: unknown; count?: unknown } } | null)?.detail;
  if (detail?.code !== OPEN_QUESTIONS_CODE) return null;
  return typeof detail.count === 'number' && detail.count > 0 ? detail.count : 1;
}
