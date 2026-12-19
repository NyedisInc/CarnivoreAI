
export type StepKind =
  | 'read' | 'edit' | 'write' | 'command' | 'search' | 'web' | 'agent' | 'browser' | 'task' | 'message' | 'question' | 'skill' | 'other';

export type StepUnavailableReason =
  | 'bad_id' | 'other_session' | 'stale' | 'not_a_step' | 'transcript_unavailable' | 'too_large' | 'malformed' | 'no_file';

export interface StepUnavailable {
  id: string;
  available: false;
  reason: StepUnavailableReason;
}

export interface StepQuestion {
  header: string | null;
  question: string | null;
  answer: string | null;
}

export interface StepSummary {
  id: string;
  available: true;
  kind: StepKind;
  name: string;
  target: string;
  state: StepState;
  started: string | null;
  ended: string | null;
  agent?: StepAgent | null;
  questions?: StepQuestion[];
}

export interface StepsAnswer {
  session_uuid: string;
  steps: Array<StepSummary | StepUnavailable>;
}

export interface StepText {
  text: string;
  truncated: boolean;
  chars: number | null;
}

/* was not found */
export type StepState = 'done' | 'failed' | 'running' | 'interrupted' | 'unknown';

export interface StepAgent {
  id: string;
  thread: string | null;
}

export interface StepDetail extends Omit<StepSummary, 'available'> {
  available: true;
  session_uuid: string;
  failed: boolean;
  input: Record<string, string>;
  input_truncated: boolean;
  input_chars: number;
  result: StepText | null;
  error: StepText | null;
  agent: StepAgent | null;
}

export type StepAnswer = StepDetail | (StepUnavailable & { session_uuid: string });

export const MAX_STEP_IDS = 100;
