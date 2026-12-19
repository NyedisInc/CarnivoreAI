import { confirmOk } from '../../confirm-ok/confirm-ok';
import { messageOf } from '../../drawer/click-env';
import type { RowMenuCtx } from '../row-context';
import { runEnv, say, tr } from './run-env';

export const ROTATE_POLL_MS = 3000;
export const ROTATE_FOLLOW_MS = 25 * 60 * 1000;

interface RotateJob {
    job_id: string;
    status: string;
    failed_step?: string | null;
    message?: string | null;
}

export async function followJob(
    sessionId: string,
    job: RotateJob,
    sleep: (ms: number) => Promise<void> = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
): Promise<RotateJob | null> {
    const path = `/sessions/${encodeURIComponent(sessionId)}/rotate/${encodeURIComponent(job.job_id)}`;
    let last: RotateJob | null = job;
    for (let waited = 0; last && last.status === 'running' && waited < ROTATE_FOLLOW_MS; waited += ROTATE_POLL_MS) {
        await sleep(ROTATE_POLL_MS);
        try {
            last = (await runEnv().API!.call(path, { method: 'GET', body: undefined })) as RotateJob;
        } catch (error) {
            console.error('[SessionRowMenuActions] rotate status read failed:', error);
            return null;
        }
    }
    return last;
}

export async function runRotate(ctx: RowMenuCtx): Promise<void> {
    if (!ctx.sessionId) {
        say(ctx, tr('session.menu.rotate.failed', { message: tr('session.menu.rotate.no_id') }));
        return;
    }
    const label = ctx.label || ctx.name;
    const confirmed = await confirmOk({
        title: tr('session.menu.rotate.confirm_title'),
        message: tr('session.menu.rotate.confirm_message', { label }),
        details: tr('session.menu.rotate.confirm_detail'),
        okLabel: tr('session.menu.rotate.confirm_ok'),
        cancelLabel: tr('session.menu.rotate.confirm_cancel'),
    });
    if (!confirmed) return;
    try {
        const started = (await runEnv().API!.call(`/sessions/${encodeURIComponent(ctx.sessionId)}/rotate`, { method: 'POST', body: {} })) as RotateJob;
        say(ctx, tr('session.menu.rotate.started', { label: ctx.label || ctx.name }));
        const done = await followJob(ctx.sessionId, started);
        if (done && done.status === 'succeeded') say(ctx, tr('session.menu.rotate.done', { label: ctx.label || ctx.name }));
        else if (done && done.status === 'failed') {
            say(ctx, tr('session.menu.rotate.failed_at', { step: done.failed_step || '', message: done.message || '' }));
        }
    } catch (error) {
        console.error('[SessionRowMenuActions] rotate failed:', error);
        say(ctx, tr('session.menu.rotate.failed', { message: messageOf(error) }));
    }
}
