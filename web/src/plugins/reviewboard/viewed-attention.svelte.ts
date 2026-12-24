/* the Task Manager */

export const DRAFT_REVISION = 'draft';

export function pageIsAttentive(): boolean {
  return typeof document !== 'undefined' && document.visibilityState === 'visible' && document.hasFocus();
}

export const attentive = $state({ on: pageIsAttentive() });

function refresh(): void {
  attentive.on = pageIsAttentive();
}

export function followAttention(): () => void {
  refresh();
  document.addEventListener('visibilitychange', refresh);
  window.addEventListener('focus', refresh);
  window.addEventListener('blur', refresh);
  return () => {
    document.removeEventListener('visibilitychange', refresh);
    window.removeEventListener('focus', refresh);
    window.removeEventListener('blur', refresh);
  };
}

export function shouldMarkViewed(id: string): boolean {
  return id !== DRAFT_REVISION && attentive.on;
}
