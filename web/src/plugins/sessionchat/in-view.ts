import { visibilityObserver } from '../sdk';

export const NEAR_PX = 300;

export function inView(node: Element, onSeen: () => void): { destroy(): void } {
  const Observer = visibilityObserver();
  if (Observer === undefined) {
    onSeen();
    return { destroy() {} };
  }
  const watch = new Observer((entries) => {
    if (!entries.some((entry) => entry.isIntersecting)) return;
    watch.disconnect();
    onSeen();
  }, { root: node.closest('[data-sc-log]'), rootMargin: `${NEAR_PX}px 0px` });
  watch.observe(node);
  return { destroy: () => watch.disconnect() };
}
