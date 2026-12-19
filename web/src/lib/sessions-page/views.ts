import { readChoice, writeChoice } from '../../opscenter/ui/stored-choice';

export const VIEWS = ['list', 'pivot', 'timeline', 'data'] as const;
export type SessionsView = (typeof VIEWS)[number];

const KEY = 'carnivore.sessions-page.view';

export function readView(): SessionsView {
    return readChoice(KEY, VIEWS, 'list');
}

export function writeView(view: SessionsView): void {
    writeChoice(KEY, view);
}
