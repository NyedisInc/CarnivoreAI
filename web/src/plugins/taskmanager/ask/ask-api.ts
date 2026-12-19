import { ApiError, authFetch, t } from '../../sdk';
import { refusalCode } from '../huddle-model';
import { explain, pushIsLive, refreshTaskManager, trackWrite } from '../huddle.svelte';
import { answersText, outboxPost, settleRefusedAnswers } from '../task-manager-outbox';
import { answerLines } from './ask-outbox-words';
import type { AskAnswer, AskQuestion } from './ask-model';

export interface AskRead {
  item: number;
  message: number;
  typed: boolean;
  ask: { context: string; questions: AskQuestion[] };
  answered: boolean;
  answer_message_id: number | null;
}

export interface AskRefusedQuestion {
  id: string;
  rule: string;
  item: number | null;
}

export interface AskOutcome {
  ok: boolean;
  error: string;
  code: string | null;
  question?: AskRefusedQuestion;
  /* the server did not answer */
  kept?: boolean;
}

export interface AskWhere { list: string | null; item: number | null; title: string; ackThrough?: number; questions?: readonly AskQuestion[] }

export async function readAsk(messageId: number): Promise<AskRead | null> {
  try {
    return await authFetch<AskRead>(`/cplugs/huddle/questions/${messageId}`);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

/* the server did not answer */
export async function submitAsk(messageId: number, answers: Record<string, Record<string, unknown>>, where: AskWhere = { list: null, item: null, title: '' }): Promise<AskOutcome> {
  try {
    const out = await trackWrite(() => outboxPost({
      kind: 'answer', path: `/cplugs/huddle/questions/${messageId}/answer`, body: where.ackThrough === undefined ? { answers } : { answers, ack_through: where.ackThrough }, idempotent: false, sendList: where.list,
      where: where.title, text: where.questions ? answerLines(where.questions, answers, t) || answersText(answers) : answersText(answers), list: where.list, item: where.item,
    }));
    if (out.kept) return { ok: true, error: '', code: null, kept: true };
    settleRefusedAnswers(`/cplugs/huddle/questions/${messageId}/answer`);
    if (!pushIsLive()) void refreshTaskManager();
    return { ok: true, error: '', code: null };
  } catch (error) {
    void refreshTaskManager();
    const code = error instanceof ApiError ? refusalCode(error.payload) : null;
    const detail = (error instanceof ApiError ? (error.payload as { detail?: { detail?: string } } | null)?.detail?.detail : '') ?? '';
    const question = error instanceof ApiError ? refusedQuestion(error.payload) : null;
    return { ok: false, error: code === 'task_manager_invalid' && detail ? detail : explain(error), code, ...(question ? { question } : {}) };
  }
}

export function refusedQuestion(payload: unknown): AskRefusedQuestion | null {
  const raw: unknown = (payload as { detail?: { question?: unknown } } | null)?.detail?.question;
  if (!raw || typeof raw !== 'object') return null;
  const { id, rule, item } = raw as Record<string, unknown>;
  if (typeof id !== 'string' || typeof rule !== 'string') return null;
  return { id, rule, item: typeof item === 'number' ? item : null };
}

export type AskAnswers = Record<string, AskAnswer>;
