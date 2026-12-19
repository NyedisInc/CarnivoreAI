/** @vitest-environment jsdom */
import { afterEach, expect, test } from 'vitest';
import { createRawSnippet, flushSync, mount, unmount } from 'svelte';
import ModalShell from './ModalShell.svelte';

let app: Record<string, unknown> | null = null;
afterEach(() => {
  if (app) unmount(app);
  app = null;
  document.body.innerHTML = '';
});

test('a dialog mounted deep inside a pane lands under document.body, not inside the pane', () => {
  const pane = document.body.appendChild(document.createElement('div'));
  pane.style.setProperty('container', 'oc-pane / inline-size');
  const host = pane.appendChild(document.createElement('div'));
  const children = createRawSnippet(() => ({ render: () => '<p>hi</p>' }));
  app = mount(ModalShell, { target: host, props: { title: 'x', children, onCancel: () => {}, inBody: true } });
  flushSync();
  const overlay = document.querySelector('.modal-overlay');
  expect(overlay).not.toBeNull();
  expect(overlay!.parentElement).toBe(document.body);
  expect(pane.contains(overlay)).toBe(false);
});

test('closing a portaled dialog removes it from the body', () => {
  const host = document.body.appendChild(document.createElement('div'));
  const children = createRawSnippet(() => ({ render: () => '<p>hi</p>' }));
  const a = mount(ModalShell, { target: host, props: { title: 'x', children, onCancel: () => {}, inBody: true } });
  flushSync();
  expect(document.querySelector('.modal-overlay')!.parentElement).toBe(document.body);
  unmount(a);
  expect(document.querySelector('.modal-overlay')).toBeNull();
});

test('without inBody the overlay stays where the caller put it', () => {
  const host = document.body.appendChild(document.createElement('div'));
  const children = createRawSnippet(() => ({ render: () => '<p>hi</p>' }));
  app = mount(ModalShell, { target: host, props: { title: 'x', children, onCancel: () => {} } });
  flushSync();
  expect(document.querySelector('.modal-overlay')!.parentElement).toBe(host);
});
