import type { Attachment } from 'svelte/attachments';
import { settingsDoc } from '../settings-doc.svelte';

export function commitOnFinish(id: string): Attachment<HTMLElement> {
    return (node) => {
        const onKeydown = (event: KeyboardEvent): void => {
            if (!(event.target instanceof HTMLInputElement) || event.isComposing) return;
            if (event.key === 'Enter') {
                void settingsDoc.commit(id);
            } else if (event.key === 'Escape' && settingsDoc.isEdited(id)) {
                event.preventDefault();
                event.stopPropagation();
                settingsDoc.revert(id);
            }
        };
        const onFocusout = (event: FocusEvent): void => {
            if (event.relatedTarget instanceof Node && node.contains(event.relatedTarget)) return;
            void settingsDoc.commit(id);
        };
        node.addEventListener('keydown', onKeydown);
        node.addEventListener('focusout', onFocusout);
        return () => {
            node.removeEventListener('keydown', onKeydown);
            node.removeEventListener('focusout', onFocusout);
            settingsDoc.flush(id);
        };
    };
}
