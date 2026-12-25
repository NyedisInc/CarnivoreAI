
<script lang="ts">
    import Button from '../base/Button.svelte';
    import Icon from '../../opscenter/ui/Icon.svelte';
    import { t } from '../i18n/index.svelte';
    import { isSleepFoldOpen, toggleSleepFoldBand } from '../drawer/sleep-fold.svelte';
    import { repaintDrawerRows } from './interaction-globals';
    import SidebarRow from './SidebarRow.svelte';
    import type { FoldedRowPlan, RowPlan } from './row-plan';

    let { bandKey, rows }: { bandKey: string; rows: RowPlan[] | FoldedRowPlan[] } = $props();

    const open = $derived(isSleepFoldOpen(bandKey));

    function toggle(): void {
        toggleSleepFoldBand(bandKey);
        repaintDrawerRows();
    }
    const tipId = $derived(`sleep-fold-tip-${bandKey}`);
    const tipText = $derived(rows.map((r) => r.name.text).join('\n'));
</script>

{#if rows.length}
    <div class="sb-sleep-fold" data-sleep-fold={bandKey} data-open={open ? '1' : '0'}>
        <Button
            variant="quiet"
            size="sm"
            data-sleep-fold-toggle={bandKey}
            aria-expanded={open}
            aria-label={t('sidebar.sleep_fold.toggle', { count: rows.length })}
            data-tooltip={tipText}
            data-tooltip-rich={tipId}
            data-tooltip-side="right"
            onclick={toggle}
        >
            <span class="sb-sleep-fold__moon" aria-hidden="true"><Icon name="moon" size={12} /></span>
            <span class="sb-sleep-fold__count">{t('sidebar.sleep_fold.count', { count: rows.length })}</span>
            <span class="sb-sleep-fold__chev" class:sb-sleep-fold__chev--open={open} aria-hidden="true"><Icon name="chevron-right" size={12} /></span>
        </Button>
        <div id={tipId} hidden data-sleep-fold-tip>
            {#each rows as r (r.key)}<span class="sb-sleep-fold__tip-row"><span class="sb-sleep-fold__tip-icon" aria-hidden="true">{@html r.provider.svg}</span><span class="sb-sleep-fold__tip-name">{r.name.text}</span></span>{/each}
        </div>
        {#if open}
            {#each rows as r (r.key)}{#if r.type !== 'folded'}<SidebarRow {r} />{/if}{/each}
        {/if}
    </div>
{/if}

<style>
    @layer components {
        .sb-sleep-fold {
            display: flex;
            flex-direction: column;
            row-gap: var(--sidebar-row-gap);
            min-width: 0;
        }
        .sb-sleep-fold > :global([data-sleep-fold-toggle]) {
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
        .sb-sleep-fold > :global([data-sleep-fold-toggle]:hover) {
            background: var(--oc-ground-hover);
            color: var(--oc-text-secondary);
        }
        .sb-sleep-fold__moon {
            display: inline-flex;
            flex: 0 0 auto;
            color: inherit;
        }
        .sb-sleep-fold__count {
            flex: 0 0 auto;
            white-space: nowrap;
            font-variant-numeric: tabular-nums;
        }
        .sb-sleep-fold__chev {
            display: inline-flex;
            flex: 0 0 auto;
            margin-left: auto;
            transition: transform var(--oc-motion-fast) ease;
        }
        .sb-sleep-fold__chev--open {
            transform: rotate(90deg);
        }
        :global(.sb-sleep-fold__tip-row) {
            display: flex;
            align-items: center;
            gap: var(--oc-space-1-5);
            min-width: 0;
        }
        :global(.sb-sleep-fold__tip-icon) {
            display: inline-flex;
            flex: 0 0 auto;
            width: 16px;
            height: 16px;
        }
        :global(.sb-sleep-fold__tip-icon svg) {
            width: 100%;
            height: 100%;
        }
        @media (prefers-reduced-motion: reduce) {
            .sb-sleep-fold__chev {
                transition: none;
            }
        }
    }
</style>
