/* the Task Manager */
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test } from 'vitest';

import { reach, resolveImport } from '../../test-support/import-graph';

const WEB = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');
const CELL_HOST = join(WEB, 'src/opscenter/CellHost.svelte');
const CELL_BOOT = join(WEB, 'src/plugins/host/cell-boot.ts');
const KNOWN_CELL_ENTRIES = ['src/main.ts', 'src/popout/main.ts', 'src/widget-harness/main.ts', 'src/widget-preview/main.ts'];

function viteConfigs(): string[] {
  const top = readdirSync(WEB).filter((name) => /^vite(\..+)?\.config\.ts$/.test(name)).map((name) => join(WEB, name));
  const plugins = join(WEB, 'src/plugins');
  const own = readdirSync(plugins).map((name) => join(plugins, name, 'vite.bundle.config.ts')).filter((path) => existsSync(path));
  return [...top, ...own];
}

function entriesOf(config: string): string[] {
  const text = readFileSync(config, 'utf8');
  const out: string[] = [];
  for (const [, spec] of text.matchAll(/new URL\(\s*['"]([^'"]+)['"]\s*,\s*import\.meta\.url\s*\)/g)) {
    const target = resolve(dirname(config), spec!);
    if (target.endsWith('.ts') && existsSync(target)) out.push(target);
    const page = join(target, 'index.html');
    if (!target.endsWith('.ts') && existsSync(page)) {
      for (const [, src] of readFileSync(page, 'utf8').matchAll(/<script[^>]*type="module"[^>]*src="(\.[^"]+)"/g)) out.push(resolve(target, src!));
    }
  }
  return out;
}

function bootsCells(entry: string): boolean {
  const text = readFileSync(entry, 'utf8');
  const imported = [...text.matchAll(/import\s*\{([^}]*)\}\s*from\s*['"]([^'"]+)['"]/g)].some(
    ([, names, spec]) => /\bbootPluginCells\b/.test(names!) && resolveImport(entry, spec!) === CELL_BOOT,
  );
  return imported && /^bootPluginCells\(\);/m.test(text);
}

test('every bundle entry that reaches the cell host imports and calls bootPluginCells', () => {
  const configs = viteConfigs();
  expect(configs.length).toBeGreaterThan(5);
  const drawing: string[] = [];
  for (const config of configs) {
    const entries = entriesOf(config);
    expect(entries, `${relative(WEB, config)}: no entry this test can read`).not.toEqual([]);
    for (const entry of entries) if (reach(entry, { stopAt: CELL_BOOT }).has(CELL_HOST)) drawing.push(relative(WEB, entry));
  }
  const unique = [...new Set(drawing)].sort();
  expect(unique).toEqual(expect.arrayContaining(KNOWN_CELL_ENTRIES));
  expect(unique.filter((entry) => !bootsCells(join(WEB, entry))), 'entries that reach CellHost without bootPluginCells()').toEqual([]);
});
