
const state = $state<{ current: { text: string; item: number } | null }>({ current: null });

export function ownNotice(text: string, item?: number): void {
  state.current = item === undefined || text === '' ? null : { text, item };
}

export function noticeIsOf(text: string, item: number): boolean {
  return state.current?.text === text && state.current.item === item;
}
