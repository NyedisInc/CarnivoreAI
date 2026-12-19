<script lang="ts" generics="Row extends Record<string, unknown>">
  import type { Snippet } from 'svelte';
  import type { ColumnSpec } from '../engine/types';
  import { t } from '../../lib/i18n/index.svelte';

  let {
    columns,
    rows,
    rowHeight = 26,
    headHeight = 26,
    bodyType = 'oc-fs-body',
    headType = 'oc-fs-label',
    showHead = true,
    compact = false,
    stacked = false,
    band,
    rowKey,
    rowIdAttr,
    onActivate,
    canActivate,
    rowLabel,
    cell,
  }: {
    columns: ColumnSpec[];
    rows: Row[];
    rowHeight?: number;
    headHeight?: number;
    bodyType?: string;
    headType?: string;
    showHead?: boolean;
    compact?: boolean;
    stacked?: boolean;
    band?: (row: Row) => boolean;
    rowKey: (row: Row, index: number) => string;
    rowIdAttr?: string;
    onActivate?: (row: Row, index: number) => void;
    canActivate?: (row: Row, index: number) => boolean;
    rowLabel?: (row: Row, index: number) => string;
    cell: Snippet<[Row, ColumnSpec, number]>;
  } = $props();

  function onRowKey(event: KeyboardEvent, row: Row, index: number): void {
    if (!onActivate) return;
    if (canActivate && !canActivate(row, index)) return;
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    onActivate(row, index);
  }

  const tracks = $derived(columns.map((column) => `minmax(${trackMin(column)}, ${column.weight}fr)`).join(' '));

  const CELL_PAD_PX = 10;

  function trackMin(column: ColumnSpec): string {
    if (column.minCh === undefined) return `${column.minPx}px`;
    const head = column.headKey ? t(column.headKey).length + 1 : 0;
    const chars = Math.max(column.minCh, head);
    return `max(${column.minPx}px, calc(${chars}ch + ${CELL_PAD_PX + (column.insetPx ?? CELL_PAD_PX)}px))`;
  }

  const lineOne = $derived(columns.filter((column) => column.line !== 2));
  const lineTwo = $derived(columns.filter((column) => column.line === 2));

  function lineTracks(list: ColumnSpec[]): string {
    return list.map((column) => (column.weight > 0 ? `minmax(0, ${column.weight}fr)` : 'auto')).join(' ');
  }

  function acts(row: Row, index: number): boolean {
    if (!onActivate) return false;
    return canActivate ? canActivate(row, index) : true;
  }

  function cellStyle(column: ColumnSpec, inset: number | undefined): string {
    const parts: string[] = [];
    if (column.align === 'end') parts.push('justify-content:flex-end');
    if (inset !== undefined) {
      parts.push(`${column.align === 'end' ? 'padding-right' : 'padding-left'}:${inset}px`);
    }
    return parts.join(';');
  }
</script>

<div
  class="oc-table"
  style={`--oc-table-tracks: ${tracks}; --oc-table-rowheight: ${rowHeight}px; --oc-table-headheight: ${headHeight}px; --oc-table-fs-body: var(--${bodyType}); --oc-table-fs-head: var(--${headType})`}
