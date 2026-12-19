import type { Delivery } from './deliveries';

const CARNIVORE_SOURCES: ReadonlySet<string> = new Set(['carnivore', 'plugin:carnivore:carnivore']);

export function isCarnivoreSource(source: string | null): boolean {
  return source !== null && CARNIVORE_SOURCES.has(source);
}

function numberIn(text: string, pattern: RegExp): number | null {
  const found = pattern.exec(text);
  return found && found[1] ? Number(found[1]) : null;
}

function made(listKey: string | null, fields: Partial<Delivery>): Delivery {
  return { kind: 'task_manager', from: null, what: 'changed', itemId: null, listKey, named: null, body: '', ...fields };
}

function itemIds(inner: string): number[] {
  const found = /\bitem ids?\s+(\d+(?:\s*,\s*\d+)*)/i.exec(inner);
  return found ? found[1]!.split(',').map((id) => Number(id.trim())) : [];
}

export function taskManagerDelivery(listKey: string | null, inner: string): Delivery {
  const typed = /\binbox: the owner typed this into the add box;[\s\S]*?Raw text: "([\s\S]*?)"\.(?:\s+The entry carries|\s+the [\w ]+ list for|\s*$)/.exec(inner);
  if (typed) return made(listKey, { what: 'added', body: typed[1]!.trim() });
  if (/^\s*[a-z ]{3,20} nudge:/i.test(inner)) return made(listKey, { what: 'nudge' });
  if (/\bthe owner replied\b/i.test(inner)) {
    return made(listKey, { what: 'replied', itemId: numberIn(inner, /\btask\s+(\d+)\s+\(message\s+\d+\)/i) ?? itemIds(inner)[0] ?? null });
  }
  const due = /\ba scheduled \w+ came due: item (\d+), "([\s\S]*?)"\.\s/.exec(inner);
  if (due) return made(listKey, { what: 'scheduled', itemId: Number(due[1]), named: due[2]!.trim() || null });
  const ids = itemIds(inner);
  if (ids.length > 1) return made(listKey, { what: 'items' });
  return made(listKey, { what: 'changed', itemId: ids[0] ?? null });
}
