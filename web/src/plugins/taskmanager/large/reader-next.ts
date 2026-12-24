import { waitLine, type WaitWords } from '../task-manager-wait';
import { dueLabel, dueState } from '../task-manager-schedule';

type NextSource = Parameters<typeof waitLine>[0];

export function nextLine(item: NextSource, now: Date, words: WaitWords, locale?: string): string {
  if (item.state === 'waiting') return waitLine(item, now, words, locale).next;
  const trigger = item.start_trigger;
  if (!trigger || dueState(item) !== 'pending') return '';
  return words.t('cplug.taskmanager.large.facts.next_scheduled', { time: dueLabel(trigger.fire_at, now, words.due, locale) });
}
