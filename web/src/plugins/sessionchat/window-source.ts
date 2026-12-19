import type { ConvRank } from './events';
import type { DeltaFrame, EventsPage, StateAnswer, TimelineEvent } from './types';

export type FrameVerdict = 'reload' | 'forward' | 'none';

export interface FirstWindow<T> {
  page: EventsPage;
  cursor: string | null;
  older: T | null;
}

export interface OlderWindow<T> {
  page: EventsPage;
  next: T | null;
}

export interface WindowSource<T, F extends FirstWindow<T> = FirstWindow<T>> {
  readonly rank: ConvRank;
  readonly keep?: (event: TimelineEvent) => boolean;
  readonly maxEvents?: number;
  newest(signal: AbortSignal, state: StateAnswer): Promise<F>;
  forward(cursor: string, limit: number, signal: AbortSignal): Promise<EventsPage>;
  older(place: T, signal: AbortSignal): Promise<OlderWindow<T>>;
  verdict(frame: DeltaFrame, offset: number): FrameVerdict;
}
