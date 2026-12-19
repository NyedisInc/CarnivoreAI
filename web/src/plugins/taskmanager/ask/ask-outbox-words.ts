import { EXTRA_KEY, type AskOption, type AskQuestion } from './ask-model';
import type { Translate } from './ask-model';

function labelOf(question: AskQuestion, id: string): string {
  const option: AskOption | undefined = question.options?.find((o) => o.id === id);
  return option?.label ?? id;
}

function answerLine(question: AskQuestion | undefined, id: string, answer: Record<string, unknown>, t: Translate): string {
  const prompt = question?.prompt ?? id;
  const parts: string[] = [];
  if (answer['skipped'] === true) parts.push(answer['dismissed'] === true ? t('cplug.taskmanager.ask.dismissed') : t('cplug.taskmanager.ask.skipped'));
  else if (typeof answer['value'] === 'boolean') parts.push(t(answer['value'] ? 'cplug.taskmanager.ask.yes' : 'cplug.taskmanager.ask.no'));
  else if (Array.isArray(answer['order'])) parts.push((answer['order'] as string[]).map((o) => (question ? labelOf(question, o) : o)).join(' > '));
  else if (Array.isArray(answer['choices'])) parts.push(...(answer['choices'] as string[]).map((c) => (question ? labelOf(question, c) : c)));
  else if (typeof answer['choice'] === 'string') parts.push(question ? labelOf(question, answer['choice']) : answer['choice']);
  else if (typeof answer['text'] === 'string') parts.push(answer['text']);
  if (typeof answer['other'] === 'string') parts.push(`${t('cplug.taskmanager.ask.other')}: ${answer['other']}`);
  const words = parts.join(', ');
  const note = typeof answer['note'] === 'string' ? `; ${t('cplug.taskmanager.ask.note_line', { note: answer['note'] })}` : '';
  return `${prompt} ${words}${note}`.trim();
}

export function answerLines(questions: readonly AskQuestion[], answers: Record<string, Record<string, unknown>>, t: Translate): string {
  const known = new Set(questions.map((q) => q.id));
  const ordered = [...questions.filter((q) => answers[q.id]).map((q) => q.id), ...Object.keys(answers).filter((id) => id !== EXTRA_KEY && !known.has(id))];
  const lines = ordered.map((id, at) => `${at + 1}. ${answerLine(questions.find((q) => q.id === id), id, answers[id] ?? {}, t)}`);
  const extra = answers[EXTRA_KEY];
  if (extra && typeof extra['text'] === 'string' && extra['text']) lines.push(`${t('cplug.taskmanager.ask.extra_label')}: ${extra['text']}`);
  return lines.join('\n');
}
