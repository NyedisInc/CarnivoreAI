import { keyboardMayLand } from '../../../lib/session-faces/focus-claim';

const LOOK_EVERY_MS = 50;
const LOOK_FOR_MS = 2000;

function chatBox(tab: string): HTMLElement | null {
  const pane = [...document.querySelectorAll<HTMLElement>('[data-tab-pane]')].find((el) => el.dataset.tabPane === tab);
  if (!pane || pane.hasAttribute('inert') || pane.classList.contains('oc-tabpane-hidden')) return null;
  return pane.querySelector<HTMLElement>('[data-sc-input]');
}

export function landChatBoxKeyboard(tab: string): () => void {
  const until = Date.now() + LOOK_FOR_MS;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false;
  const look = (): void => {
    if (stopped) return;
    const box = chatBox(tab);
    if (box) {
      if (keyboardMayLand(box)) box.focus({ preventScroll: true });
      return;
    }
    if (Date.now() < until) timer = setTimeout(look, LOOK_EVERY_MS);
  };
  look();
  return () => {
    stopped = true;
    if (timer !== undefined) clearTimeout(timer);
  };
}
