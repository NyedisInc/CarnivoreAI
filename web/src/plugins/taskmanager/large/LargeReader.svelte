<script lang="ts">
  import { State } from '../../sdk/ui';
  import { t } from '../../sdk';
  import { largeView } from './large-view-state.svelte';
  import ReaderTask from './ReaderTask.svelte';
  import './large-layout.css';
</script>

<section class="lv-reader" data-task-manager-large-reader aria-label={t('cplug.taskmanager.large.title')}>
  {#if largeView.id > 0}
    {#key largeView.id}<ReaderTask list={largeView.list} id={largeView.id} />{/key}
  {:else}
    <State title={t('cplug.taskmanager.large.empty')} data-task-manager-large-empty />
  {/if}
</section>
