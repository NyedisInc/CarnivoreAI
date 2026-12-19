import { showSessionTab } from '../../opscenter/engine/show-session-tab';
import { isMobile } from '../drawer/pin';
import { endArrivalHold } from './arrival-hold';
import { announceKeyboardRequest } from './pane-face.svelte';

interface AppLike { focusTerminal?: (names?: string[]) => void }

const TEXT_FIELD = 'input, textarea, select, [contenteditable=""], [contenteditable="true"]';
const TERMINAL_INPUT = '.xterm-helper-textarea';

function editorHasFocus(): boolean {
  const here = document.activeElement;
  return here instanceof Element && here.matches(TEXT_FIELD) && !here.matches(TERMINAL_INPUT);
}

export function handOpenRowToPane(row: Element): void {
  const app = (globalThis as { App?: AppLike }).App;
  if (isMobile() || editorHasFocus() || typeof app?.focusTerminal !== 'function') {
    endArrivalHold();
    return;
  }
  announceKeyboardRequest();
  const sessionId = row.getAttribute('data-session-id') ?? '';
  if (sessionId !== '') showSessionTab(sessionId);
  const names = [sessionId, row.getAttribute('data-name') ?? ''].filter((name) => name !== '');
  app.focusTerminal(names);
}
