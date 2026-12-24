<script lang="ts">
  import { t } from '../../../lib/i18n/index.svelte';
  import { CHART_H, CHART_W, formatCpu, type CpuChartModel } from './meta';

  interface Props {
    model: CpuChartModel;
    ariaLabel: string;
  }

  let { model, ariaLabel }: Props = $props();

  const PAD_L = 34;
  const PAD_R = 6;
  const PAD_T = 6;
  const PAD_B = 14;
  const PLOT_H = CHART_H - PAD_T - PAD_B;
  const midY = PAD_T + PLOT_H / 2;
  const baseY = PAD_T + PLOT_H;
</script>

<div class="oc-cpu-chart" data-cpu-chart>
  {#if model.series.length > 0}
    <div class="oc-cpu-legend" aria-hidden="true">
      {#each model.series as s (s.key)}
        <span class="oc-cpu-legend__item">
          <span class="oc-cpu-legend__swatch" style="background:{s.color}"></span>
          <span class="oc-cpu-legend__name">{s.label}</span>
          <span class="oc-cpu-legend__val">{formatCpu(s.latest)}</span>
        </span>
      {/each}
    </div>
  {/if}

  <div class="oc-cpu-plot">
    {#if model.hasHistory}
      <svg
        class="oc-cpu-svg"
        viewBox={`0 0 ${CHART_W} ${CHART_H}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={ariaLabel}
      >
        <line class="oc-cpu-grid" x1={PAD_L} y1={PAD_T} x2={CHART_W - PAD_R} y2={PAD_T} />
        <line class="oc-cpu-grid" x1={PAD_L} y1={midY} x2={CHART_W - PAD_R} y2={midY} />
        <line class="oc-cpu-grid oc-cpu-grid--base" x1={PAD_L} y1={baseY} x2={CHART_W - PAD_R} y2={baseY} />

        <text class="oc-cpu-axis" x={PAD_L - 4} y={PAD_T + 5} text-anchor="end">{model.yMaxLabel}</text>
        <text class="oc-cpu-axis" x={PAD_L - 4} y={midY + 3} text-anchor="end">{model.yMidLabel}</text>
        <text class="oc-cpu-axis" x={PAD_L - 4} y={baseY} text-anchor="end">0%</text>

        <text class="oc-cpu-axis" x={PAD_L} y={CHART_H - 2} text-anchor="start">{model.xStartLabel}</text>
        <text class="oc-cpu-axis" x={CHART_W - PAD_R} y={CHART_H - 2} text-anchor="end">{model.xEndLabel}</text>

        {#each model.series as s (s.key)}
          {#if s.area}
            <polygon class="oc-cpu-area" points={s.area} style="fill:{s.color}" />
          {/if}
        {/each}
        {#each model.series as s (s.key)}
          <polyline
            class="oc-cpu-line"
            class:oc-cpu-line--dashed={s.dashed}
            points={s.points}
            style="stroke:{s.color}"
          />
        {/each}
      </svg>
    {:else}
      <p class="oc-cpu-collecting" role="status">{t('opscenter.cpu_monitor.collecting')}</p>
    {/if}
  </div>
</div>

<style>
  @layer components {
    .oc-cpu-chart {
      display: flex;
      flex: 1 1 0;
      flex-direction: column;
      min-height: 92px;
      min-width: 0;
      gap: var(--oc-space-1);
      padding: var(--oc-space-1) var(--oc-space-2);
    }

    .oc-cpu-legend {
      display: flex;
      flex: none;
      flex-wrap: wrap;
      gap: var(--oc-space-1) var(--oc-space-2);
      min-width: 0;
      font-size: var(--oc-fs-micro);
      line-height: var(--oc-lh-tight);
    }

    .oc-cpu-legend__item {
      display: inline-flex;
      align-items: center;
      gap: var(--oc-space-1);
      min-width: 0;
      max-width: 100%;
    }

    .oc-cpu-legend__swatch {
      flex: none;
      width: var(--oc-space-2);
      height: var(--oc-space-1);
      border-radius: var(--oc-radius-xs);
    }

    .oc-cpu-legend__name {
      min-width: 0;
      max-width: 14ch;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      color: var(--oc-text-secondary);
    }

    .oc-cpu-legend__val {
      flex: none;
      font-variant-numeric: tabular-nums;
      color: var(--oc-text-dim);
    }

    .oc-cpu-plot {
      position: relative;
      display: flex;
      flex: 1 1 0;
      min-height: 58px;
      min-width: 0;
      align-items: center;
      justify-content: center;
    }

    .oc-cpu-svg {
      display: block;
      width: 100%;
      height: 100%;
      overflow: visible;
    }

    .oc-cpu-grid {
      stroke: var(--oc-line-faint);
      stroke-width: 0.75;
      vector-effect: non-scaling-stroke;
    }

    .oc-cpu-grid--base {
      stroke: var(--oc-line-rule);
    }

    .oc-cpu-axis {
      fill: var(--oc-text-dim);
      font-family: var(--font-mono);
      font-size: var(--oc-fs-micro);
      font-variant-numeric: tabular-nums;
    }

    .oc-cpu-area {
      opacity: 0.1;
    }

    .oc-cpu-line {
      fill: none;
      stroke-width: 1.75;
      stroke-linejoin: round;
      stroke-linecap: round;
      vector-effect: non-scaling-stroke;
    }

    .oc-cpu-line--dashed {
      stroke-dasharray: 4 3;
      opacity: 0.75;
    }

    .oc-cpu-collecting {
      margin: 0;
      font-size: var(--oc-fs-micro);
      color: var(--oc-text-dim);
      text-align: center;
    }
  }
</style>
