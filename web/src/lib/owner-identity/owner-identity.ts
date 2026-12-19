
import { bridge, isSaved, SAVE_UNAVAILABLE, type WriteOutcome } from '../zone-shell/preference-field';
import { t } from '../i18n/index.svelte';

export const NAME_FIELD = 'owner_display_name';
export const ALIASES_FIELD = 'owner_aliases';

export const NAME_MAX = 60;

export interface OwnerIdentity {
  name: string;
  aliases: string[];
}

export function asName(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

export function asAliases(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((a): a is string => typeof a === 'string') : [];
}

export function parseAliases(text: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of text.split(',')) {
    const alias = part.trim();
    if (alias && !seen.has(alias.toLowerCase())) {
      seen.add(alias.toLowerCase());
      out.push(alias);
    }
  }
  return out;
}

export function readOwnerIdentity(): OwnerIdentity {
  const found = bridge();
  return {
    name: asName(found?.read(NAME_FIELD, () => null)),
    aliases: asAliases(found?.read(ALIASES_FIELD, () => null)),
  };
}

export async function saveOwnerIdentity(identity: OwnerIdentity): Promise<string | null> {
  const found = bridge();
  if (!found) return SAVE_UNAVAILABLE;
  const name = identity.name.trim();
  const result: WriteOutcome | null = await found.writeMany([
    { field: NAME_FIELD, value: name || null, localWriter: () => {} },
    { field: ALIASES_FIELD, value: identity.aliases, localWriter: () => {} },
  ]);
  if (isSaved(result)) return null;
  return result?.detail || result?.status || t('prefs.save.no_answer');
}

export function followOwnerIdentity(apply: (identity: OwnerIdentity) => void): () => void {
  const found = bridge();
  if (!found || typeof found.follow !== 'function') return () => {};
  const stops = [NAME_FIELD, ALIASES_FIELD].map((field) => found.follow(field, () => apply(readOwnerIdentity())));
  return () => stops.forEach((stop) => stop());
}
