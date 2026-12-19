import type { CplugCell } from '../sdk';
import Cell from './cell/Cell.svelte';

export const sessionChatCells: CplugCell[] = [{ id: 'sessionchat', component: Cell }];
