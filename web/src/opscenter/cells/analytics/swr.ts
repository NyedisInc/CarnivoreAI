import type { QueryBody } from './types';

export function planShape(bodies: QueryBody[], contextMetrics: string[]): string {
  return JSON.stringify({
    contextMetrics,
    bodies: bodies.map(({ from: _from, to: _to, comparison: _comparison, ...rest }) => rest),
  });
}

export function holdWhileRefreshing<T>(previousShape: string | null, nextShape: string, held: T, empty: T): T {
  return previousShape !== null && previousShape === nextShape ? held : empty;
}
