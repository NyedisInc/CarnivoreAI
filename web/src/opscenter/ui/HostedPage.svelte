
<script lang="ts">
    import type { Snippet } from 'svelte';
    import { claimWhileMounted, type FrameHost } from './frame-host.svelte';
    import PageSub from './PageSub.svelte';

    interface Props {
        host: FrameHost;
        title: string;
        class?: string;
        root?: HTMLDivElement | undefined;
        onkeydown?: (event: KeyboardEvent) => void;
        tabs?: Snippet;
        bar?: Snippet;
        toolRow?: 'wrap' | 'line';
        toolAlign?: 'end' | 'center';
        notes?: Snippet;
        sub?: Snippet;
        label?: string;
        count?: string;
        actions?: Snippet;
        find?: Snippet;
        stack?: boolean;
        detail?: Snippet;
        detailTitle?: string;
        detailActions?: Snippet;
        detailFill?: boolean;
        detailAccent?: boolean;
        onDetailClose?: () => void;
        selfScroll?: boolean;
        dropped?: Record<string, unknown>;
        children?: Snippet;
        style?: string;
        [attribute: `data-${string}`]: string | undefined;
    }

    let {
        host, title, class: extra = '', root = $bindable(), onkeydown, tabs, bar, toolRow = 'wrap', toolAlign = 'end', notes, sub, label, count,
        actions, find, stack = false, detail, detailTitle, detailActions, detailFill = false, detailAccent = false, onDetailClose, selfScroll = false, dropped = {}, children, ...rest
    }: Props = $props();

    const hasSub = $derived(!!sub || !!label || !!count);
    const hasBar = $derived(!!find || !!bar || hasSub || !!actions);
    const hostDetail = $derived(detail ? { body: detail, title: detailTitle, actions: detailActions, fill: detailFill, onClose: onDetailClose, accent: detailAccent } : undefined);
    // svelte-ignore state_referenced_locally
    claimWhileMounted(host, () => ({ tabs, bar: hasBar ? hostedBar : undefined, barShape: { toolRow, toolAlign }, notes, detail: hostDetail, onkeydown }));
    $effect(() => {
        if (!import.meta.env.DEV) return;
        for (const [name, value] of Object.entries(dropped)) if (value) console.warn('page-prop-dropped-when-hosted', name, title);
    });
</script>


{#snippet hostedBar()}
    {#if find}<div role="search">{@render find()}</div>{/if}
    {#if bar}{@render bar()}{/if}
    {#if hasSub || actions}
        <div class="oc-page__inset-end">
            {#if hasSub}<span class="oc-titlebar__sub"><PageSub {sub} {label} {count} /></span>{/if}
            {#if actions}<div class="oc-titlebar__actions">{@render actions()}</div>{/if}
        </div>
    {/if}
{/snippet}

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div bind:this={root} class="oc-page__hosted {extra}" {...rest} {onkeydown}>
    {#if selfScroll}
        {@render children?.()}
    {:else}
        <div class="oc-page__scroll"><div class="oc-page__main" class:oc-page__main--stack={stack}>{@render children?.()}</div></div>
    {/if}
</div>
