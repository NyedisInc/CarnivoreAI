
export function focusStillHere(active: Element | null, ...scopes: ReadonlyArray<Element | null | undefined>): boolean {
  if (!active || active === document.body || active === document.documentElement) return true;
  return scopes.some((scope) => !!scope && scope.contains(active));
}
