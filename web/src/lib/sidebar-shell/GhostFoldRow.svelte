
<script lang="ts">
    import Button from '../base/Button.svelte';
    import Icon from '../../opscenter/ui/Icon.svelte';
    import { t } from '../i18n/index.svelte';
    import { isGhostFoldOpen, toggleGhostFoldBand } from '../drawer/ghost-fold.svelte';
    import SidebarRow from './SidebarRow.svelte';
    import type { RowPlan } from './row-plan';

    let { bandKey, rows }: { bandKey: string; rows: RowPlan[] } = $props();

    const open = $derived(isGhostFoldOpen(bandKey));
    const tipId = $derived(`ghost-fold-tip-${bandKey}`);
    const tipText = $derived(rows.map((r) => r.name.text).join('\n'));
    const countLabel = $derived(
        rows.length === 1
            ? t('sidebar.ghost_fold.count_one')
            : t('sidebar.ghost_fold.count', { count: rows.length }),
    );
</script>

{#if rows.length}
    <div class="sb-ghost-fold" data-ghost-fold={bandKey} data-open={open ? '1' : '0'}>
        <Button
            variant="quiet"
            size="sm"
            data-ghost-fold-toggle={bandKey}
            aria-expanded={open}
            aria-label={t('sidebar.ghost_fold.toggle', { count: rows.length })}
            data-tooltip={tipText}
            data-tooltip-rich={tipId}
            data-tooltip-side="right"
            onclick={() => toggleGhostFoldBand(bandKey)}
        >
            <span class="sb-ghost-fold__icon" aria-hidden="true"><Icon name="ghost" size={12} /></span>
            <span class="sb-ghost-fold__count">{countLabel}</span>
            <span class="sb-ghost-fold__chev" class:sb-ghost-fold__chev--open={open} aria-hidden="true"><Icon name="chevron-right" size={12} /></span>
        </Button>
        <div id={tipId} hidden data-ghost-fold-tip>
            {#each rows as r (r.key)}<span class="sb-ghost-fold__tip-row"><span class="sb-ghost-fold__tip-icon" aria-hidden="true">{@html r.provider.svg}</span><span class="sb-ghost-fold__tip-name">{r.name.text}</span></span>{/each}
        </div>
        {#if open}
            {#each rows as r (r.key)}<SidebarRow {r} />{/each}
        {/if}
    </div>
{/if}

<style>
    @layer components {
        .sb-ghost-fold {
            display: flex;
            flex-direction: column;
            row-gap: var(--sidebar-row-gap);
            min-width: 0;
        }
        .sb-ghost-fold > :global([data-ghost-fold-toggle]) {
            display: flex;
            align-items: center;
            justify-content: flex-start;
            gap: var(--oc-space-1-5);
            width: 100%;
            min-width: 0;
            height: 26px;
            min-height: 26px;
            padding: 0 var(--oc-space-2);
            border: 0;
            border-radius: var(--oc-radius);
            background: transparent;
            color: color-mix(in oklab, var(--oc-text-dim) 55%, var(--oc-ground-chrome));
            font-size: var(--oc-fs-micro);
            text-align: left;
            text-transform: none;
            letter-spacing: normal;
        }
        .sb-ghost-fold > :global([data-ghost-fold-toggle]:hover) {
            background: var(--oc-ground-hover);
            color: var(--oc-text-secondary);
        }
        .sb-ghost-fold__icon {
            display: inline-flex;
            flex: 0 0 auto;
            color: inherit;
        }
        .sb-ghost-fold__count {
            flex: 0 0 auto;
            white-space: nowrap;
            font-variant-numeric: tabular-nums;
        }
        .sb-ghost-fold__chev {
            display: inline-flex;
            flex: 0 0 auto;
            margin-left: auto;
            transition: transform var(--oc-motion-fast) ease;
        }
        .sb-ghost-fold__chev--open {
            transform: rotate(90deg);
        }
        :global(.sb-ghost-fold__tip-row) {
            display: flex;
            align-items: center;
            gap: var(--oc-space-1-5);
            min-width: 0;
        }
        :global(.sb-ghost-fold__tip-icon) {
            display: inline-flex;
            flex: 0 0 auto;
            width: 16px;
            height: 16px;
        }
        :global(.sb-ghost-fold__tip-icon svg) {
            width: 100%;
            height: 100%;
        }
        @media (prefers-reduced-motion: reduce) {
            .sb-ghost-fold__chev {
                transition: none;
            }
        }
    }
</style>
