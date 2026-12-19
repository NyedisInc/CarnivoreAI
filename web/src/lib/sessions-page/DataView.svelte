<!-- could not measure -->
<script lang="ts">
    import { viewport } from '../../opscenter/engine/viewport.svelte';
    import type { ColumnSpec } from '../../opscenter/engine/types';
    import DataTable from '../../opscenter/ui/DataTable.svelte';
    import Glyph from '../Glyph.svelte';
    import Segmented from '../base/Segmented.svelte';
    import Select from '../base/Select.svelte';
    import State from '../base/State.svelte';
    import StatusLed from '../StatusLed.svelte';
    import Tag from '../base/Tag.svelte';
    import type { TagTone } from '../base/classes';
    import Toolbar from '../base/Toolbar.svelte';
    import type { Translate } from '../sessions/types';
    import ViewSwitch from './ViewSwitch.svelte';
    import type { SessionsView } from './views';
    import { BACKUP_FILTERS, OFFLOAD_FILTERS, SORTS, STATE_FILTERS, counts, formatBytes, formatDay, formatIdle, formatWhen, tableRows, visibleGroups, type DataAnswer, type DataFilters, type DataRow, type TableRow } from './data-model';
    import './sessions-data.css';

    interface Props {
        answer: DataAnswer | null;
        status: 'loading' | 'ready' | 'error';
        failed: boolean;
        filters: DataFilters;
        find: string;
        view: SessionsView;
        onView: (next: SessionsView) => void;
        t: Translate;
    }
    let { answer, status, failed, filters = $bindable(), find, view, onView, t }: Props = $props();

    const groups = $derived(answer ? visibleGroups(answer, { ...filters, q: find }) : []);
    const rows = $derived(tableRows(groups));
    const shown = $derived(answer ? counts(groups, answer) : { shown: 0, total: 0 });
    const NM = $derived(t('sessions.page.data.nm'));

    const col = (key: string, minPx: number, weight: number, extra: Partial<ColumnSpec> = {}): ColumnSpec => ({ key, headKey: `sessions.page.data.col.${key}`, minPx, weight, ...extra });
    const WIDE: ColumnSpec[] = [col('session', 220, 4), col('state', 96, 1.4), col('created', 96, 1.2), col('active', 96, 1.2), col('idle', 56, 0.7, { align: 'end' }), col('size', 70, 0.9, { align: 'end' }), col('backup', 90, 1.2), col('offload', 120, 1.6), col('by', 80, 1)];

    const BACKUP_TONE: Record<NonNullable<DataRow['backup']>, TagTone> = { covered: 'ok', behind: 'warn', none: 'danger' };
    const LED: Record<Exclude<DataRow['state'], 'offloaded'>, string> = { live: 'working', asleep: 'asleep', closed: 'dead', unknown: 'unknown' };

    function options(group: 'state' | 'offload' | 'backup', keys: readonly string[]): { value: string; label: string }[] {
        return keys.map((key) => ({ value: key, label: t(`sessions.page.data.filter.${group}.${key}`) }));
    }
    const sizeOf = (row: DataRow): string | null => formatBytes(row.bytes_on_disk ?? row.offloaded_bytes);
    function holdOf(row: DataRow): string | null {
        const day = formatDay(row.hold_until);
        return day ? t('sessions.page.data.hold', { day }) : null;
    }
    const keyOf = (row: TableRow): string => row.key;
</script>

