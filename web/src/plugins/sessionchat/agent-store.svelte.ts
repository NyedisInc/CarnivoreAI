import { isFeatureTopic } from './feed';
import { endOf, statusOf, type AgentRef, type AgentStatus } from './agent-ref.svelte';
import { agentSource } from './agent-source';
import type { ChatView } from './chat-view';
import type { SendResult } from './sends.svelte';
import type { ChatDeps } from './store-parts';
import type { ChatRow, LiveState } from './types';
import type { WindowSource } from './window-source';
import type { WindowPolicy } from './window-policy';
import { WindowStore } from './window-store.svelte';
import { WindowView } from './window-view';
import type { TimelineEvent } from './types';

const NO_ROWS: readonly ChatRow[] = [];
const NO_ROW_ERRORS: Readonly<Record<string, string>> = {};
const NO_CONVERSATIONS: readonly string[] = [];

export class AgentChatStore extends WindowView<string> implements ChatView, WindowPolicy<string> {
  readonly rows = NO_ROWS;
  readonly rowErrors = NO_ROW_ERRORS;
  readonly convOrder = NO_CONVERSATIONS;
  readonly indexingPct = null;
  readonly pending = undefined;
  readonly source: WindowSource<string>;

  constructor(session: string, deps: ChatDeps, readonly ref: AgentRef, source?: WindowSource<string>) {
    super();
    this.source = source ?? agentSource(deps.api, () => this.win.key, ref.thread, ref.agentId);
    new WindowStore(session, deps, this);
  }

  get status(): AgentStatus {
    return statusOf(this.ref.parent.stepProgress(this.ref.stepId), this.events, { ended: endOf(this.ref.parent.events, this.ref.agentId), now: Date.now() });
  }

  get live(): LiveState {
    return this.status === 'running' ? 'working' : 'idle';
  }

  stepsCanFinish(): boolean {
    return this.ref.parent.stepsLive;
  }

  onTopics(topics: string[]): void {
    if (this.win.isDisposed || !isFeatureTopic(topics)) return;
    if (this.shown && !this.win.isLoading) void this.win.load();
    else this.win.markMissed();
  }

  trimmedPlace(_kept: readonly TimelineEvent[], dropped: readonly TimelineEvent[]): string | null {
    const last = dropped[dropped.length - 1];
    return last ? `${last.pos.conv}:${last.pos.file_key}:${last.pos.offset}:${last.pos.serial}` : null;
  }

  async act(): Promise<void> {}

  async retrySend(): Promise<SendResult> {
    return { ok: false, message: '' };
  }

  discardSend(): void {}
}
