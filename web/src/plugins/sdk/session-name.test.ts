import { afterEach, expect, test, vi } from 'vitest';

vi.mock('../../lib/listing-push/boot', () => ({ whenListingPushBooted: (fn: () => void) => fn() }));

type Row = { label: string | null; tmux_session: string | null; session: { id: string } };
const globals = globalThis as { ListingPush?: unknown; SessionLabel?: unknown };

function serve(row: Row, resolver?: { resolve(r: { label: string | null; name: string | null }): string | null }): void {
  globals.ListingPush = { rows: (name: string) => (name === 'list' ? [row] : null), onChange: () => () => {} };
  globals.SessionLabel = resolver;
}

async function fresh(): Promise<(id: string | null) => string> {
  vi.resetModules();
  return (await import('./sessions.svelte')).sessionName;
}

afterEach(() => {
  delete globals.ListingPush;
  delete globals.SessionLabel;
});

const strip = { resolve: (r: { label: string | null; name: string | null }) => r.label ?? (r.name ?? '').replace(/^carnivore_/, '') };

test('a session nobody renamed is named like the drawer names it (the tmux name without its prefix)', async () => {
  serve({ label: null, tmux_session: 'carnivore_chatc', session: { id: 'ses_1' } }, strip);
  expect((await fresh())('ses_1')).toBe('chatc');
});

test('a renamed session shows its label', async () => {
  serve({ label: 'billing api', tmux_session: 'carnivore_chatc', session: { id: 'ses_1' } }, strip);
  expect((await fresh())('ses_1')).toBe('billing api');
});

test('without the page resolver the label, else the tmux name, is used; no row or no id is blank', async () => {
  serve({ label: null, tmux_session: 'carnivore_chatc', session: { id: 'ses_1' } });
  const name = await fresh();
  expect(name('ses_1')).toBe('carnivore_chatc');
  expect(name('ses_2')).toBe('');
  expect(name(null)).toBe('');
});
