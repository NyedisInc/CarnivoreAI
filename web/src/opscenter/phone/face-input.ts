
const TERMINAL_HOST_ID = 'terminal';

export function inertTerminal(): () => void {
  const host = globalThis.document?.getElementById(TERMINAL_HOST_ID) ?? null;
  if (!host || host.hasAttribute('inert')) return () => {};
  const active = globalThis.document.activeElement;
  if (active instanceof HTMLElement && host.contains(active)) active.blur();
  host.setAttribute('inert', '');
  return () => host.removeAttribute('inert');
}
