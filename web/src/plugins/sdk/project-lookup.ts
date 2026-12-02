import { projects } from '../../opscenter/api/projects.svelte';

export function projectIdOfKey(key: string): number | null {
  return /^[0-9]+$/.test(key) ? Number(key) : null;
}

export function projectNameOfKey(key: string): string | null {
  const id = projectIdOfKey(key);
  if (id === null) return null;
  return projects.data?.find((row) => row.id === id)?.name ?? null;
}
