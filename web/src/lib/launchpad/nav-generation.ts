import { hostWindow } from '../sessions/env';

export type NavToken = unknown;

export interface NavBeginOptions {
    gesture: boolean;
}

interface NavigationGenerationApi {
    begin(target: string, options: NavBeginOptions): NavToken;
    claim(): void;
    current(): NavToken;
    gestureSince(token: NavToken): boolean;
    keep(token: NavToken, what: string): boolean;
}

function navigationGeneration(): NavigationGenerationApi | null {
    const win = hostWindow() as unknown as
        | { NavigationGeneration?: NavigationGenerationApi }
        | undefined;
    const api = win?.NavigationGeneration;
    return api && typeof api.begin === 'function' ? api : null;
}

export function beginNav(target: string, options: NavBeginOptions): NavToken {
    return navigationGeneration()?.begin(target, options) ?? null;
}

export function claimNav(): void {
    navigationGeneration()?.claim();
}

export function chosenSince(token: NavToken): boolean {
    return navigationGeneration()?.gestureSince(token) ?? false;
}

export function currentNav(): NavToken {
    return navigationGeneration()?.current() ?? null;
}

export function keepNav(token: NavToken, what: string): boolean {
    const api = navigationGeneration();
    if (!api) return true;
    return api.keep(token, what);
}

export function withNav(
    detail: Record<string, unknown>,
    nav: NavToken,
): Record<string, unknown> {
    return nav == null ? detail : { ...detail, nav };
}
