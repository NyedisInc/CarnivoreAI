<script lang="ts">
  import { t } from '../sdk';
  import { Button } from '../sdk/ui';
  import type { HeaderSendState } from './header-send';

  let { state, onsend }: { state: Exclude<HeaderSendState, 'hidden'>; onsend: () => void } = $props();
</script>

<Button variant="confirm" size="sm" title={t('cplug.reviewboard.header.send_title')} disabled={state !== 'ready'} data-header-send onclick={onsend}>
  {t(state === 'sending' ? 'cplug.reviewboard.header.sending' : 'cplug.reviewboard.header.send')}
</Button>
