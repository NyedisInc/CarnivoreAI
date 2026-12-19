import type { ChatLevel } from '../types';

export const LEVEL_KEY = 'carnivore.phone.chat_level';

function readLevel(): ChatLevel {
  try {
    const stored = globalThis.localStorage?.getItem(LEVEL_KEY);
    return stored === 'talk' ? 'talk' : 'work';
  } catch (err) {
    console.warn('[phone chat] storage refused, starting on work', err);
    return 'work';
  }
}

export const phoneChatLevel = $state<{ value: ChatLevel }>({ value: readLevel() });

export function setPhoneChatLevel(level: ChatLevel): void {
  phoneChatLevel.value = level;
  try {
    globalThis.localStorage?.setItem(LEVEL_KEY, level);
  } catch (err) {
    console.warn('[phone chat] storage refused, the level is not kept', err);
  }
}

export const phoneChatLatest = $state<ChatLatest>({ away: false, jump: 0, asking: false });

export interface ChatLatest {
  away: boolean;
  jump: number;
  asking: boolean;
}
