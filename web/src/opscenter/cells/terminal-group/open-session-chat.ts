import { sessions } from '../../api';
import { openSession } from '../../api/host';
import { terminalLayout } from '../../engine/layout.svelte';
import { takenSlots } from '../../engine/components-actions';
import { PRIMARY_SLOT } from '../../engine/model';
import { PRIMARY_BIND_EVENT } from '../../engine/primary-bind';
import { slotForSession } from '../../engine/slot-identity';
import { placeTab, selectTab, tabsFor } from '../../engine/tab-groups.svelte';
import { viewport } from '../../engine/viewport.svelte';
import { setPhoneFace } from '../../phone/session-face.svelte';
import { chatReadable, type ChatOfferFacts } from './chat-facts';
import { landChatBoxKeyboard } from './chat-box-focus';
import { announceKeyboardRequest } from '../../../lib/session-faces/pane-face.svelte';
import { widgetTabId } from '../../engine/widget-tabs';
import { terminalScreenShowing } from '../../../lib/sidebar-shell/screen-showing';
import { isWidgetOffered } from '../../lib/widget-offer';
import type { LayoutStore } from '../../engine/layout.svelte';

export const CHAT_WIDGET = 'core.sessionchat';

export type { ChatOfferFacts };

export function chatOfferable(facts: ChatOfferFacts): boolean {
  return isWidgetOffered(CHAT_WIDGET) && chatReadable(facts);
}

export function slotShowing(store: LayoutStore, sessionTab: string): string {
  return takenSlots(store).find((slot) => tabsFor(store, slot).includes(sessionTab)) ?? PRIMARY_SLOT;
}

export interface OpenChatDeps {
  navigate(sessionId: string, tmuxName: string): unknown;
  rows(): Parameters<typeof slotForSession>[1];
  store: LayoutStore;
  navigationToken(): unknown;
  isCurrent(token: unknown): boolean;
  screenShowing(): boolean;
  target: EventTarget;
  landKeyboard(chatTab: string): () => void;
}

type NavigationApi = { current(): unknown; isCurrent(token: unknown): boolean };
const navigationApi = (): NavigationApi | undefined => (globalThis as { NavigationGeneration?: NavigationApi }).NavigationGeneration;

const APP_DEPS: OpenChatDeps = {
  navigate: (sessionId, tmuxName) => openSession(sessionId, tmuxName, { gesture: true }),
  rows: () => sessions.data,
  store: terminalLayout,
  navigationToken: () => navigationApi()?.current(),
  isCurrent: (token) => navigationApi()?.isCurrent(token) ?? true,
  screenShowing: terminalScreenShowing,
  target: globalThis,
  landKeyboard: landChatBoxKeyboard,
};

function bound(store: LayoutStore, tmuxName: string): boolean {
  return tmuxName !== '' && (store.session === tmuxName || store.session.startsWith(`${tmuxName}:`));
}

function placeChat(sessionId: string, deps: OpenChatDeps): string {
  const sessionTab = slotForSession(sessionId, deps.rows());
  const slot = slotShowing(deps.store, sessionTab);
  selectTab(deps.store, slot, tabsFor(deps.store, slot).includes(sessionTab) ? sessionTab : PRIMARY_SLOT);
  const chat = widgetTabId(CHAT_WIDGET);
  if (!tabsFor(deps.store, slot).includes(chat)) placeTab(deps.store, slot, chat, tabsFor(deps.store, slot).length);
  else selectTab(deps.store, slot, chat);
  cancelLand = deps.landKeyboard(chat);
  return slot;
}

let cancelWait: (() => void) | null = null;

let cancelLand: (() => void) | null = null;

export function openSessionChat(sessionId: string, tmuxName: string, deps: OpenChatDeps = APP_DEPS): string | null {
  cancelWait?.();
  cancelLand?.();
  announceKeyboardRequest();
  if (!viewport.wide) return openPhoneChat(sessionId, tmuxName, deps);
  const covered = !deps.screenShowing();
  const shown = !covered && (bound(deps.store, tmuxName) || takenSlots(deps.store).some((slot) => tabsFor(deps.store, slot).includes(slotForSession(sessionId, deps.rows()))));
  if (shown) return placeChat(sessionId, deps);
  if (deps.navigate(sessionId, tmuxName) === false) return null;
  const token = deps.navigationToken();
  const stop = (): void => { deps.target.removeEventListener(PRIMARY_BIND_EVENT, onBind); if (cancelWait === stop) cancelWait = null; };
  const onBind = (): void => {
    queueMicrotask(() => {
      if (cancelWait !== stop) return;
      if (!deps.isCurrent(token)) { stop(); return; }
      if (!bound(deps.store, tmuxName)) return;
      stop();
      placeChat(sessionId, deps);
    });
  };
  cancelWait = stop;
  deps.target.addEventListener(PRIMARY_BIND_EVENT, onBind);
  return null;
}

function openPhoneChat(sessionId: string, tmuxName: string, deps: OpenChatDeps): string | null {
  setPhoneFace('chat');
  const sessionTab = slotForSession(sessionId, deps.rows());
  const onScreen = deps.screenShowing();
  if (onScreen && tabsFor(deps.store, PRIMARY_SLOT).includes(sessionTab)) {
    selectTab(deps.store, PRIMARY_SLOT, sessionTab);
    return PRIMARY_SLOT;
  }
  if (onScreen && bound(deps.store, tmuxName)) {
    selectTab(deps.store, PRIMARY_SLOT, PRIMARY_SLOT);
    return PRIMARY_SLOT;
  }
  deps.navigate(sessionId, tmuxName);
  return null;
}
