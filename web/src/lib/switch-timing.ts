import { legacyGlobal } from './legacy-globals';

export interface SwitchTimingApi {
  from(how: 'sidebar' | 'keyboard' | 'layout' | 'other'): void;
  mark(step: 'open_ms' | 'list_ms' | 'live_ms', nav?: unknown): void;
  panes(nav: unknown, count: number, controllers: readonly unknown[]): void;
  reuse(controllers: readonly unknown[]): void;
  opened(what: 'question_card', start: number): void;
}

export function switchTiming(): SwitchTimingApi | undefined {
  return legacyGlobal<SwitchTimingApi>('SwitchTiming');
}
