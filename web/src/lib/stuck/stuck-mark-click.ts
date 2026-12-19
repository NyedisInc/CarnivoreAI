import { STUCK_SESSION_ATTR } from './stuck-label';
import { openStuckPopup } from './stuck-popup';

const MARK = '.stuck-mark';

let announcing = false;

function announceOutsidePress(mark: Element, original: PointerEvent): void {
    const Ctor = typeof PointerEvent === 'function' ? PointerEvent : MouseEvent;
    const copy = new Ctor('pointerdown', { bubbles: true, cancelable: true, clientX: original.clientX, clientY: original.clientY });
    Object.defineProperty(copy, 'target', { value: mark, configurable: true });
    announcing = true;
    try {
        document.dispatchEvent(copy);
    } finally {
        announcing = false;
    }
}

export function onStuckMarkPointerDown(event: PointerEvent): void {
    if (announcing) return;
    const mark = event.target instanceof Element ? event.target.closest<HTMLElement>(MARK) : null;
    if (!mark?.getAttribute(STUCK_SESSION_ATTR)) return;
    event.stopPropagation();
    announceOutsidePress(mark, event);
}

export function onStuckMarkClick(event: MouseEvent): void {
    const mark = event.target instanceof Element ? event.target.closest<HTMLElement>(MARK) : null;
    const sessionId = mark?.getAttribute(STUCK_SESSION_ATTR);
    if (!mark || !sessionId) return;
    event.preventDefault();
    event.stopPropagation();
    openStuckPopup({ sessionId, from: mark });
}

export function installStuckMarkClicks(): () => void {
    document.addEventListener('pointerdown', onStuckMarkPointerDown, true);
    document.addEventListener('click', onStuckMarkClick, true);
    return () => {
        document.removeEventListener('pointerdown', onStuckMarkPointerDown, true);
        document.removeEventListener('click', onStuckMarkClick, true);
    };
}
