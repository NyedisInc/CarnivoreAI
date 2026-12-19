<!-- the base icon button -->
<script lang="ts">
    import type { Snippet } from 'svelte';
    import IconButton from '../base/IconButton.svelte';
    import type { Translate } from '../sessions/types';
    import { EMPTY_BAR, type ViewBar } from './view-bar';
    import './cplug-ui.css';

    interface Props {
        name: string;
        unverified?: boolean;
        note?: string | null;
        bar?: boolean;
        fill?: boolean;
        nameInHost?: boolean;
        own?: ViewBar;
        onToggle?: (id: string, on: boolean) => void;
        t: Translate;
        children?: Snippet;
        after?: Snippet;
    }

    const { name, unverified = false, note = null, bar = true, fill = false, nameInHost = false, own = EMPTY_BAR, onToggle, t, children, after }: Props = $props();
</script>

<section class="cu-frame" class:cu-frame--fill={fill} data-cplug-frame>
    {#if bar}
    <header class="cu-frame__bar" data-btn-density="frame">
        {#if !nameInHost}<span class="cu-frame__name" data-cplug-name>{name}</span>{/if}
        <span class="cu-frame__mark" data-cplug-mark data-unverified={unverified ? '' : undefined}>{t(unverified ? 'cplug_ui.mark.unverified' : 'cplug_ui.mark.third_party')}</span>
        {#if own.text || own.toggles.length}
            <span class="cu-frame__own" role="group" aria-label={t('cplug_ui.frame.own', { name })} title={t('cplug_ui.frame.own', { name })} data-cplug-own>
                {#if own.text}<span class="cu-frame__status" data-cplug-bar-text>{own.text}</span>{/if}
                {#each own.toggles as toggle (toggle.id)}
                    <IconButton label={toggle.label} icon={toggle.icon} variant="pin" pressed={toggle.pressed} data-cplug-bar-toggle={toggle.id}
                        onclick={() => onToggle?.(toggle.id, !toggle.pressed)} />
                {/each}
            </span>
        {/if}
    </header>
    {/if}
    {#if note}<p class="cu-frame__note" role="status" data-cplug-note>{note}</p>{/if}
    {#if children}<div class="cu-box" data-cplug-box>{@render children()}</div>{/if}
    {#if after}{@render after()}{/if}
</section>
