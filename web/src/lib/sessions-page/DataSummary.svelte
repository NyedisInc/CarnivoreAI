
<script lang="ts">
    import Glyph from '../Glyph.svelte';
    import StatusLed from '../StatusLed.svelte';
    import type { Translate } from '../sessions/types';
    import { formatBytes, type DataSummary } from './data-model';

    interface Props {
        summary: DataSummary;
        saveAvailable: boolean;
        t: Translate;
    }
    const { summary, saveAvailable, t }: Props = $props();
    const vault = $derived(formatBytes(summary.vault_bytes));
    const behind = $derived(saveAvailable ? summary.backup_behind : null);
</script>

<div class="sp-sum" role="list" aria-label={t('sessions.page.data.summary.label')}>
    <span class="sp-pair" role="listitem"><Glyph name="terminal" size={14} /><b data-sum="sessions">{summary.sessions}</b> {t('sessions.page.data.summary.sessions')} <b data-sum="projects">{summary.projects}</b> {t('sessions.page.data.summary.projects')}</span>
    <span class="sp-pair" role="listitem"><StatusLed status="working" size="14px" /><b data-sum="live">{summary.live}</b> {t('sessions.page.data.state.live')}</span>
    <span class="sp-pair" role="listitem"><StatusLed status="asleep" size="14px" /><b data-sum="asleep">{summary.asleep}</b> {t('sessions.page.data.state.asleep')}</span>
    <span class="sp-pair" role="listitem"><Glyph name="archive" size={14} /><b data-sum="offloaded">{summary.offloaded}</b> {t('sessions.page.data.state.offloaded')}</span>
    {#if behind !== null}
        <span class="sp-pair" role="listitem"><Glyph name="alarm" size={14} /><b data-sum="behind">{behind}</b> {t('sessions.page.data.summary.behind')}</span>
    {/if}
    {#if vault !== null}
        <span class="sp-pair" role="listitem"><Glyph name="database" size={14} /><b data-sum="vault">{vault}</b> {t('sessions.page.data.summary.vault')}</span>
    {/if}
</div>
