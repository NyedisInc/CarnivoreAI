import { dueLabel, type DueWords } from './task-manager-schedule';
import type { HuddleItem, ItemWait } from './huddle-model';

export interface WaitLine {
  on: string;
  check: string;
  extended: string;
  /* owner has been asked */
  asked: boolean;
  hold: boolean;
  next: string;
  target: number | null;
}

export interface WaitWords {
  t: (key: string, params?: Record<string, string | number>) => string;
  due: DueWords;
}

export function waitLine(item: HuddleItem, now: Date, words: WaitWords, locale?: string): WaitLine {
  const wait = item.wait;
  const none: WaitLine = { on: '', check: '', extended: '', asked: false, hold: false, next: '', target: null };
  if (item.state !== 'waiting') return none;
  const hold = (item.blockers ?? []).find((b) => b.kind === 'children');
  if (!wait && hold) return { ...none, on: words.t('cplug.taskmanager.wait.forks', { count: hold.holding ?? 0 }), hold: true };
  if (!wait) return none;
  return {
    on: words.t('cplug.taskmanager.wait.on', { what: wait.waiting_on, by: dueLabel(wait.expect_by, now, words.due, locale) }),
    check: wait.check_kind ? words.t('cplug.taskmanager.wait.check', { kind: words.t(`cplug.taskmanager.wait.check_kind.${wait.check_kind}`) }) : '',
    extended: wait.extended && wait.extend_reason ? words.t('cplug.taskmanager.wait.extended', { reason: wait.extend_reason }) : '',
    asked: wait.status === 'escalated',
    hold: false,
    ...nextPart(wait, now, words, locale),
  };
}

function nextPart(wait: ItemWait, now: Date, words: WaitWords, locale?: string): Pick<WaitLine, 'next' | 'target'> {
  if (wait.check_kind === 'item_state' && wait.check_item) {
    const next = words.t('cplug.taskmanager.wait.next_item', { title: wait.check_item_title ?? '', state: wait.check_state ?? '' });
    return { next, target: wait.check_item };
  }
  if (wait.check_next_at) return { next: words.t('cplug.taskmanager.wait.next_check', { when: dueLabel(wait.check_next_at, now, words.due, locale) }), target: null };
  return { next: words.t('cplug.taskmanager.wait.next_back', { when: dueLabel(wait.deadline, now, words.due, locale) }), target: null };
}

export interface WaitedOnEntry {
  id: number;
  label: string;
}

export function waitedOnBy(waiters: ReadonlyArray<{ id: number; title: string }> | undefined, words: WaitWords): WaitedOnEntry[] {
  return (waiters ?? []).map((w) => ({ id: w.id, label: words.t('cplug.taskmanager.wait.watched', { title: w.title }) }));
}

export interface WaitChip {
  label: string;
  overdue: boolean;
  hold: boolean;
}

export function waitChip(item: HuddleItem, now: Date, words: WaitWords, locale?: string): WaitChip | null {
  if (item.state !== 'waiting') return null;
  const wait = item.wait;
  if (!wait) {
    const hold = (item.blockers ?? []).find((b) => b.kind === 'children');
    return hold ? { label: words.t('cplug.taskmanager.wait.chip_forks'), overdue: false, hold: true } : null;
  }
  return {
    label: words.t('cplug.taskmanager.wait.chip', { by: dueLabel(wait.expect_by, now, words.due, locale) }),
    overdue: wait.expect_by * 1000 < now.getTime(),
    hold: false,
  };
}
