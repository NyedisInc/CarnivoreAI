
<script lang="ts">
    import Tag from '../base/Tag.svelte';
    import type { Translate } from '../sessions/types';
    import RunTerminal from '../runs/RunTerminal.svelte';
    import { outcomeTone, outcomeWord, runTitle } from '../runs/run-format';
    import { readViewRun, runFacts, type RunFacts } from './view-run.svelte';

    interface Props {
        cplugId: string;
        view: string;
        onRun?: (facts: RunFacts) => void;
        t: Translate;
    }

    const { cplugId, view, onRun, t }: Props = $props();

    const read = readViewRun(cplugId, view);
    $effect(() => () => read.stop());

    const run = $derived(read.data?.run ?? null);
    let told = '';
    $effect(() => {
        if (!run) return;
        const facts = runFacts(run);
        const key = JSON.stringify(facts);
        if (key === told) return;
        told = key;
        onRun?.(facts);
    });
</script>

{#if run}
    <div class="cu-run" data-cplug-view-run={run.id}>
        <div class="cu-frame__bar">
            <span class="cu-frame__name">{t('cplug_ui.view_run.title', { title: runTitle(run) })}</span>
            <Tag tone={outcomeTone(run)} data-cplug-view-run-outcome>{outcomeWord(run)}</Tag>
        </div>
        {#key run.id}
            <div class="cu-run__body"><RunTerminal runId={run.id} /></div>
        {/key}
    </div>
{/if}
