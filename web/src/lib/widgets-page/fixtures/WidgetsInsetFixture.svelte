<!-- the page frame the widgets page -->
<script lang="ts">
    import { provideInset } from '../../../opscenter/ui/page-inset';
    import type { ItemSettingsController } from '../../item-settings/item-settings-controller.svelte';
    import type { ManagerAdapter } from '../../manager-frame/types';
    import type { Translate } from '../../sessions/types';
    import WidgetsScreen from '../WidgetsScreen.svelte';

    interface Props {
        adapter: ManagerAdapter;
        settingsFor: (id: string) => ItemSettingsController;
        t: Translate;
    }

    const { adapter, settingsFor, t }: Props = $props();
    provideInset();
</script>

<WidgetsScreen embedded previews={false} {adapter} {settingsFor} {t} />
