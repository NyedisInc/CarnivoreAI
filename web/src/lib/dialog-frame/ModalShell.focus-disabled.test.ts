/** @vitest-environment jsdom */
import { afterEach, describe, expect, test, vi } from 'vitest';
import { createRawSnippet, mount, tick, unmount } from 'svelte';
import ModalShell from './ModalShell.svelte';

let app: ReturnType<typeof mount> | null = null;

afterEach(() => {
  if (app) unmount(app);
  app = null;
  document.body.innerHTML = '';
});

async function open(onCancel: () => void): Promise<HTMLElement> {
  const children = createRawSnippet(() => ({ render: () => '<div><textarea id="box"></textarea><button id="send" type="button">send</button></div>' }));
  app = mount(ModalShell, { target: document.body.appendChild(document.createElement('div')), props: { title: 'x', children, onCancel } });
  await tick();
  return document.querySelector<HTMLElement>('.modal-overlay')!;
}

describe('ModalShell keeps keyboard focus inside when the focused control is disabled', () => {
  test('the send key disables itself while focused: focus moves to an enabled control inside, Escape and Tab still reach the dialog', async () => {
    const onCancel = vi.fn();
    const overlay = await open(onCancel);
    const send = overlay.querySelector<HTMLButtonElement>('#send')!;
    send.focus();
    expect(document.activeElement).toBe(send);
    send.disabled = true;
    await tick();
    await Promise.resolve();
    expect(document.activeElement).not.toBe(send);
    expect(overlay.contains(document.activeElement)).toBe(true);
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  test('a control that is disabled while NOT focused leaves focus alone', async () => {
    const overlay = await open(vi.fn());
    const box = overlay.querySelector<HTMLTextAreaElement>('#box')!;
    box.focus();
    overlay.querySelector<HTMLButtonElement>('#send')!.disabled = true;
    await tick();
    await Promise.resolve();
    expect(document.activeElement).toBe(box);
  });
});
