
<script lang="ts">
  import Checkbox from '../base/Checkbox.svelte';
  import { t } from '../i18n/index.svelte';

  let { checked = $bindable(true) }: { checked?: boolean } = $props();

  export function isChecked(): boolean {
    return checked;
  }
</script>

<Checkbox label={t('restore_offer.notify')} bind:checked />
