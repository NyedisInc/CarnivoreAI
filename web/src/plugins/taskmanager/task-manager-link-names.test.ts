/** @vitest-environment jsdom */
import { describe, expect, test } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';

import { linkNamesOf, nameLinks } from './task-manager-link-names';
import TaskManagerMarkdown from './TaskManagerMarkdown.svelte';

const BOARD = 'https://example.test/cplugs/reviewboard/b/20261013-bottom-bar';
const names = [{ match: '20261013-bottom-bar', name: 'bottom bar' }, { match: 'aaaa1111', name: 'spec.pdf' }];

describe('fix 4: link labels name what they open', () => {
  test('a generic label or a bare address to a named board or file becomes its name; a descriptive label or another address is left alone', () => {
    expect(nameLinks(`board is up: [link](${BOARD})`, names)).toBe(`board is up: [bottom bar](${BOARD})`);
    expect(nameLinks(`open ${BOARD}.`, names)).toBe(`open [bottom bar](${BOARD}).`);
    expect(nameLinks('[here](https://example.test/files/aaaa1111)', names)).toBe('[spec.pdf](https://example.test/files/aaaa1111)');
    expect(nameLinks(`[the new header mockup](${BOARD})`, names)).toBe(`[the new header mockup](${BOARD})`);
    expect(nameLinks('[link](https://elsewhere.test/page)', names)).toBe('[link](https://elsewhere.test/page)');
    expect(nameLinks('no links here', names)).toBe('no links here');
  });

  test('a message names its board, round, files and artifact', () => {
    expect(linkNamesOf({ board: { slug: 'b1', revision: 'r2', title: 'bottom bar', summary: '' }, files: [{ id: 'f1', name: 'spec.pdf', mime: '', size: 1, image: false }] }))
      .toEqual([{ match: 'b1', name: 'bottom bar' }, { match: 'f1', name: 'spec.pdf' }]);
  });

  test('the markdown draws the name as the link text, still one click to the address', () => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    const app = mount(TaskManagerMarkdown, { target: host, props: { text: `r2 is posted [link](${BOARD})`, names } });
    flushSync();
    const link = host.querySelector('a') as HTMLAnchorElement;
    expect(link.textContent).toBe('bottom bar');
    expect(link.getAttribute('href')).toBe(BOARD);
    unmount(app);
  });
});
