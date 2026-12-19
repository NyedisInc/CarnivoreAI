
const GUARDED = new Set(['Enter', ' ']);

const STALE_MS = 3000;

const down = new Map<string, number>();
const muted = new Set<string>();
let installed = false;

function swallow(event: Event): void {
  event.preventDefault();
  event.stopImmediatePropagation();
}

function release(): void {
  down.clear();
  muted.clear();
}

function isMutedInsertion(event: InputEvent): boolean {
  if (muted.has('Enter') && (event.inputType === 'insertLineBreak' || event.inputType === 'insertParagraph')) return true;
  return muted.has(' ') && event.inputType === 'insertText' && event.data === ' ';
}

function onKey(event: Event): void {
  if (event.type === 'beforeinput') {
    if (isMutedInsertion(event as InputEvent)) swallow(event);
    return;
  }
  const { key, metaKey } = event as KeyboardEvent;
  if (key === 'Meta') {
    if (event.type === 'keyup') down.clear();
    return;
  }
  if (!GUARDED.has(key)) return;
  if (metaKey) {
    down.delete(key);
    muted.delete(key);
    return;
  }
  if (event.type === 'keyup') {
    down.delete(key);
    if (muted.delete(key)) swallow(event);
    return;
  }
  if (event.type === 'keydown') {
    if (!(event as KeyboardEvent).repeat) muted.delete(key);
    down.set(key, performance.now());
  }
  if (muted.has(key)) swallow(event);
}

function install(): void {
  if (installed || typeof window === 'undefined') return;
  installed = true;
  for (const type of ['keydown', 'keypress', 'keyup', 'beforeinput']) window.addEventListener(type, onKey, true);
  window.addEventListener('blur', release);
}

export function muteHeldKeys(): void {
  install();
  const now = performance.now();
  for (const [key, since] of down) if (now - since <= STALE_MS) muted.add(key);
}

export function resetHeldKeys(): void {
  release();
}

install();
