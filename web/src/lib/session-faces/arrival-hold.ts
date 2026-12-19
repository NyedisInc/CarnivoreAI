
export const HOLD_MS = 2500;

const ROW_SELECTOR = '.session-sidebar-row';

export const SETTLE_MS = 1500;

export const PENDING_CAP_MS = 20_000;

let holdUntil = 0;
let pendingUntil = 0;
let holdSerial = 0;
let pendingCount = 0;
let holdRowKey = '';
let installed = false;

const SEARCH_KEY = '/';

function isPlainPrintable(event: KeyboardEvent): boolean {
  return event.key.length === 1 && event.key !== ' ' && event.key !== SEARCH_KEY && !event.metaKey && !event.ctrlKey && !event.altKey;
}

function isRowTarget(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  if (target.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"]')) return false;
  return target.closest(ROW_SELECTOR) !== null;
}

export function arrivalHoldActive(): boolean {
  if (holdUntil === 0) return false;
  const now = Date.now();
  if (now < holdUntil || now < pendingUntil) return true;
  holdUntil = 0;
  pendingUntil = 0;
  return false;
}

function rowKey(row: Element | null): string {
  return row?.getAttribute?.('data-session-id') || row?.getAttribute?.('data-name') || '';
}

function onFocusIn(event: FocusEvent): void {
  if (holdUntil === 0 || !(event.target instanceof Element)) return;
  const row = event.target.closest(ROW_SELECTOR);
  if (row !== null && holdRowKey !== '' && rowKey(row) === holdRowKey) return;
  endArrivalHold();
}

function onKeydown(event: KeyboardEvent): void {
  if (!arrivalHoldActive() || !isPlainPrintable(event) || !isRowTarget(event.target)) return;
  event.preventDefault();
  event.stopImmediatePropagation();
}

export function beginArrivalHold(row?: Element): void {
  if (typeof window === 'undefined') return;
  if (!installed) {
    window.addEventListener('keydown', onKeydown, true);
    window.addEventListener('focusin', onFocusIn, true);
    installed = true;
  }
  const now = Date.now();
  const joins = pendingCount > 0 && now < pendingUntil;
  holdUntil = Math.max(holdUntil, now + HOLD_MS);
  if (!joins) {
    pendingUntil = 0;
    pendingCount = 0;
    holdSerial += 1;
  }
  holdRowKey = rowKey(row ?? null);
}

export function endArrivalHold(): void {
  holdUntil = 0;
  pendingUntil = 0;
  pendingCount = 0;
  holdSerial += 1;
}

const NOT_OPENING = '[data-asleep="1"], [data-closed="1"], [data-archived="1"], [data-kind="layout"], [data-kind="browser"]';

export function beginHoldForOpeningClick(row: Element): boolean {
  if (typeof row.matches === 'function' && row.matches(NOT_OPENING)) return false;
  beginArrivalHold(row);
  return true;
}

export function holdThroughOpeningClick(row: Element, activate: () => Promise<void>): Promise<void> {
  const began = beginHoldForOpeningClick(row);
  const serial = holdSerial;
  const work = activate();
  if (!began || serial !== holdSerial) return work;
  pendingCount += 1;
  pendingUntil = Math.max(pendingUntil, Date.now() + PENDING_CAP_MS);
  const answered = (ok: boolean): void => {
    if (serial !== holdSerial) return;
    pendingCount = Math.max(0, pendingCount - 1);
    if (pendingCount > 0) return;
    pendingUntil = 0;
    if (ok) holdUntil = Math.max(holdUntil, Date.now() + SETTLE_MS);
  };
  work.then(() => answered(true), () => answered(false));
  return work;
}
