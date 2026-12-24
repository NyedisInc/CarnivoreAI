<script lang="ts">
  import { Tabs, type TabDef } from '../../sdk/ui';
  import { t } from '../../sdk';
  import { READER_TABS, type ReaderTab } from './large-view-state.svelte';

  let { tab, counts, fresh = 0, onSelect, idBase }: { tab: ReaderTab; counts: Record<string, number>; fresh?: number; onSelect: (tab: ReaderTab) => void; idBase: string } = $props();

  const tabs = $derived<TabDef[]>(READER_TABS.map((id) => ({
    id,
    label: t(`cplug.taskmanager.large.tab.${id}`),
    badge: id === 'attach' && fresh > 0 ? t('cplug.taskmanager.large.new_count', { n: fresh }) : (counts[id] ?? null),
  })));
</script>

<Tabs {tabs} active={tab} onSelect={(id) => onSelect(id as ReaderTab)} label={t('cplug.taskmanager.large.tabs')} {idBase} compact />
