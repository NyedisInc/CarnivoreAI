import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';

const SUFFIXES = ['', '.ts', '.js', '.svelte', '/index.ts', '/index.js'];
const IMPORT = /(?:import|export)(\s[^'"]*?)from\s*['"]([^'"]+)['"]|import\s*['"]([^'"]+)['"]|import\(\s*['"]([^'"]+)['"]\s*\)/g;
const GLOB = /import\.meta\.glob(?:<[^()]*>)?\(\s*['"](\.[^'"*]*)\*([^'"*]*)['"]([^)]*)/g;

function typeOnly(clause: string): boolean {
  const text = clause.trim();
  if (/^type[\s{]/.test(text)) return true;
  const names = /^\{([^}]*)\}$/.exec(text)?.[1]?.split(',').map((n) => n.trim()).filter(Boolean);
  return !!names && names.length > 0 && names.every((n) => /^type\s/.test(n));
}

export function resolveImport(from: string, spec: string): string | null {
  if (!spec.startsWith('.')) return null;
  const base = resolve(dirname(from), spec);
  for (const suffix of SUFFIXES) {
    const path = base + suffix;
    if (existsSync(path) && statSync(path).isFile()) return path;
  }
  return null;
}

function globFiles(from: string, head: string, tail: string): string[] {
  const folder = resolve(dirname(from), head.endsWith('/') ? head : dirname(head));
  if (!existsSync(folder)) return [];
  return readdirSync(folder).map((name) => join(folder, name + tail)).filter((path) => existsSync(path) && statSync(path).isFile());
}

export function reach(entry: string, options: { atOnce?: boolean; stopAt?: string } = {}): Map<string, string | null> {
  const seen = new Map<string, string | null>([[entry, null]]);
  const queue = [entry];
  while (queue.length) {
    const file = queue.shift()!;
    if (file === options.stopAt) continue;
    if (!/\.(ts|js|svelte)$/.test(file)) continue;
    const text = readFileSync(file, 'utf8');
    const found: string[] = [];
    for (const match of text.matchAll(IMPORT)) {
      if (match[1] !== undefined && typeOnly(match[1])) continue;
      if (options.atOnce && match[4] !== undefined) continue;
      const hit = resolveImport(file, match[2] ?? match[3] ?? match[4]!);
      if (hit) found.push(hit);
    }
    for (const [, head, tail, rest] of text.matchAll(GLOB)) {
      if (options.atOnce && !/eager:\s*true/.test(rest!)) continue;
      found.push(...globFiles(file, head!, tail!));
    }
    for (const hit of found) {
      if (seen.has(hit)) continue;
      seen.set(hit, file);
      queue.push(hit);
    }
  }
  return seen;
}
