
<script lang="ts">
    import type { Snippet } from 'svelte';
    import type { Translate } from '../sessions/types';
    import type { CplugItem } from './cplugs-adapter';

    interface Props {
        plugin: CplugItem;
        source?: string | null;
        t: Translate;
        children?: Snippet;
    }

    const { plugin, source = null, t, children }: Props = $props();
</script>

<dl class="mgr-facts">
    {#if plugin.version}
        <dt>{t('plugins.page.fact.version')}</dt>
        <dd data-plugin-version>{plugin.version}{#if plugin.byline}{' '}<span class="plp-dim">{plugin.byline}</span>{/if}</dd>
    {/if}
    <dt>{t('plugins.page.fact.id')}</dt>
    <dd data-plugin-id>{plugin.cplugId}</dd>
    {#if plugin.thirdParty}
        <dt>{t('plugins.page.fact.trust')}</dt>
        <dd data-plugin-trust>{t(plugin.unverified ? 'plugins.page.fact.trust_unverified' : 'plugins.page.fact.trust_third_party')}</dd>
        {#if source}
            <dt>{t('warez.trust.source_label')}</dt>
            <dd data-plugin-source>{source}</dd>
        {/if}
        {#if plugin.changedFiles.length}
            <dt>{t('plugins.page.fact.changed_files')}</dt>
            <dd data-plugin-changed>{plugin.changedFiles.join(', ')}</dd>
        {/if}
        {#if plugin.publisher}
            <dt>{t('plugins.page.fact.publisher')}</dt>
            <dd data-plugin-publisher>{plugin.publisher}</dd>
        {/if}
    {/if}
    {@render children?.()}
</dl>
