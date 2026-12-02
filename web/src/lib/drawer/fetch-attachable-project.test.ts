/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, it } from 'vitest';
import { setDrawerEnv } from './env';
import { setViewClassSource } from './view-class';
import { init } from './closed-visibility.svelte';
import { load } from './fetch';
import { projectBuckets } from './bucketing';

const NAME = 'carnivore_dead_worker';

beforeEach(() => { localStorage.clear(); setDrawerEnv(null); setViewClassSource(() => 'desktop'); init(); });
afterEach(() => {
    setViewClassSource(null); setDrawerEnv(null);
    delete (globalThis as Record<string, unknown>).API;
});

const stubApi = (attachable: unknown[]) => {
    (globalThis as Record<string, unknown>).API = {
        listAttachableSessions: async () => attachable,
        listSessions: async () => [],
        listSessionRecords: async () => [],
        listSessionCompanions: async () => [],
    };
};

it('an attachable-only dead pane with a project_id is filed in that project band, not rogue', async () => {
    stubApi([{ name: NAME, created_at_epoch: 5, agent_type: 'codex', agent_family: 'codex', status: 'dead', project_id: 7, project_name: 'api-service' }]);
    const rows = (await load(null)).rows;
    const buckets = projectBuckets(rows);
    expect(buckets.map((b) => b.label)).toEqual(['api-service']);
    expect(buckets[0].rows.map((r) => r.name)).toEqual([NAME]);
});

it('an attachable row with no project still lands in rogue agents (null stays null)', async () => {
    stubApi([{ name: NAME, created_at_epoch: 5, agent_type: 'codex', agent_family: 'codex', status: 'dead', project_id: null, project_name: null }]);
    const buckets = projectBuckets((await load(null)).rows);
    expect(buckets.map((b) => b.label)).toEqual(['rogue agents']);
});
