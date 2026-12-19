import { auth as authState } from '../../opscenter/api/auth.svelte';
import { openModal } from '../modal';
import { parseToken } from './approval-link';

let started = false;

function clearHash(): void {
  const { pathname, search } = window.location;
  window.history.replaceState(window.history.state, '', `${pathname}${search}`);
}

export function openLinkFromHash(): void {
  const token = parseToken(window.location.hash);
  if (!token || authState.state !== 'signed-in') return;
  clearHash();
  void import('./ApprovalLinkModal.svelte').then(({ default: ApprovalLinkModal }) => {
    void openModal(ApprovalLinkModal as never, { token } as unknown as Record<string, unknown>);
  });
}

export function startApprovalLinks(): void {
  if (started || typeof window === 'undefined') return;
  started = true;
  window.addEventListener('hashchange', openLinkFromHash);
  $effect.root(() => {
    $effect(() => {
      void authState.state;
      openLinkFromHash();
    });
  });
}
