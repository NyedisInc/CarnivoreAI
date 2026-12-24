
<script lang="ts">
    import State from '../../base/State.svelte';
    import type { Translate } from '../../sessions/types';
    import { inputFocus } from '../../../opscenter/lib/input-focus.svelte';
    import { startLiveTerminal } from '../../../opscenter/cells/terminal-live/client';
    import { bindTerminalTheme } from '../../../opscenter/cells/terminal-live/theme';

    const { sessionId, label, t }: { sessionId: string; label: string; t: Translate } = $props();

    const id = $derived(sessionId);
    const slot = $derived(`guide:${id}`);
    let body = $state<HTMLDivElement | null>(null);
    let missing = $state(false);

    $effect(() => {
        const host = body;
        const owner = slot;
        const key = id;
        if (!host) return;
        const pane = document.createElement('div');
        pane.classList.add('guide-term__pane', 'xterm-host');
        host.appendChild(pane);
        const live = startLiveTerminal(pane, owner, { id: key, session: { id: key } });
        missing = !live;
        if (!live) {
            pane.remove();
            return;
        }
        const stopTheme = bindTerminalTheme(live.client, host, { pinnedTheme: null });
        return () => {
            stopTheme();
            inputFocus.forget(owner);
            live.dispose();
            pane.remove();
        };
    });

    function takeFocus(): void {
        inputFocus.claim(slot);
    }

    function dropFocus(event: FocusEvent): void {
        const next = event.relatedTarget;
        if (next instanceof Node && event.currentTarget instanceof Node && event.currentTarget.contains(next)) return;
        inputFocus.release(slot);
    }
</script>

{#if missing}
    <State inline title={t('ledger.guide.terminal_missing')} />
{/if}
<div
    class="guide-term"
    role="group"
    aria-label={label}
    data-guide-terminal={sessionId}
    data-terminal-role="primary"
    hidden={missing}
    bind:this={body}
    onfocuscapture={takeFocus}
    onfocusincapture={takeFocus}
    onfocusoutcapture={dropFocus}
></div>

<style>
  @layer components {
    .guide-term {
        position: relative;
        display: flex;
        flex-direction: column;
        min-width: 0;
        height: var(--oc-terminal-embed-h);
        overflow: hidden;
        background: var(--oc-ground-page);
        border: var(--oc-border) solid var(--oc-line-hairline);
    }

    .guide-term[hidden] {
        display: none;
    }

    .guide-term :global(.guide-term__pane) {
        position: relative;
        display: flex;
        flex: 1 1 auto;
        flex-direction: column;
        min-width: 0;
        min-height: 0;
        padding-left: var(--oc-terminal-inset);
    }
  }
</style>
