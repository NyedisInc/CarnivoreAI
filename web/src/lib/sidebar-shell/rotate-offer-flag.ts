import { t } from '../i18n/index.svelte';
import { conversationSizeLabel, rotateOfferBytes } from '../rotate-offer/size';
import type { BodyFlag } from './row-body';

export function rotateOfferFlag(r: Record<string, unknown>): BodyFlag | null {
    const bytes = rotateOfferBytes(r);
    if (bytes === 0) return null;
    return { kind: 'rotate', tone: 'muted', text: t('sidebar.row.flag.rotate_offer', { size: conversationSizeLabel(bytes) }) };
}
