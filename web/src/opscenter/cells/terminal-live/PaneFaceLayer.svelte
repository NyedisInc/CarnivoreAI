<script lang="ts">
  import type { PaneFaceCover } from './pane-face-cover.svelte';

  let { cover, sessionId }: { cover: PaneFaceCover; sessionId: string } = $props();
  const face = $derived(cover.offered);
  const Face = $derived(face?.paneComponent);
</script>

{#if cover.mounted && face && Face && sessionId}
  {#key sessionId}
    
    <div class="oc-tl-face" data-pane-face={face.id} data-shown={cover.visible} onpointerdowncapture={() => cover.engage()} onfocusincapture={() => cover.engage()}>
      <Face {sessionId} shown={cover.visible} focusRequest={cover.focusRequest} onTerminal={() => { void cover.showTerminal(); }} />
    </div>
  {/key}
{/if}

<style>
  @layer components {
    .oc-tl-face {
      position: absolute;
      inset: 0;
      display: flex;
      flex-direction: column;
      min-height: 0;
      background: var(--oc-ground-page);
    }

    .oc-tl-face[data-shown='false'] {
      visibility: hidden;
      pointer-events: none;
    }
  }
</style>
