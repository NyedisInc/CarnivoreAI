import { auth as authState } from '../../opscenter/api/auth.svelte';
import { sessions } from '../../opscenter/api/sessions.svelte';
import { openSessionChat } from '../../opscenter/cells/terminal-group/open-session-chat';
import { actionFor, chatLinkUuid, type LinkRow } from './chat-link';
import { takeChatLink } from './link-taken';
import { legacyBootComplete, whenLegacyBootComplete } from '../legacy-boot';

let started = false;

function clearHash(): void {
  const { pathname, search } = window.location;
  window.history.replaceState(window.history.state, '', `${pathname}${search}`);
}

export function openChatFromHash(): void {
  const uuid = chatLinkUuid(window.location.hash);
  if (uuid === null || authState.state !== 'signed-in' || sessions.data === null) return;
  const action = actionFor(uuid, sessions.data as unknown as LinkRow[]);
  if (action.kind === 'sessions-page' && !legacyBootComplete(window)) return;
  clearHash();
  if (action.kind === 'open-chat') {
    takeChatLink();
    openSessionChat(action.sessionId, action.tmuxName);
  } else window.location.hash = action.hash;
}

export function startChatLinks(): void {
  if (started || typeof window === 'undefined') return;
  started = true;
  window.addEventListener('hashchange', openChatFromHash);
  whenLegacyBootComplete(window, () => queueMicrotask(openChatFromHash));
  $effect.root(() => {
    $effect(() => {
      void authState.state;
      void sessions.data;
      openChatFromHash();
    });
  });
}
