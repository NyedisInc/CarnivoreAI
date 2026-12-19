
<script lang="ts">
  import type { SessionScope } from '../../../widgets/session-scope';
  let { instance, page, scope = null }: { instance?: string; page?: string; scope?: SessionScope | null } = $props();
</script>

<div data-stub-widget={instance} data-page={page} data-scope-session={scope ? scope.sessionId : undefined}></div>
