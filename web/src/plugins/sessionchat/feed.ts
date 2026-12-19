import { LIVENESS, resourcePush } from '../sdk';
import { onEventFrame } from '../sdk/terminal';
import type { DeltaFrame } from './types';

export const DELTA_FRAME = 'timeline.delta';
export const TIMELINE_TOPIC = 'timeline';
export const ROWS_TOPIC = 'cplug.sessionchat.rows';
export const FEATURE_TOPICS: readonly string[] = ['cplugs', 'settings'];
export const FALLBACK_MS = 15_000;

export interface ChatFeed {
  onFrame(handler: (frame: DeltaFrame) => void): () => void;
  onTopics(handler: (topics: string[]) => void): () => void;
  live(): boolean;
  fallback(refresh: () => void): () => void;
}

export function pageFeed(): ChatFeed {
  return {
    onFrame: (handler) => onEventFrame<DeltaFrame>(DELTA_FRAME, handler),
    onTopics: (handler) => resourcePush().onChange(handler),
    live: () => resourcePush().isLive(TIMELINE_TOPIC) && resourcePush().isLive(ROWS_TOPIC),
    fallback: (refresh) => resourcePush().pushOrPoll(refresh, FALLBACK_MS, [TIMELINE_TOPIC, ROWS_TOPIC]),
  };
}

export function isRowsTopic(topic: string, sessionUuid: string | null): boolean {
  return topic === ROWS_TOPIC || (sessionUuid !== null && topic === `${ROWS_TOPIC}:${sessionUuid}`);
}

export function isFeatureTopic(topics: readonly string[]): boolean {
  return topics.some((topic) => FEATURE_TOPICS.includes(topic));
}

export function isLiveness(topics: readonly string[]): boolean {
  return topics.includes(LIVENESS);
}
