
export interface ClickBody extends Record<string, number> {
    x: number;
    y: number;
}

export function clickBody(event: { readonly clientX: number; readonly clientY: number }, box: Pick<DOMRect, 'left' | 'top' | 'width' | 'height'>): ClickBody {
    const clamp = (v: number, max: number): number => Math.max(0, Math.min(max, Number.isFinite(v) ? v : 0));
    return { x: Math.round(clamp(event.clientX - box.left, box.width)), y: Math.round(clamp(event.clientY - box.top, box.height)) };
}
