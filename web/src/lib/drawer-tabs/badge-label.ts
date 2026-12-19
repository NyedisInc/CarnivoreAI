
export const MENU_BADGE_CAP = 99;

export function badgeLabel(count: number): string {
    return count > MENU_BADGE_CAP ? `${MENU_BADGE_CAP}+` : String(count);
}
