
<script lang="ts">
    import type { Snippet } from 'svelte';

    const { sub, label, count }: { sub?: Snippet; label?: string; count?: string } = $props();
</script>

{#if sub}
    {@render sub()}
{:else}
    {#if label}<span class="oc-label">{label}</span>{/if}
    {#if count}<span class="oc-titlebar__count">{count}</span>{/if}
{/if}
