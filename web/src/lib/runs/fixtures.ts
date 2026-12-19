import type { RunInfo } from './runs-api';

export function run(over: Partial<RunInfo> = {}): RunInfo {
  return {
    id: 'run_aaaaaaaaaaaa', started_by: 'owner', label: null, command: 'make-test', working_dir: '/work/app', computer: 'mini',
    session_id: 'ses_run00001', tmux_name: 'carnivore_run-aaaaaaaaaaaa', started_at: 1000, ended_at: null, exit_code: null,
    outcome: 'running', output_tail: '', attachable: true, session: { id: 'ses_run00001' }, closes_at: null,
    ...over,
  };
}
