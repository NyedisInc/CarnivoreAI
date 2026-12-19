import { resource, type Resource } from '../../opscenter/api/poll.svelte';
import { authFetch } from '../../opscenter/api/auth.svelte';
import type { RunInfo } from '../runs/runs-api';
import { RUNS_POLL_MS, RUNS_TOPIC } from '../runs/runs-store.svelte';

export interface RunFacts {
    id: string;
    outcome: RunInfo['outcome'];
    exit_code: number | null;
}

export function viewRunPath(cplugId: string, view: string): string {
    return `/cplug-owner/view-run?cplug_id=${encodeURIComponent(cplugId)}&view=${encodeURIComponent(view)}`;
}

export function runFacts(run: Pick<RunInfo, 'id' | 'outcome' | 'exit_code'>): RunFacts {
    return { id: run.id, outcome: run.outcome, exit_code: run.exit_code };
}

export function readViewRun(cplugId: string, view: string): Resource<{ run: RunInfo | null }> {
    return resource<{ run: RunInfo | null }>(() => authFetch(viewRunPath(cplugId, view)), {
        intervalMs: RUNS_POLL_MS, topics: [RUNS_TOPIC], name: 'cplug-view-run', demo: () => ({ run: null }),
    });
}
