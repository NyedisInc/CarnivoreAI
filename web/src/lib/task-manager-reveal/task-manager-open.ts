import { ApiError, authFetch } from '../../opscenter/api/auth.svelte';
import { refusalText } from '../automations/format';

export interface FocusRefusal {
  reason: string;
  gone: boolean;
}

/* the Task Manager */
export async function focusTaskManagerItem(list: string, id: number): Promise<FocusRefusal | null> {
  try {
    await authFetch('/cplugs/huddle/focus', { method: 'POST', body: JSON.stringify({ list, items: [id], open: id }) });
  } catch (error) {
    return { reason: refusalText(error), gone: error instanceof ApiError && error.status === 404 };
  }
  return null;
}
