import { whenLegacyBootComplete } from '../legacy-boot';
import { preferenceField } from '../preferences/field';
import { coerceWaitingGroups, DEFAULT_BELL_GROUPS, DEFAULT_WAITING_GROUPS, WAITING_GROUP_IDS, type WaitingGroupId, type WaitingGroups } from './waiting-groups';

export const WAITING_GROUPS_FIELD = 'sidebar_waiting_groups';

export const BELL_GROUPS_FIELD = 'bell_groups';

export interface GroupSwitches {
  readonly field: ReturnType<typeof preferenceField<WaitingGroups>>;
  readonly state: { groups: WaitingGroups };
  refresh(): WaitingGroups;
  start(target?: Window | null): void;
  save(id: WaitingGroupId, on: boolean): Promise<string | null>;
}

function groupSwitches(fieldName: string, defaults: WaitingGroups): GroupSwitches {
  const field = preferenceField<WaitingGroups>(fieldName, (value) => coerceWaitingGroups(value, defaults), defaults);
  const state = $state<{ groups: WaitingGroups }>({ groups: defaults });
  let started = false;
  const refresh = (): WaitingGroups => {
    const next = field.read();
    if (WAITING_GROUP_IDS.some((id) => state.groups[id] !== next[id])) state.groups = next;
    return state.groups;
  };
  return {
    field,
    state,
    refresh,
    start(target: Window | null = typeof window !== 'undefined' ? window : null): void {
      refresh();
      if (started) return;
      started = true;
      field.follow((groups) => {
        state.groups = groups;
      });
      whenLegacyBootComplete(target, refresh);
    },
    async save(id: WaitingGroupId, on: boolean): Promise<string | null> {
      const why = await field.save({ ...state.groups, [id]: on });
      refresh();
      return why;
    },
  };
}

const bars = groupSwitches(WAITING_GROUPS_FIELD, DEFAULT_WAITING_GROUPS);
const bell = groupSwitches(BELL_GROUPS_FIELD, DEFAULT_BELL_GROUPS);

export const waitingGroupsField = bars.field;

export const sidebarWaitingGroups = bars.state;

export const bellGroups = bell.state;

export const refreshWaitingGroups = bars.refresh;

export const startWaitingGroups = bars.start;

export const saveWaitingGroup = bars.save;

export const startBellGroups = bell.start;

export const saveBellGroup = bell.save;
