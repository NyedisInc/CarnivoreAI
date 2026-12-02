/** @vitest-environment jsdom */
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, expect, test } from 'vitest';
import MainViewHost from './MainViewHost.svelte';
import Empty from './fixtures/MainViewFixture.svelte';
import { WIDTH_STORAGE_KEY } from '../menu-page/menu-page-width';

afterEach(() => { document.body.innerHTML = ''; window.localStorage.clear(); });

test('the main view paints the shared drawer width and draws the resize handle', () => {
  window.localStorage.setItem(WIDTH_STORAGE_KEY, '900');
  const host = document.createElement('div');
  host.id = 'plugin-main-view';
  document.body.append(host);
  const app = mount(MainViewHost, { target: host, props: { body: Empty } });
  flushSync();
  const page = host.querySelector<HTMLElement>('.oc-page[data-plugin-main-view]')!;
  expect(page.querySelector('.oc-page__resize[role="separator"]')).not.toBeNull();
  expect(page.style.getPropertyValue('--oc-drawer-w')).toMatch(/^\d+(\.\d+)?px$/);
  unmount(app);
});
