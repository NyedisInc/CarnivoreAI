<script lang="ts">
  import State from '../base/State.svelte';
  import { switchActivity } from './switch-store.svelte';

  let { accountId }: { accountId: string } = $props();

  const mine = $derived(switchActivity.target === accountId);
</script>

{#if mine && switchActivity.error}
  <div class="dsn" data-switch-note>
    <State kind="error" inline title={switchActivity.error} />
  </div>
{/if}

<style>
  @layer components {
    .dsn {
      display: flex;
      flex-direction: column;
      gap: var(--oc-space-1);
      padding-top: var(--oc-space-1);
    }
  }
</style>
