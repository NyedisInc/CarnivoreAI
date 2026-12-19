import { openStuckPopup } from '../../stuck/stuck-popup';
import type { RowMenuCtx } from '../row-context';
import { rowElementFor } from './run-env';

export function runStuck(ctx: RowMenuCtx): void {
    if (!ctx.sessionId) return;
    openStuckPopup({ sessionId: ctx.sessionId, from: ctx.anchor ?? rowElementFor(ctx) });
}
