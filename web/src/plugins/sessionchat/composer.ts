
const COMMAND_LEAD = /^\s*[/!#]/;

export type DraftRefusal = 'empty' | 'command';

export function draftRefusal(text: string): DraftRefusal | null {
  if (text.trim() === '') return 'empty';
  return COMMAND_LEAD.test(text) ? 'command' : null;
}
