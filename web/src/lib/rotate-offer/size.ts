
const BYTES_PER_MB = 1000 * 1000;
const BYTES_PER_GB = 1000 * BYTES_PER_MB;

export function conversationSizeLabel(bytes: number): string {
    if (bytes >= BYTES_PER_GB) return `${(bytes / BYTES_PER_GB).toFixed(1)} gb`;
    return `${Math.round(bytes / BYTES_PER_MB)} mb`;
}

export function rotateOfferBytes(r: Record<string, unknown>): number {
    const bytes = r.conversation_bytes;
    return r.rotate_offer === true && typeof bytes === 'number' && Number.isFinite(bytes) && bytes > 0 ? bytes : 0;
}
