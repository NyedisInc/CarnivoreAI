import type { WidgetFixtures } from './types';

const NOW = 1_790_000_000;

function run(n: number, over: Record<string, unknown>): unknown {
  const id = `run_${String(n).padStart(12, '0')}`;
  return {
    id, started_by: 'owner', label: null, command: 'make test', working_dir: '/work/billing-api', computer: 'studio', session_id: null, tmux_name: null,
    started_at: NOW - 600 * n, ended_at: NOW - 600 * n + 90, exit_code: 0, outcome: 'exited', output_tail: '', attachable: false, session: null, ...over,
  };
}

export const runsFixtures: WidgetFixtures = {
  data: {
    'GET /runs': {
      runs: [
        run(1, { label: 'nightly export', command: './export.sh', ended_at: null, exit_code: null, outcome: 'running', session_id: 'ses_run00001', attachable: true }),
        run(2, { label: 'unit tests' }),
        run(3, { label: 'lint', command: 'npm run lint', exit_code: 2 }),
        run(4, { label: 'long import', command: './import.sh', exit_code: null, outcome: 'stopped' }),
        run(5, { label: 'deploy check', command: './check.sh', exit_code: null, ended_at: null, outcome: 'failed' }),
      ],
    },
  },
  empty: { 'GET /runs': { runs: [] } },
};
