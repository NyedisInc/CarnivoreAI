import { authFetch, mountedWidget, registerToastOpener, revealInTaskManager, t, waitUntilDrawn, type PluginToast } from '../../sdk';
import { taskManagerViewFilterOn } from '../../sdk/task-manager-peek';
import { isTaskLargeViewOpen, openTaskLargeView } from '../../sdk/task-manager-large';
import { setNotice } from '../ask/ask-notice.svelte';

const PLUGIN_NOTICE = 'plugin.notice';
const POST_WAIT_MS = 1500;
const PULSE_MS = 2500;
const POST_ATTR = 'data-task-manager-post';
const POST_SELECTOR = `[${POST_ATTR}]`;

interface ToastTarget {
  list: string;
  item: number;
  message: number;
}

async function targetOf(toastId: string): Promise<ToastTarget | null> {
  try {
    return await authFetch<ToastTarget>(`/cplugs/huddle/question-toasts/${encodeURIComponent(toastId)}`);
  } catch {
    return null;
  }
}

function postElement(message: number): HTMLElement | null {
  return [...document.querySelectorAll<HTMLElement>(POST_SELECTOR)].find((el) => el.getAttribute(POST_ATTR) === String(message)) ?? null;
}

async function pulsePost(message: number): Promise<void> {
  await waitUntilDrawn(() => postElement(message) !== null, POST_WAIT_MS);
  const post = postElement(message);
  if (!post) return;
  post.scrollIntoView?.({ block: 'center' });
  post.setAttribute('data-task-manager-focused', 'on');
  setTimeout(() => post.removeAttribute('data-task-manager-focused'), PULSE_MS);
}

export async function openToastFocus(toast: PluginToast): Promise<boolean> {
  if (!toast.id || toast.notify_type !== PLUGIN_NOTICE) return false;
  const target = await targetOf(toast.id);
  if (!target) return false;
  if (isTaskLargeViewOpen()) {
    openTaskLargeView(target.list, target.item, { tab: 'discussion', message: target.message });
    return true;
  }
  if (!mountedWidget(target.list)) return false;
  const hadFilter = taskManagerViewFilterOn();
  const result = await revealInTaskManager(target.list, target.item, { clearFilter: true });
  if (result.outcome !== 'shown' && result.outcome !== 'raised') return false;
  if (hadFilter && !taskManagerViewFilterOn()) setNotice(t('cplug.taskmanager.toast.filter_cleared'), target.item);
  await pulsePost(target.message);
  return true;
}

let unregister: (() => void) | null = null;

export function registerToastFocus(): void {
  unregister ??= registerToastOpener(openToastFocus);
}

export function unregisterToastFocus(): void {
  unregister?.();
  unregister = null;
}