{#snippet facets()}
    <Segmented caption={t('sessions.page.data.filter.state.label')} label={t('sessions.page.data.filter.state.label')} bind:value={filters.state} options={options('state', STATE_FILTERS)} />
    <Segmented caption={t('sessions.page.data.filter.offload.label')} label={t('sessions.page.data.filter.offload.label')} bind:value={filters.offload} options={options('offload', OFFLOAD_FILTERS)} />
    <Segmented caption={t('sessions.page.data.filter.backup.label')} label={t('sessions.page.data.filter.backup.label')} bind:value={filters.backup} options={options('backup', BACKUP_FILTERS)} />
    <div class="sp-g oc-focus-host" data-g="sort">
        <span class="sp-gl">{t('sessions.page.data.sort.label')}</span>
        <Select size="sm" aria-label={t('sessions.page.data.sort.label')} bind:value={filters.sort} options={SORTS.map((key) => ({ value: key, label: t(`sessions.page.data.sort.${key}`) }))} />
    </div>
{/snippet}

{#snippet cell(item: TableRow, column: ColumnSpec)}
    {#if item.kind === 'band'}
        {#if column.key === 'session'}
            <span class="sd-band" data-project={item.group.name ?? ''}>
                <Tag tone="accent">{item.group.name ?? t('sessions.page.filter.no_project')}</Tag>
                {t('sessions.page.data.group', { n: item.group.rows.length, size: formatBytes(item.group.bytes) ?? NM, live: item.group.live, offloaded: item.group.offloaded })}
            </span>
        {/if}
    {:else}
        {@const row = item.row}
        {#if column.key === 'session'}{row.title ?? t('sessions.page.data.untitled')}
        {:else if column.key === 'state'}
            <span class="sd-state" data-state={row.state}>
                {#if row.state === 'offloaded'}<Glyph name="archive" size={14} />{:else}<StatusLed status={LED[row.state]} size="14px" />{/if}
                {t(`sessions.page.data.state.${row.state}`)}
            </span>
        {:else if column.key === 'created'}{formatWhen(row.created_at) ?? NM}
        {:else if column.key === 'active'}{formatWhen(row.last_active_at) ?? NM}
        {:else if column.key === 'idle'}{formatIdle(row.idle_days) ?? NM}
        {:else if column.key === 'size'}{sizeOf(row) ?? NM}
        {:else if column.key === 'backup'}
            {#if row.backup}<Tag tone={BACKUP_TONE[row.backup]}>{t(`sessions.page.data.backup.${row.backup}`)}</Tag>{:else}{NM}{/if}
        {:else if column.key === 'offload'}
            {#if row.state === 'offloaded'}<Tag tone="info">{holdOf(row) ?? t('sessions.page.data.state.offloaded')}</Tag>
            {:else if row.offload_state}<Tag tone="warn">{t(`sessions.page.data.offload.${row.offload_state}`)}</Tag>
            {:else if answer?.save_available}{t('sessions.page.data.offload.no')}
            {:else}{NM}{/if}
        {:else if column.key === 'by'}
            {#if row.creator}<Tag tone={row.creator === 'agent' ? 'info' : 'neutral'}>{t(`sessions.page.data.creator.${row.creator}`)}</Tag>{:else}{NM}{/if}
        {/if}
    {/if}
{/snippet}

<Toolbar band wrap class="sp-bar" filters={facets} label={t('sessions.page.data.filter.label')}>
    {#snippet end()}
        <ViewSwitch {view} {onView} {t} />
        <span class="sp-count" aria-live="polite">{t('sessions.page.count', { shown: shown.shown, total: shown.total })}</span>
    {/snippet}
</Toolbar>
<div class="sp-sepbar" aria-hidden="true"></div>

<div class="sd-body" data-data-view>
    {#if status === 'loading'}<State class="sp-empty" kind="loading" title={t('sessions.page.data.loading')} />
    {:else if !answer}<State class="sp-empty" kind="error" title={t('sessions.page.data.failed')} />
    {:else}
        {#if failed}<p class="oc-notice" role="status" data-strip="data">{t('sessions.page.data.failed')}</p>{/if}
        {#if !answer.save_available}<p class="oc-notice" role="status" data-strip="save-off">{t('sessions.page.data.save_off', { why: t(`sessions.page.data.reason.${answer.save_reason ?? 'save_off'}`) })}</p>{/if}
        {#if groups.length === 0}<State class="sp-empty" title={t('sessions.page.data.empty')} />
        {:else}
            <DataTable columns={WIDE} {rows} rowKey={(item) => keyOf(item)} rowIdAttr="data-session-id" stacked={viewport.phone} band={(item) => item.kind === 'band'} {cell} />
        {/if}
    {/if}
</div>
