import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const source = readFileSync(new URL('./TaskManagerRowPosts.svelte', import.meta.url), 'utf8');

describe('a post\'s attachments', () => {
  it('sit in a region the tooltip skips, for the artifact card and for plain files', () => {
    const wrappers = source.match(/<div class="tkm-post-files"[^>]*>/g) ?? [];
    expect(wrappers).toHaveLength(2);
    for (const tag of wrappers) expect(tag).toContain('data-tooltip-off');
  });

  it('paint above the close cue layer', () => {
    expect(source).toMatch(/\.tkm-post-files \{\s*position: relative;\s*\}/);
  });
});