>
  {#if showHead && !compact && !stacked}
    <div class="oc-table-head" role="row">
      {#each columns as column (column.key)}
        <span
          class="oc-table-cell oc-table-headcell"
          data-col={column.key}
          style={cellStyle(column, column.headInsetPx ?? column.insetPx)}
        >
          {column.headKey ? t(column.headKey) : ''}
        </span>
      {/each}
    </div>
  {/if}
  <div class="oc-table-body">
    {#each rows as row, index (rowKey(row, index))}
      {#if band?.(row)}
        <div class="oc-table-row oc-table-row-band" data-row={rowKey(row, index)} {...rowIdAttr ? { [rowIdAttr]: rowKey(row, index) } : {}}>
          <span class="oc-table-cell" data-col={columns[0]?.key}>{#if columns[0]}{@render cell(row, columns[0], index)}{/if}</span>
        </div>
      {:else if stacked}
        <div class="oc-table-row oc-table-row-stacked" data-row={rowKey(row, index)} {...rowIdAttr ? { [rowIdAttr]: rowKey(row, index) } : {}}>
          {#each columns as column, at (column.key)}
            <span class="oc-table-cell" class:oc-table-cell-title={at === 0} data-col={column.key}>
              {#if at > 0 && column.headKey}<span class="oc-table-label">{t(column.headKey)}</span>{/if}
              <span class="oc-table-value">{@render cell(row, column, index)}</span>
            </span>
          {/each}
        </div>
      {:else if compact}
        <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
        
        <div
          class="oc-table-row oc-table-row-compact"
          class:oc-table-row-action={acts(row, index)}
          data-row={rowKey(row, index)}
          {...rowIdAttr ? { [rowIdAttr]: rowKey(row, index) } : {}}
          role={acts(row, index) ? 'button' : undefined}
          tabindex={acts(row, index) ? 0 : undefined}
          aria-label={acts(row, index) ? rowLabel?.(row, index) : undefined}
          onclick={acts(row, index) ? () => onActivate?.(row, index) : undefined}
          onkeydown={acts(row, index) ? (event) => onRowKey(event, row, index) : undefined}
        >
          <div class="oc-table-line" style={`grid-template-columns: ${lineTracks(lineOne)}`}>
            {#each lineOne as column (column.key)}
              <span class="oc-table-cell" data-col={column.key} style={cellStyle(column, undefined)}>
                {@render cell(row, column, index)}
              </span>
            {/each}
          </div>
          {#if lineTwo.length}
            <div class="oc-table-line oc-table-line-2" style={`grid-template-columns: ${lineTracks(lineTwo)}`}>
              {#each lineTwo as column (column.key)}
                <span class="oc-table-cell" data-col={column.key} style={cellStyle(column, undefined)}>
                  {@render cell(row, column, index)}
                </span>
              {/each}
            </div>
          {/if}
        </div>
      {:else}
        <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
        
        <div
          class="oc-table-row"
          class:oc-table-row-action={acts(row, index)}
          data-row={rowKey(row, index)}
          {...rowIdAttr ? { [rowIdAttr]: rowKey(row, index) } : {}}
          role={acts(row, index) ? 'button' : undefined}
          tabindex={acts(row, index) ? 0 : undefined}
          aria-label={acts(row, index) ? rowLabel?.(row, index) : undefined}
          onclick={acts(row, index) ? () => onActivate?.(row, index) : undefined}
          onkeydown={acts(row, index) ? (event) => onRowKey(event, row, index) : undefined}
        >
          {#each columns as column (column.key)}
            <span class="oc-table-cell" data-col={column.key} style={cellStyle(column, column.insetPx)}>
              {@render cell(row, column, index)}
            </span>
          {/each}
        </div>
      {/if}
    {/each}
  </div>
</div>

<style>
  @layer components {
    .oc-table {
      display: flex;
      flex-direction: column;
      min-width: 0;
      min-height: 0;
    }

    .oc-table-head,
    .oc-table-row {
      display: grid;
      grid-template-columns: var(--oc-table-tracks);
      min-width: 0;
      align-items: stretch;
    }

    .oc-table-head {
      position: sticky;
      top: 0;
      z-index: var(--oc-z-raised);
      height: var(--oc-table-headheight);
      background: var(--oc-ground-panel);
      box-shadow: inset 0 -1px 0 0 var(--oc-line-rule);
      color: var(--oc-text-secondary);
      font-size: var(--oc-table-fs-body);
      letter-spacing: var(--oc-tracking-label);
      text-transform: uppercase;
    }

    .oc-table-headcell {
      font-size: var(--oc-table-fs-head);
    }

    .oc-table-row {
      height: var(--oc-table-rowheight);
      box-shadow: inset 0 -1px 0 0 var(--oc-line-faint);
      color: var(--oc-text-primary);
      font-size: var(--oc-table-fs-body);
    }

    .oc-table-row:last-child {
      box-shadow: none;
    }

    /* and the focus ring */
    .oc-table-row-action {
      cursor: pointer;
    }

    .oc-table-row-action:hover {
      background: var(--oc-ground-hover, var(--oc-ground-chrome));
    }

    .oc-table-cell {
      display: flex;
      align-items: center;
      min-width: 0;
      padding: 0 var(--oc-cell-pad-x);
      overflow: hidden;
      white-space: nowrap;
      text-overflow: ellipsis;
      box-shadow: inset 1px 0 0 0 var(--oc-line-column);
    }

    .oc-table-cell:first-child {
      box-shadow: none;
    }

    .oc-table-row-compact {
      display: flex;
      flex-direction: column;
      justify-content: center;
      gap: var(--oc-space-0-5);
      height: auto;
      min-height: var(--oc-tap);
      padding: var(--oc-space-1-5) var(--oc-cell-pad-x);
    }

    .oc-table-line {
      display: grid;
      align-items: center;
      gap: var(--oc-gap-parts);
      min-width: 0;
    }

    .oc-table-line-2 {
      font-size: var(--oc-fs-label);
      color: var(--oc-text-secondary);
    }

    .oc-table-row-band {
      grid-template-columns: minmax(0, 1fr);
      height: auto;
      min-height: var(--oc-table-rowheight);
      background: var(--oc-ground-band);
      color: var(--oc-text-primary);
    }

    .oc-table-row-band .oc-table-cell {
      padding-block: var(--oc-space-1-5);
      box-shadow: none;
      white-space: normal;
      overflow: visible;
    }

    .oc-table-row-stacked {
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: var(--oc-space-1) var(--oc-space-3);
      height: auto;
      padding: var(--oc-space-1-5) var(--oc-cell-pad-x);
    }

    .oc-table-row-stacked .oc-table-cell {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: var(--oc-space-0-5);
      padding: 0;
      box-shadow: none;
      white-space: normal;
      overflow: visible;
    }

    .oc-table-row-stacked .oc-table-cell-title {
      grid-column: 1 / -1;
    }

    .oc-table-label {
      color: var(--oc-text-muted);
      font-size: var(--oc-fs-micro);
      letter-spacing: var(--oc-tracking-label);
      text-transform: uppercase;
    }

    .oc-table-value {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--oc-space-1-5);
    }

    .oc-table-row-compact .oc-table-cell {
      padding: 0;
      box-shadow: none;
    }
  }
</style>
