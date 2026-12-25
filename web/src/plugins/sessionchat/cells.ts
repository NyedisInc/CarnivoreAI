import { lazyComponent, type CplugCell } from '../sdk';
import './stored-drafts';

const Cell = lazyComponent(() => import('./cell/Cell.svelte'), 'sessionchat');

export const sessionChatCells: CplugCell[] = [{ id: 'sessionchat', component: Cell }];
