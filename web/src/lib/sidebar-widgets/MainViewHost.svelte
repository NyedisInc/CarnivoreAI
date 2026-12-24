<script lang="ts">
  /* the plugin's own */
  import type { Component } from 'svelte';
  import { t } from '../i18n/index.svelte';
  import { drawerResize } from '../menu-page/menu-page-resize';

  const { body, tabId }: { body: Component; tabId?: string } = $props();
  const Body = $derived(body as Component<{ tabId?: string }>);
  let root = $state<HTMLElement | undefined>();
</script>

<div class="oc-page" data-plugin-main-view bind:this={root}>
  <Body {tabId} />
  <div class="oc-page__resize" role="separator" aria-orientation="vertical" tabindex="0" aria-label={t('drawer.resize.label')}
    aria-valuemin={0} {@attach drawerResize(() => root)}></div>
</div>
