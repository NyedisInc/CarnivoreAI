
export type ToastCard = Record<string, unknown>;

export interface ToastManagerLike {
  add(card: ToastCard): void;
  dismiss?(id: string, options?: { syncToServer?: boolean }): unknown;
  pruneHidden?(shows: (card: { notify_type?: unknown }) => boolean): void;
  dismissLocalWhere?(done: (card: ToastCard) => boolean): number;
}

export function toastSurface(host: object = globalThis): ToastManagerLike | null {
  const found = (host as { ToastManager?: ToastManagerLike }).ToastManager;
  return found && (typeof found.add === 'function' || typeof found.pruneHidden === 'function') ? found : null;
}

export function addLocalToast(card: ToastCard): boolean {
  const surface = toastSurface();
  if (!surface || typeof surface.add !== 'function') return false;
  surface.add(card);
  return true;
}

export function dismissLocalToasts(done: (card: ToastCard) => boolean): number {
  const surface = toastSurface();
  return surface && typeof surface.dismissLocalWhere === 'function' ? surface.dismissLocalWhere(done) : 0;
}
