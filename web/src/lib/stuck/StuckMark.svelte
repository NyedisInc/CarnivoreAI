
<script lang="ts">
  import { stuckMarkHtml } from './stuck-label';

  interface Props {
    label?: string | null;
    session?: string | null;
  }

  let { label = null, session = null }: Props = $props();
</script>

{@html stuckMarkHtml(label, session)}
