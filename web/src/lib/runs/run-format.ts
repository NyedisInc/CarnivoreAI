import type { TagTone } from '../base/classes';
import { t } from '../i18n/index.svelte';
import { formatDuration } from '../../opscenter/viz/format';
import type { RunInfo } from './runs-api';

export const TITLE_CHARS = 80;
const PLUGIN_PREFIX = 'plugin:';

export function runTitle(run: Pick<RunInfo, 'label' | 'command'>): string {
  const label = (run.label ?? '').trim();
  if (label) return label;
  const first = run.command.split('\n').map((line) => line.trim()).find((line) => line !== '') ?? '';
  return first.length > TITLE_CHARS ? `${first.slice(0, TITLE_CHARS - 1)}…` : first;
}

export function outcomeWord(run: Pick<RunInfo, 'outcome' | 'exit_code'>): string {
  switch (run.outcome) {
    case 'running': return t('runs.outcome.running');
    case 'exited': return t('runs.outcome.exited', { code: run.exit_code ?? '?' });
    case 'stopped': return t('runs.outcome.stopped');
    case 'gone': return t('runs.outcome.gone');
    default: return t('runs.outcome.failed');
  }
}

export function outcomeTone(run: Pick<RunInfo, 'outcome' | 'exit_code'>): TagTone {
  switch (run.outcome) {
    case 'running': return 'info';
    case 'exited': return run.exit_code === 0 ? 'ok' : 'danger';
    case 'failed': return 'danger';
    default: return 'warn';
  }
}

export function runLength(run: Pick<RunInfo, 'started_at' | 'ended_at'>, nowSeconds: number): string {
  return formatDuration((run.ended_at ?? nowSeconds) - run.started_at);
}

export function startedBy(run: Pick<RunInfo, 'started_by'>): string {
  return run.started_by.startsWith(PLUGIN_PREFIX) ? run.started_by.slice(PLUGIN_PREFIX.length) : t('runs.by.owner');
}

export function isLive(run: Pick<RunInfo, 'outcome'>): boolean {
  return run.outcome === 'running';
}

export function closingSeconds(run: Pick<RunInfo, 'closes_at'>, nowSeconds: number): number | null {
  return run.closes_at == null ? null : Math.max(0, Math.ceil(run.closes_at - nowSeconds));
}
