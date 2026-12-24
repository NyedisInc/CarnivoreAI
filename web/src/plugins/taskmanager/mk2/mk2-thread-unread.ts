import type { Message } from '../task-manager-design/model';

export function unreadFrom(messages: readonly Pick<Message, 'system' | 'event'>[], boundary: number): number {
  if (boundary < 0) return 0;
  return messages.slice(boundary).filter((message) => !message.system && !message.event).length;
}

export function isReadLine(index: number, boundary: number): boolean {
  return boundary >= 0 && index < boundary;
}
