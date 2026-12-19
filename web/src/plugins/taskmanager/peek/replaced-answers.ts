import type { AskDraft } from '../ask/ask-drafts';
import type { AskQuestion, AskValue, Translate } from '../ask/ask-model';

function valueWords(question: AskQuestion, value: AskValue | undefined, tr: Translate): string {
  if (!value) return '';
  const label = (id: string): string => question.options?.find((o) => o.id === id)?.label ?? id;
  const parts: string[] = [];
  if (value.value !== undefined) parts.push(tr(value.value ? 'cplug.taskmanager.ask.yes' : 'cplug.taskmanager.ask.no'));
  if (value.choice) parts.push(label(value.choice));
  if (value.choices?.length) parts.push(value.choices.map(label).join(', '));
  if (value.order?.length && value.touched) parts.push(value.order.map(label).join(' > '));
  if (value.text?.trim()) parts.push(value.text.trim());
  if (value.other?.trim()) parts.push(`${tr('cplug.taskmanager.ask.other')}: ${value.other.trim()}`);
  if (value.note?.trim()) parts.push(value.note.trim());
  return parts.join(', ');
}

export function replacedWords(questions: readonly AskQuestion[], draft: AskDraft, tr: Translate): string {
  const lines = questions.flatMap((q) => {
    const words = valueWords(q, draft.values[q.id], tr);
    return words ? [`${q.prompt}: ${words}`] : [];
  });
  if (draft.extra.trim()) lines.push(`${tr('cplug.taskmanager.ask.extra_label')}: ${draft.extra.trim()}`);
  return lines.join('\n');
}
