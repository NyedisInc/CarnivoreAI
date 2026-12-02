
<script lang="ts">
    import Page from '../../../../opscenter/ui/Page.svelte';
    import PackPanels from '../../../pack-page/PackPanels.svelte';
    import type { PackTab } from '../../../pack-page/pack-hash';
    import type { Translate } from '../../../sessions/types';
    import InstalledPage from '../InstalledPage.svelte';
    import type { MenuSources } from '../model';
    import type { MenuNode } from '../route';

    interface Props {
        host: 'warez' | 'pack';
        node?: Extract<MenuNode, { scope: 'installed' | 'look' }>;
        sources?: MenuSources;
        t?: Translate;
        onNavigate?: (node: MenuNode) => void;
        packTab?: PackTab;
    }

    const { host, node, sources, t = (key: string) => key, onNavigate = () => {}, packTab = 'skills' }: Props = $props();

    const selfScroll = { scroll: 'self' } as const;
</script>

{#snippet rail()}<nav data-host-side>menu</nav>{/snippet}

{#if host === 'warez' && node && sources}
    <Page class="cat" title="warez" frame="nav" {...selfScroll} side={rail} data-host-root="">
        <InstalledPage {node} {sources} {t} {onNavigate} />
    </Page>
{:else}
    <Page class="pledger mgr pack-page" title="pack" frame="column" {...selfScroll} data-host-root="">
        <PackPanels tab={packTab} />
    </Page>
{/if}
