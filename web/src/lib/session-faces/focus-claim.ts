
const FREE_SPOTS = '[data-tool="face"], [data-tool="overflow"], [role="menuitem"], [role="menuitemcheckbox"], [role="tab"], .session-sidebar-row';

const SIDEBAR_ROW = '.session-sidebar-row';

const TERMINAL_INPUT = '.xterm-helper-textarea';

const FACE_LAYER = '[data-pane-face]';

function terminalIsFree(input: Element, face: Element): boolean {
  if (face.closest(FACE_LAYER)?.parentElement?.contains(input)) return true;
  const pane = input.closest('[data-tab-pane]');
  return pane !== null && (pane.hasAttribute('inert') || pane.classList.contains('oc-tabpane-hidden'));
}

const REQUEST_FRESH_MS = 25_000;

interface KeyboardRequest { held: Element | null; at: number; gesture: boolean; tabbed: boolean }

let request: KeyboardRequest | null = null;

export const NAVIGATION_BEGIN_EVENT = 'carnivore:navigation-begin';

export function noteKeyboardRequest(gesture = false): void {
  const here = typeof document === 'undefined' ? null : document.activeElement;
  const spot = here === document.body || here === document.documentElement ? null : here;
  request = { held: gesture ? spot : null, at: Date.now(), gesture, tabbed: false };
}

function onNavigationBegin(event: Event): void {
  noteKeyboardRequest((event as CustomEvent<{ gesture?: boolean } | null>).detail?.gesture === true);
}

function onOwnerReenters(event: Event): void {
  if (request === null || request.held === null) return;
  if (event.type === 'keydown') {
    if ((event as KeyboardEvent).key === 'Tab') request.tabbed = true;
    return;
  }
  const target = event.target;
  const into = event.type === 'pointerdown' ? target instanceof Node && request.held.contains(target) : request.tabbed && target === request.held;
  if (into) request.held = null;
}

if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  window.addEventListener(NAVIGATION_BEGIN_EVENT, onNavigationBegin);
  document.addEventListener('pointerdown', onOwnerReenters, true);
  document.addEventListener('keydown', onOwnerReenters, true);
  document.addEventListener('focusin', onOwnerReenters, true);
}

const LAYER = '[role="menu"], [role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"], [role="dialog"], [role="alertdialog"], [role="combobox"], [aria-modal="true"], dialog, .modal-overlay';

const WINDOW_LAYER = '[role="dialog"], [role="alertdialog"], [aria-modal="true"], dialog, .modal-overlay';

function inLayer(here: Element): boolean {
  return here.closest(SIDEBAR_ROW) === null && here.closest(LAYER) !== null;
}

function isOwnerMove(here: Element | null, face: Element, held: Element | null): boolean {
  if (!here || here === document.body || here === document.documentElement || face.contains(here)) return false;
  if (here === held && here.closest(WINDOW_LAYER) === null) return false;
  if (here.matches(TERMINAL_INPUT)) return !terminalIsFree(here, face);
  if (isEditable(here)) return true;
  return inLayer(here);
}

export function keyboardMayLand(face: Element = document.createElement('div')): boolean {
  const here = document.activeElement;
  if (request === null) return focusIsFree(here, face);
  return !isOwnerMove(here, face, Date.now() - request.at > REQUEST_FRESH_MS ? null : request.held);
}

function focusCancels(target: Element, face: Element): boolean {
  if (request === null) return !focusIsFree(target, face);
  return isOwnerMove(target, face, Date.now() - request.at > REQUEST_FRESH_MS ? null : request.held);
}

export function focusIsFree(here: Element | null, face: Element): boolean {
  if (!here || here === document.body || here === document.documentElement) return true;
  if (here.matches(TERMINAL_INPUT)) return terminalIsFree(here, face);
  if (isEditable(here)) return false;
  return here.closest(FREE_SPOTS) !== null;
}

/* input, textarea, select */
function isEditable(here: Element): boolean {
  return here.matches('input, textarea, select') || (here as HTMLElement).isContentEditable === true || here.closest('[contenteditable]:not([contenteditable="false"])') !== null;
}

const MODIFIER_KEYS = new Set(['Meta', 'Control', 'Shift', 'Alt', 'AltGraph', 'CapsLock']);

export function watchOwnerElsewhere(face: Element, cancel: () => void, withKeys = true): () => void {
  const outside = (target: EventTarget | null): target is Element => target instanceof Element && !face.contains(target);
  const onPress = (event: Event): void => {
    if (outside(event.target)) cancel();
  };
  const onKey = (event: KeyboardEvent): void => {
    if (!withKeys || event.repeat || MODIFIER_KEYS.has(event.key) || !outside(event.target)) return;
    if (!isEditable(event.target) && event.target.closest(SIDEBAR_ROW) !== null) return;
    cancel();
  };
  const onFocus = (event: Event): void => {
    if (outside(event.target) && focusCancels(event.target, face)) cancel();
  };
  document.addEventListener('pointerdown', onPress, true);
  document.addEventListener('keydown', onKey, true);
  document.addEventListener('focusin', onFocus, true);
  return () => {
    document.removeEventListener('pointerdown', onPress, true);
    document.removeEventListener('keydown', onKey, true);
    document.removeEventListener('focusin', onFocus, true);
  };
}
