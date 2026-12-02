
<script lang="ts">
    import Page from '../../../opscenter/ui/Page.svelte';
    import type { ItemSettingsController } from '../../item-settings/item-settings-controller.svelte';
    import type { ManagerAdapter } from '../../manager-frame/types';
    import type { Translate } from '../../sessions/types';
    import WidgetsInsetFixture from './WidgetsInsetFixture.svelte';

    interface Props {
        adapter: ManagerAdapter;
        settingsFor: (id: string) => ItemSettingsController;
        t: Translate;
    }

    const { adapter, settingsFor, t }: Props = $props();

    const selfScroll = { scroll: 'self' } as const;
</script>

{#snippet rail()}<nav data-host-side>menu</nav>{/snippet}

<Page class="cat" title="warez" frame="nav" {...selfScroll} side={rail} data-host-root="">
    <WidgetsInsetFixture {adapter} {settingsFor} {t} />
</Page>
