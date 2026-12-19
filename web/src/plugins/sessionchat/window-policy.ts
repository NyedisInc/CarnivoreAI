import type { DeltaFrame, EventsPage, StateAnswer, TimelineEvent } from './types';
import type { FirstWindow, WindowSource } from './window-source';
import type { WindowStore } from './window-store.svelte';

export interface WindowPolicy<T, F extends FirstWindow<T> = FirstWindow<T>> {
  readonly source: WindowSource<T, F>;
  attach(window: WindowStore<T, F>): void;
  stepsCanFinish(): boolean;
  onTopics(topics: string[]): void;
  stoppedStep?(id: string): boolean;
  onStart?(): void;
  showsLoading?(): boolean;
  readStateForLoad?(): Promise<{ state: StateAnswer; key: string }>;
  stateAdopted?(state: StateAnswer): void;
  beforeAdopt?(first: F, state: StateAnswer): void;
  loadFailed?(error: unknown, run: number): Promise<boolean>;
  loadSettled?(): boolean;
  afterMissed?(): Promise<void>;
  frameDeferred?(frame: DeltaFrame): void;
  heal?(frame: DeltaFrame): Promise<void>;
  alsoReload?(): boolean;
  refreshAll?(): void;
  noCursor?(): Promise<void>;
  forwardRead?(sawPrompt: boolean): void;
  trimmedPlace?(kept: readonly TimelineEvent[], dropped: readonly TimelineEvent[]): T | null;
  olderWhenNone?(events: readonly TimelineEvent[]): T | null;
  olderTarget?(held: T | null): T | null;
  olderRead?(page: EventsPage): void;
  olderFailed?(error: unknown, target: T): boolean;
}
