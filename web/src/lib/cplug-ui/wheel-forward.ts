
export const MAX_WHEEL_PX = 2000;
const LINE_PX = 16;

export interface WheelLike {
    readonly deltaX: number;
    readonly deltaY: number;
    readonly deltaMode: number;
    readonly clientX: number;
    readonly clientY: number;
}

export interface ScrollBody extends Record<string, number> {
    x: number;
    y: number;
    dx: number;
    dy: number;
}

function bounded(v: number, unit: number): number {
    const px = Number.isFinite(v) ? v * unit : 0;
    return Math.max(-MAX_WHEEL_PX, Math.min(MAX_WHEEL_PX, Math.round(px)));
}

export function scrollBody(event: WheelLike, box: Pick<DOMRect, 'left' | 'top' | 'width' | 'height'>): ScrollBody {
    const unitY = event.deltaMode === 2 ? box.height : event.deltaMode === 1 ? LINE_PX : 1;
    const unitX = event.deltaMode === 2 ? box.width : event.deltaMode === 1 ? LINE_PX : 1;
    const clamp = (v: number, max: number): number => Math.max(0, Math.min(max, Number.isFinite(v) ? v : 0));
    return {
        x: Math.round(clamp(event.clientX - box.left, box.width)),
        y: Math.round(clamp(event.clientY - box.top, box.height)),
        dx: bounded(event.deltaX, unitX),
        dy: bounded(event.deltaY, unitY),
    };
}
