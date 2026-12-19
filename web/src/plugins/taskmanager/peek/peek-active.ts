
let closeActive: (() => void) | null = null;
let opening = false;

export function holdPeek(closer: () => void): () => void {
  closeActive = closer;
  opening = false;
  return () => { if (closeActive === closer) closeActive = null; };
}

export function closeActivePeek(): boolean {
  const closer = closeActive;
  opening = false;
  if (!closer) return false;
  closeActive = null;
  closer();
  return true;
}

export function peekOpening(): void {
  opening = true;
}

export function peekOpen(): boolean {
  return closeActive !== null || opening;
}
