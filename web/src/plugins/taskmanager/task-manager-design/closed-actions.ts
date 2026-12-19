/* the Task Manager */
import { t } from '../../sdk';
import { approveNow } from '../task-submit';
import { refusalWords, undoCompletion, type Delivery } from './closed-api';

type Task = Parameters<typeof approveNow>[0];

export function reopenTask(item: Task): Promise<boolean> {
  return approveNow(item, false);
}

export type UndoOutcome = { delivery: Delivery } | { refused: string };

export async function undoTask(item: Pick<Task, 'id' | 'revision'>): Promise<UndoOutcome> {
  try {
    return { delivery: (await undoCompletion(item)).retraction };
  } catch (error) {
    return { refused: refusalWords(error) };
  }
}

export function retractionNotice(delivery: Delivery): string {
  return `${delivery.text} · ${t('cplug.taskmanager.panel.retract_to_agent', { status: t(`cplug.taskmanager.panel.retract_${delivery.status}`) })}`;
}
