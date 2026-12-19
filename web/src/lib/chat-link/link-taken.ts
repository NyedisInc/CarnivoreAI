
let taken = false;

export function takeChatLink(): void {
  taken = true;
}

export function chatLinkTaken(): boolean {
  return taken;
}

export function resetChatLinkTaken(): void {
  taken = false;
}
