import { authFetch } from '../../../sdk';
import type { SlippedRow } from './rail-model';

export async function readSlipped(list: string = 'all'): Promise<SlippedRow[]> {
  const answer = await authFetch<{ items: SlippedRow[] }>(`/cplugs/huddle/slipped?list=${encodeURIComponent(list)}`);
  return answer.items;
}
