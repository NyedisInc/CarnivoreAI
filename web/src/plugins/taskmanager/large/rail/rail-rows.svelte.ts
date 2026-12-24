import { t } from '../../../sdk';
import { holdTaskRows, listNameOf, statusKey, statusOf, taskGroups, type TaskStatus } from '../task-bridge';
import { sessionLabelOfKey } from '../reader-sessions.svelte';
import { NEEDS_YOU_GROUP, STATE_WORD_KEYS, type RailNames, type RailRow } from './rail-model';
import { listLabel } from '../../task-manager-schedule-project';

export interface RailChoice { value: string; label: string }

export function liveRailRows(): RailRow[] {
  return taskGroups()
    .flatMap((g) => g.items)
    .filter((i) => !i.placeholder && !i.deleted)
    .map((i) => ({
      id: i.id,
      list: i.list,
      title: i.title,
      text: i.text,
      note: i.note,
      status: statusOf(i),
      needs_you: i.needs_you === true,
      unread: i.unread === true,
      created_at: i.created_at ?? 0,
      updated_at: i.updated_at ?? i.created_at ?? 0,
      group: i.group ?? null,
      owner_session_key: i.owner_session_key,
      tagged_session_key: i.tagged_session_key,
      start_trigger: i.start_trigger,
      attached: i.attached,
    }));
}

export function holdRailRows(): () => void {
  return holdTaskRows();
}

export function projectWords(list: string): string {
  return listLabel(list, listNameOf(list));
}

export function projectChoices(): RailChoice[] {
  return taskGroups().filter((g) => g.items.length > 0).map((g) => ({ value: g.list, label: projectWords(g.list) }));
}

export function groupChoices(project: string): RailChoice[] {
  const groups = taskGroups().find((g) => g.list === project)?.groups ?? [];
  return groups.map((g) => ({ value: String(g.id), label: g.name }));
}

export function sessionChoices(rows: readonly RailRow[]): RailChoice[] {
  const keys = new Set<string>();
  for (const row of rows) for (const key of [row.owner_session_key, row.tagged_session_key]) if (key) keys.add(key);
  return [...keys].map((key) => ({ value: key, label: sessionLabelOfKey(key, key) })).sort((a, b) => a.label.localeCompare(b.label));
}

export function railNames(): RailNames {
  return {
    project: projectWords,
    session: (key) => (key ? sessionLabelOfKey(key, key) : t('cplug.taskmanager.large.rail.no_session')),
    state: (group) => (group === NEEDS_YOU_GROUP ? t('cplug.taskmanager.large.rail.state_needs_you')
      : STATE_WORD_KEYS[group] ? t(STATE_WORD_KEYS[group]) : t(statusKey(group as TaskStatus))),
  };
}
