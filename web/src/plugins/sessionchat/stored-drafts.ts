
export const DRAFTS_KEY = 'carnivore.sessionchat.drafts.v1';
export const DRAFT_KEY_PREFIX = 'carnivore.sessionchat.draft.v2.';

export function wipeStoredDrafts(): void {
  try {
    for (const name of Object.keys(localStorage)) if (name === DRAFTS_KEY || name.startsWith(DRAFT_KEY_PREFIX)) localStorage.removeItem(name);
  } catch {
  }
}

if (typeof globalThis.addEventListener === 'function') globalThis.addEventListener('logged-out', wipeStoredDrafts);
