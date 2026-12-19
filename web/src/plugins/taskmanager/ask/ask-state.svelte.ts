import { keptNoticeKey, t } from '../../sdk';
import { submitNow } from '../task-submit';
import { findItem, huddle } from '../huddle.svelte';
import { applyAnswered } from '../task-manager-optimistic';
import type { HuddleItem } from '../huddle-model';
import { readAsk, submitAsk, type AskOutcome, type AskRead } from './ask-api';
import { refusalSentence } from './ask-refusal';
import { clearAnswerRefusalFor, setNotice, showAnswerRefusal } from './ask-notice.svelte';
import { createAttachments } from '../task-manager-attachments.svelte';
import { uploadFile } from '../task-manager-files-api';
import { itemWhere } from '../task-manager-outbox';
import { boundaryOf } from '../task-manager-boundary';
import { dropAskDraft, readAskDraft, saveAskDraft } from './ask-drafts';
import { EXTRA_KEY, answeredShown, dismissPayload, drawnQuestions, hiddenSkips, nextTimeEdge, payloadOf, progress, recommendable, shownQuestions, takeAll, takeRecommendation, timeIssue, type AskAnswer, type AskProgress, type AskQuestion, type AskValue, type AskValues, type TimeIssue } from './ask-model';

export type Attachments = ReturnType<typeof createAttachments>;

export interface AskController {
  readonly read: AskRead | null;
  readonly loading: boolean;
  readonly missing: boolean;
  readonly error: string;
  readonly submitting: boolean;
  readonly values: AskValues;
  readonly extra: string;
  attachments(key: string): Attachments;
  readonly uploading: boolean;
  readonly questions: AskQuestion[];
  readonly progress: AskProgress;
  timeIssue(nowMs: number): TimeIssue | null;
  timeEdge(nowMs: number): number | null;
  readonly answered: boolean;
  readonly item: HuddleItem | null;
  readonly answers: Record<string, AskAnswer>;
  readonly canTakeAll: number;
  readonly savedExtra: string;
  load(): Promise<void>;
  set(id: string, patch: AskValue): void;
  setExtra(text: string): void;
  take(id: string): void;
  takeAll(): void;
  reset(): void;
  submit(): Promise<boolean>;
  dismiss(): Promise<boolean>;
}

