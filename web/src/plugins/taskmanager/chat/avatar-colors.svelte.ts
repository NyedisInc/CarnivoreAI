import { floorSource, type FloorSession } from '../../sdk';
import { swarmRoster } from '../agents/agent-roster.svelte';
import { colorBook, type ColorAgent, type ColorBook, type ColorSource } from '../swarm/agent-colors.svelte';
import { swarmLook, type ColorMode } from '../swarm/characters/look-settings.svelte';
import type { Ground } from '../swarm/characters/palette';
import { swarmGround } from '../swarm/ground.svelte';

interface ColorFacts {
  agents: ColorAgent[];
  floor: ColorSource;
  mode: ColorMode;
  ground: Ground;
}

function colorSession({ key, sessionUuid, sessionRowId, projectId }: FloorSession): FloorSession {
  return { key: sessionUuid ? '' : key, sessionUuid, sessionRowId, projectId, name: '', label: '', sessionId: null, asleep: false, projectName: null, harness: null, listing: {} };
}

function readFacts(): string {
  const floor = floorSource();
  const facts: ColorFacts = {
    agents: swarmRoster.agents.map(({ id, rank, company_id, project_id, color_slot, color_chosen, session_row_id, session_uuid }) =>
      ({ id, rank, company_id, project_id, color_slot, color_chosen, session_row_id, session_uuid })),
    floor: {
      sessions: floor.sessions.map(colorSession),
      companies: floor.companies.map(({ id, hue }) => ({ id, name: '', hue })),
      projects: floor.projects.map(({ id, companyId }) => ({ id, name: '', companyId })),
    },
    mode: swarmLook.color_mode,
    ground: swarmGround.ground,
  };
  return JSON.stringify(facts);
}

function bookOf(facts: string): ColorBook {
  const { agents, floor, mode, ground } = JSON.parse(facts) as ColorFacts;
  return colorBook(agents, floor, mode, ground);
}

const facts = $derived(readFacts());
const book = $derived(bookOf(facts));

export function avatarColors(): ColorBook {
  return book;
}
