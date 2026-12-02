
<script lang="ts">
    import Tag from '../base/Tag.svelte';
    import type { Translate } from '../sessions/types';
    import type { CplugItem } from './cplugs-adapter';
    import PluginIdentityFacts from './PluginIdentityFacts.svelte';
    import './plugin-pane.css';

    interface Props {
        plugin: CplugItem;
        source?: string | null;
        t: Translate;
    }

    const { plugin, source = null, t }: Props = $props();

    const badge = $derived(
        plugin.trustTier === 'unverified_github' ? 'plugins.page.badge.unverified_github' : plugin.unverified ? 'plugins.page.tier.unverified' : null,
    );
</script>

<div class="plp-region" data-plugin-flow-identity={plugin.cplugId}>
    {#if badge}<Tag tone="warn" data-plugin-flow-trust>{t(badge)}</Tag>{/if}
    {#if plugin.unverified}<p class="plp-warn plp-danger" role="note" data-plugin-flow-risk>{t('plugins.page.sideload.warning.risk')}</p>{/if}
    <PluginIdentityFacts {plugin} {source} {t} />
</div>
