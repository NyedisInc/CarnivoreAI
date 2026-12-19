import type { BodyCache } from './bodies.svelte';
import type { StepCache, StepProgress } from './steps.svelte';
import type { ChatPhase, ChatViewer } from './store-parts';
import type { ChatBlock, TimelineEvent, ToolRun } from './types';
import type { FirstWindow } from './window-source';
import type { WindowStore } from './window-store.svelte';

export class WindowView<T, F extends FirstWindow<T> = FirstWindow<T>> {
  win!: WindowStore<T, F>;

  attach(window: WindowStore<T, F>): void {
    this.win = window;
  }

  get session(): string { return this.win.session; }
  get phase(): ChatPhase { return this.win.phase; }
  get error(): string { return this.win.error; }
  get block(): ChatBlock | null { return this.win.block; }
  get events(): readonly TimelineEvent[] { return this.win.events; }
  get hasOlder(): boolean { return this.win.hasOlder; }
  get loadingOlder(): boolean { return this.win.loadingOlder; }
  get capped(): boolean { return this.win.capped; }
  get shown(): boolean { return this.win.shown; }
  get bodies(): BodyCache { return this.win.bodies; }
  get steps(): StepCache { return this.win.steps; }
  get stepsLive(): boolean { return this.win.stepsLive; }

  stepProgress(id: string): StepProgress | null { return this.win.stepProgress(id); }
  wantBody(eventId: string): void { this.win.wantBody(eventId); }
  wantRunSteps(run: Pick<ToolRun, 'stepIds'>): void { this.win.wantRunSteps(run); }
  wantStepDetail(eventId: string): void { this.win.wantStepDetail(eventId); }
  retrySteps(): void { this.win.retrySteps(); }
  loadOlder(): Promise<boolean> { return this.win.loadOlder(); }
  load(): Promise<void> { return this.win.load(); }
  readForward(): Promise<void> { return this.win.readForward(); }
  catchUp(): void { this.win.catchUp(); }
  start(): void { this.win.start(); }
  dispose(): void { this.win.dispose(); }
  addViewer(): ChatViewer { return this.win.addViewer(); }
}