export function createAsk(messageId: number, options: { keepDraft?: boolean } = {}): AskController {
  const kept = options.keepDraft ? readAskDraft(messageId) : null;
  const s = $state({ read: null as AskRead | null, loading: true, missing: false, error: '', submitting: false, values: (kept?.values ?? {}) as AskValues, extra: kept?.extra ?? '' });
  const keep = (): void => {
    if (options.keepDraft) saveAskDraft(messageId, { values: $state.snapshot(s.values) as AskValues, extra: s.extra });
  };
  const pasted = new Map<string, Attachments>();
  const attachments = (key: string): Attachments => {
    let found = pasted.get(key);
    if (!found) {
      found = createAttachments((file) => uploadFile(s.read?.item ?? 0, file));
      pasted.set(key, found);
    }
    return found;
  };
  const withFiles = (): AskValues => {
    const merged: AskValues = { ...s.values };
    for (const [key, box] of pasted) {
      if (key === EXTRA_KEY || !box.ids.length) continue;
      merged[key] = { ...merged[key], files: box.chips.flatMap((c) => (c.status === 'ready' && c.ref ? [{ id: c.ref.id, name: c.ref.name }] : [])) };
    }
    return merged;
  };
  const uploading = (): boolean => [...pasted.values()].some((box) => box.busy);
  const stored = (): AskQuestion[] => s.read?.ask.questions ?? [];
  const drawn = (): AskQuestion[] => drawnQuestions(stored());
  const questions = (): AskQuestion[] => {
    const given = answersNow();
    return s.read?.answered && Object.keys(given).length ? answeredShown(drawn(), given) : shownQuestions(drawn(), s.values);
  };
  const awaitsServer = (): boolean => questions().some((q) => q.future);
  const item = (): HuddleItem | null => (s.read ? findItem(s.read.item) : null);
  const answersNow = (): Record<string, AskAnswer> => item()?.thread.find((m) => m.id === s.read?.answer_message_id)?.answers ?? {};

  async function load(): Promise<void> {
    s.loading = true;
    try {
      s.read = await readAsk(messageId);
      s.missing = s.read === null;
      if (s.read?.answered) dropAskDraft(messageId);
    } catch (error) {
      console.warn('huddle: could not read the question', error);
      s.error = String(error instanceof Error ? error.message : error);
    } finally {
      s.loading = false;
    }
  }

  function set(id: string, patch: AskValue): void {
    s.values[id] = { ...s.values[id], ...patch };
    s.error = '';
    keep();
  }

  function take(id: string): void {
    const q = questions().find((x) => x.id === id);
    const rec = q ? takeRecommendation(q) : null;
    if (rec) set(id, rec);
  }

  /* no longer holds */
  async function submit(): Promise<boolean> {
    if (!s.read || uploading() || progress(questions(), s.values).requiredLeft > 0) return false;
    const issue = timeIssue(questions(), s.values, Date.now());
    if (issue) {
      s.error = timeSentence(issue);
      return false;
    }
    return run(() => ({ ...hiddenSkips(stored(), drawn()), ...payloadOf(questions(), withFiles(), s.extra, attachments(EXTRA_KEY).ids) }), awaitsServer());
  }

  async function dismiss(): Promise<boolean> {
    return run(() => dismissPayload(stored()));
  }

  /* the Task Manager */
  async function run(payload: () => Record<string, Record<string, unknown>>, awaited = false): Promise<boolean> {
    if (s.submitting || !s.read || s.read.answered) return false;
    s.submitting = true;
    s.error = '';
    const body = payload();
    const entered = { values: $state.snapshot(s.values) as AskValues, extra: s.extra };
    const target = item();
    let undo: () => void = () => {};
    if (!awaited) {
      dropAskDraft(messageId);
      undo = target ? applyAnswered(target, messageId) : undo;
      s.read.answered = true;
    }
    const list = target?.list;
    let release: (ok: boolean) => void = () => {};
    const answerSaved = new Promise<boolean>((resolve) => { release = resolve; });
    const work = (async (): Promise<boolean> => {
      let saved = false;
      let reread = false;
      const last: { refused: AskOutcome | null } = { refused: null };
      const save = async (): Promise<boolean> => {
        const out = await submitAsk(messageId, body, { list: list ?? null, item: target?.id ?? null, title: target ? itemWhere(target) : '', ackThrough: boundaryOf(target), questions: stored() });
        saved = out.ok;
        if (out.ok) clearAnswerRefusalFor(messageId);
        if (out.kept) setNotice(t(keptNoticeKey()), target?.id);
        if (!out.ok) {
          last.refused = out;
          s.error = sentenceOf(out, target);
          if (out.code === 'task_manager_answered') { reread = true; await load(); }
        }
        if (awaited) {
          s.submitting = false;
          if (out.ok) {
            dropAskDraft(messageId);
            if (target) applyAnswered(target, messageId);
            if (s.read) s.read.answered = true;
          }
          release(out.ok);
        }
        return out.ok && !out.kept;
      };
      if (!list) await save();
      else await submitNow(list, save);
      s.submitting = false;
      if (awaited) {
        release(saved);
        return saved;
      }
      if (!saved) {
        if (options.keepDraft && !readAskDraft(messageId)) saveAskDraft(messageId, entered);
        undo();
        if (s.read && !reread) s.read.answered = false;
        const named = last.refused?.question;
        if (s.error && named) showAnswerRefusal(messageId, named.item ?? target?.id ?? null, s.error);
        else if (s.error) setNotice(s.error, target?.id);
      }
      return saved;
    })();
    void work;
    return awaited ? answerSaved : true;
  }

  /* pick a later time */
  function timeSentence(issue: TimeIssue): string {
    const target = item();
    const rule = { needed: 'time_needed', past: 'time_past', invalid: 'time' }[issue.kind];
    return refusalSentence(t, { id: issue.id, rule, item: target?.id ?? null }, { title: target ? itemWhere(target) : '', questions: stored(), reason: '' });
  }

  function sentenceOf(out: AskOutcome, target: HuddleItem | null): string {
    if (!out.question) return out.error;
    return refusalSentence(t, out.question, { title: target ? itemWhere(target) : '', questions: stored(), reason: out.error });
  }

  return {
    get read() { return s.read; },
    get loading() { return s.loading; },
    get missing() { return s.missing; },
    get error() { return s.error; },
    get submitting() { return s.submitting; },
    get values() { return s.values; },
    get extra() { return s.extra; },
    attachments,
    get uploading() { return uploading(); },
    get savedExtra() { return item()?.thread.find((m) => m.id === s.read?.answer_message_id)?.answers?.[EXTRA_KEY]?.text ?? ''; },
    get questions() { return questions(); },
    get progress() { return progress(questions(), s.values); },
    timeIssue: (nowMs: number) => timeIssue(questions(), s.values, nowMs),
    timeEdge: (nowMs: number) => nextTimeEdge(questions(), s.values, nowMs),
    get answered() { return s.read?.answered === true; },
    get item() { return item(); },
    get answers() { return answersNow(); },
    get canTakeAll() { return recommendable(questions(), s.values); },
    load,
    set,
    take,
    takeAll() { s.values = takeAll(questions(), s.values); keep(); },
    setExtra(text: string) { s.extra = text; s.error = ''; keep(); },
    reset() { s.values = {}; s.extra = ''; s.error = ''; pasted.forEach((box) => box.clear()); dropAskDraft(messageId); },
    submit,
    dismiss,
  };
}
