import type { Component } from 'svelte';

export interface SessionFaceProps {
  sessionId: string;
  /* claude is waiting */
  keys: 'on' | 'question' | 'unknown' | 'elsewhere';
  onTerminal: () => void;
}

export interface PaneFaceProps {
  sessionId: string;
  shown: boolean;
  focusRequest: number;
  onTerminal: () => void;
}

export interface SessionFace {
  id: string;
  widgetId: string;
  labelKey: string;
  component: Component<SessionFaceProps>;
  paneComponent?: Component<PaneFaceProps>;
  pressKey?: (sessionId: string, name: string, signal?: AbortSignal) => Promise<void>;
  insertText?: (sessionId: string, text: string) => void;
  controls?: Component;
}

export const TERMINAL_FACE = 'terminal';

let faces = $state.raw<readonly SessionFace[]>([]);

export function registerSessionFace(face: SessionFace): void {
  if (face.id === TERMINAL_FACE) throw new Error(`session face id "${TERMINAL_FACE}" is the terminal's`);
  faces = [...faces.filter((f) => f.id !== face.id), face];
}

export function sessionFaces(): readonly SessionFace[] {
  return faces;
}

export function resetSessionFaces(): void {
  faces = [];
}
