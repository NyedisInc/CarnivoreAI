
<script lang="ts">
    import { isInset } from '../page-inset';

    const { seen }: { seen: { inset?: boolean } } = $props();
    const inset = isInset();
    $effect.pre(() => {
        seen.inset = inset;
    });
</script>

<span data-probe>probe</span>
