
<script lang="ts">
    import SwarmPage from './SwarmPage.svelte';
    import SwarmBoardPage from '../swarm-board/SwarmBoardPage.svelte';

    let open = $state(false);
    let boardOnly = $state(false);
    let opener: HTMLElement | null = null;

    export function show(options?: { boardOnly?: boolean }): void {
        const nextBoardOnly = options?.boardOnly === true;
        if (open) {
            boardOnly = nextBoardOnly;
            return;
        }
        const focused = typeof document !== 'undefined' ? document.activeElement : null;
        opener = focused instanceof HTMLElement ? focused : null;
        boardOnly = nextBoardOnly;
        open = true;
    }

    export function close(): void {
        if (!open) return;
        open = false;
        boardOnly = false;
        if (opener && typeof document !== 'undefined' && document.contains(opener)) opener.focus();
        opener = null;
    }

    export function isOpen(): boolean {
        return open;
    }

    export function isBoardOnly(): boolean {
        return open && boardOnly;
    }
</script>

{#if open}
    {#if boardOnly}
        <SwarmBoardPage {close} />
    {:else}
        <SwarmPage {close} />
    {/if}
{/if}
