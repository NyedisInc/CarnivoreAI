
export type EventKind =
  | 'prompt' | 'reply' | 'tool_call' | 'subagent_start' | 'subagent_end' | 'bg_start' | 'bg_end'
  | 'turn_end' | 'compaction' | 'conversation_switch' | 'rewind' | 'command' | 'notice';

export interface EventPos {
  conv: string;
  file_key: string;
  offset: number;
  serial: string;
}

export interface TimelineEvent {
  id: string;
  pos: EventPos;
  n: number;
  t: string | null;
  thread: string;
  turn: number | null;
  kind: EventKind;
  data: Record<string, unknown>;
  level: number;
  abandoned?: boolean;
}

export interface EventsPage {
  session_uuid: string;
  conv: string;
  file_key: string;
  events: TimelineEvent[];
  next: string | null;
  next_before: number | null;
  older?: string | null;
  end: boolean;
  reset: string | null;
  indexing: { pct: number } | null;
}

export interface StateAnswer {
  session_uuid: string;
  conv: string;
  family: string;
  epoch: string;
  seq: number;
  pos: { main: [number, string | null]; cursor: string | null };
  files: Record<string, [number, string | null]>;
  live: { status: string | null; startup_gate: string | null } | null;
}

export interface BodyAnswer {
  body: string | null;
  truncated: boolean;
  withheld: string | null;
  crosstalk?: { from: string; message_id: string } | null;
}

export interface DeltaFrame {
  type: 'timeline.delta';
  session_uuid: string;
  epoch: string;
  seq: number;
  conv: string;
  moved: Record<string, [number, string | null]>;
  state?: Record<string, unknown>;
  reset?: string[];
}

export type RowState =
  | 'queued' | 'sending' | 'submitted' | 'held_by_claude' | 'delivered' | 'read' | 'answered'
  | 'returned_to_box' | 'uncertain' | 'failed' | 'superseded';

export interface ChatRow {
  id: string;
  session_uuid: string;
  body: string;
  state: RowState;
  reason: string | null;
  offer: string | null;
  stop_kind: string | null;
  bound_event: string | null;
  replaces: string | null;
  client_id?: string | null;
  created_at: number | string | null;
  updated_at: number | string | null;
}

export type ChatLevel = 'talk' | 'work';

export const LEVEL_NUMBER: Readonly<Record<ChatLevel, number>> = { talk: 1, work: 2 };

export type LiveState = 'working' | 'waiting' | 'asleep' | 'ended' | 'idle' | 'unknown';

export type ChatBlock = 'off' | 'codex' | 'remote' | 'unavailable';

export interface ToolRun {
  kind: 'tools';
  key: string;
  calls: number;
  stepIds: string[];
  byTool: Array<[string, number]>;
  seconds: number | null;
  open: boolean;
}

export type ChatItem =
  | { kind: 'message'; key: string; side: 'owner' | 'claude' | 'delivery'; eventId: string | null; row: ChatRow | null; origin: string | null; untyped: boolean; unrecorded: boolean; time: number | null }
  | ToolRun
  | { kind: 'agent'; key: string; phase: 'start' | 'end';  agentType: string; status: string | null; time: number | null }
  | { kind: 'background'; key: string; phase: 'start' | 'end'; bgKind: string; status: string | null; time: number | null }
  | { kind: 'divider'; key: string; what: 'compaction' | 'clear' | 'continued' | 'rewind' | 'conversation'; detail: string | null; time: number | null }
  | { kind: 'notice'; key: string; what: string; time: number | null };
