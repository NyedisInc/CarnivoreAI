import { findItem, huddle } from '../huddle.svelte';
import { ownNotice } from '../notice-owner.svelte';

const shown = $state<{ question: number | null; item: number | null; list: string; text: string }>({ question: null, item: null, list: '', text: '' });

export function noticeLine(): string {
  return huddle.notice;
}

export function setNotice(text: string, item?: number): void {
  huddle.notice = text;
  ownNotice(text, item);
}

export function showAnswerRefusal(question: number, item: number | null, text: string): void {
  setNotice(text, item ?? undefined);
  shown.question = question;
  shown.item = item;
  shown.list = huddle.selected;
  shown.text = text;
}

export function answerRefusalShown(): boolean {
  return shown.question !== null && noticeLine() === shown.text;
}

export function clearAnswerRefusal(): void {
  if (answerRefusalShown()) setNotice('');
  shown.question = null;
  shown.item = null;
  shown.list = '';
  shown.text = '';
}

export function clearAnswerRefusalFor(question: number): void {
  if (shown.question === question) clearAnswerRefusal();
}

export function answerRefusalSettled(): boolean {
  if (!answerRefusalShown() || shown.item === null) return false;
  const item = findItem(shown.item);
  if (!item) return huddle.selected === shown.list && (huddle.groups !== null || huddle.body !== null);
  return item.thread.some((m) => m.id === shown.question && m.answered);
}

export function settleAnswerRefusal(): void {
  if (answerRefusalSettled()) clearAnswerRefusal();
}
