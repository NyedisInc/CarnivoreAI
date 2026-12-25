/** @vitest-environment jsdom */
import { afterEach, expect, test, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';
import type { FloorSession, FloorSource } from '../../sdk';
import { swarmRoster, type RosterAgent } from '../agents/agent-roster.svelte';
import { colorBook, type ColorAgent } from '../swarm/agent-colors.svelte';
import { swarmLook } from '../swarm/characters/look-settings.svelte';
import { sessionAgent } from '../swarm/floor';
import { swarmGround } from '../swarm/ground.svelte';
import { avatarColors } from './avatar-colors.svelte';
import ChatAvatar from './ChatAvatar.svelte';
import type { BurstParty } from './chat-model';

const floor = new SvelteMap<'now', FloorSource>();
const built = vi.hoisted(() => ({ count: 0 }));
vi.mock('../../sdk', async (original) => ({
  ...(await original<Record<string, unknown>>()),
  floorSource: () => floor.get('now') ?? { sessions: [], companies: [], projects: [] },
}));
vi.mock('../swarm/agent-colors.svelte', async (original) => {
  const real = await original<typeof import('../swarm/agent-colors.svelte')>();
  return { ...real, colorBook: (...args: Parameters<typeof real.colorBook>) => { built.count += 1; return real.colorBook(...args); } };
});

let app: ReturnType<typeof mount> | null = null;
afterEach(() => { if (app) unmount(app); app = null; document.body.innerHTML = ''; });

test('a party the node looks cannot find draws a resting character, not the hollow unknown face', () => {
  const party: BurstParty = { key: 'a:80', dir: 'in', path: [{ kind: 'agent', name: 'Ui-Fixes', agent_id: 80 }], agentId: 80,
                              sessionUuid: 'eb900bd3-15e8-b753-18d7-924a425e5624', owner: false };
  app = mount(ChatAvatar, { target: document.body, props: { party, name: 'Ui-Fixes', looks: null } });
  flushSync();
  const face = document.querySelector('[data-state]');
  expect(face).not.toBeNull();
  expect(face?.getAttribute('data-state')).toBe('idle');
});

const session = (sessionUuid: string | null, projectId: number | null, name: string): FloorSession =>
  ({ key: sessionUuid ?? `host:${name}`, name, label: name, sessionId: null, sessionUuid, sessionRowId: null, asleep: false, projectId, projectName: null, harness: null, listing: {} });

const newFloor = (label = 'x'): FloorSource => ({
  companies: [{ id: 1, name: 'A', hue: null }, { id: 2, name: 'B', hue: null }],
  projects: [{ id: 11, name: 'p', companyId: 1 }, { id: 12, name: 'q', companyId: 1 }, { id: 21, name: 'r', companyId: 2 }],
  sessions: [session('u-1', 11, label), session('u-2', 21, label), session(null, 12, 'bare')],
});

test('many faces share one color book, built again only when something that colors it changes', () => {
  const roster = () => ([
    { id: 1, rank: 'project', project_id: 11, company_id: 1 }, { id: 2, rank: 'feature', project_id: 11, company_id: 1 },
    { id: 3, rank: 'project', project_id: 21, company_id: 2 }, { id: 4, rank: 'company', company_id: 2 },
    { id: 5, rank: 'company', project_id: 12, company_id: null },
  ] as RosterAgent[]);
  swarmRoster.agents = roster();
  floor.set('now', newFloor());
  const parties = Array.from({ length: 12 }, (_, i): BurstParty =>
    ({ key: `a:${i}`, dir: 'from', path: [], agentId: 1 + (i % 4), sessionUuid: null, owner: false }));
  const apps = parties.map((party) => mount(ChatAvatar, { target: document.body, props: { party, name: 'n', looks: null } }));
  flushSync();
  built.count = 0;
  const step = (change: () => void): number => { built.count = 0; change(); flushSync(); return built.count; };

  const check = (): void => {
    const now = floor.get('now')!;
    const all: ColorAgent[] = [...swarmRoster.agents, ...now.sessions.map(sessionAgent)];
    const want = colorBook(swarmRoster.agents, now);
    for (const agent of all) expect(avatarColors().of(agent)).toEqual(want.of(agent));
  };
  check();

  expect(step(() => floor.set('now', newFloor('renamed')))).toBe(0);
  expect(step(() => { swarmRoster.agents = roster(); })).toBe(0);

  const edits: Array<[string, () => void]> = [
    ['company hue', () => floor.set('now', { ...newFloor(), companies: [{ id: 1, name: 'A', hue: 200 }, { id: 2, name: 'B', hue: null }] })],
    ['project company', () => floor.set('now', { ...newFloor(), projects: [{ id: 11, name: 'p', companyId: 1 }, { id: 12, name: 'q', companyId: 2 }, { id: 21, name: 'r', companyId: 2 }] })],
    ['session project', () => floor.set('now', { ...newFloor(), sessions: [session('u-1', 21, 'x'), session(null, 11, 'bare')] })],
    ['agent rank', () => { swarmRoster.agents = roster().map((a) => (a.id === 4 ? { ...a, rank: 'alpha' } : a)); }],
    ['chosen slot', () => { swarmRoster.agents = roster().map((a) => (a.id === 2 ? { ...a, color_slot: 5, color_chosen: true } : a)); }],
    ['agent session', () => { swarmRoster.agents = roster().map((a) => (a.id === 2 ? { ...a, session_uuid: 'u-1' } : a)); }],
    ['color mode', () => { swarmLook.color_mode = 'random'; }],
    ['theme ground', () => { swarmGround.ground = swarmGround.ground === 'dark' ? 'light' : 'dark'; }],
  ];
  for (const [what, edit] of edits) {
    expect(step(edit), what).toBe(1);
    check();
  }
  swarmLook.color_mode = 'project';
  apps.forEach((one) => unmount(one));
});
