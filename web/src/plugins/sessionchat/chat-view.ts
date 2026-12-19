import type { BodyCache } from './bodies.svelte';
import type { SendResult, PendingSend } from './sends.svelte';
import type { StepCache, StepProgress } from './steps.svelte';
import type { ChatPhase } from './store-parts';
import type { RowAction } from './api';
import type { ChatBlock, ChatRow, LiveState, TimelineEvent, ToolRun } from './types';

export interface ChatView {
  readonly session: string;
  readonly phase: ChatPhase;
  readonly error: string;
  readonly block: ChatBlock | null;
  readonly events: readonly TimelineEvent[];
  readonly rows: readonly ChatRow[];
  readonly rowErrors: Readonly<Record<string, string>>;
  readonly convOrder: readonly string[];
  readonly hasOlder: boolean;
  readonly loadingOlder: boolean;
  readonly capped: boolean;
  readonly indexingPct: number | null;
  readonly shown: boolean;
  readonly bodies: BodyCache;
  readonly steps: StepCache;
  readonly live: LiveState;
  readonly stepsLive: boolean;
  readonly pending: PendingSend | undefined;
  stepProgress(id: string): StepProgress | null;
  wantBody(eventId: string): void;
  wantRunSteps(run: Pick<ToolRun, 'stepIds'>): void;
  wantStepDetail(eventId: string): void;
  retrySteps(): void;
  loadOlder(): Promise<boolean>;
  load(): Promise<void>;
  act(rowId: string, action: RowAction): Promise<void>;
  retrySend(): Promise<SendResult>;
  discardSend(): void;
}
