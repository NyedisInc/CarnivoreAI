
let openBands = $state<Record<string, boolean>>({});

export function isGhostFoldOpen(bandKey: string): boolean {
    return !!openBands[bandKey];
}

export function toggleGhostFoldBand(bandKey: string): boolean {
    const next = !openBands[bandKey];
    openBands = { ...openBands, [bandKey]: next };
    return next;
}

export function resetGhostFoldBands(): void {
    openBands = {};
}
