<script lang="ts">
  /* there is nothing */
  import { t } from '../sdk';
  import { confirmKey, type Confirm } from './round-confirm';

  let { confirm, failed }: { confirm: Confirm | null; failed: boolean } = $props();
</script>

{#if confirm}
  <p class="rb-confirm" data-confirm data-delivered={confirm.delivered} data-kept={confirm.kept ? 'true' : undefined} role="status">
    {t(confirmKey(confirm), { title: confirm.title, item: confirm.item })}
  </p>
{/if}
{#if failed}<p class="rb-warn" role="status" data-send-failed>{t('cplug.reviewboard.tray.send_failed')}</p>{/if}
