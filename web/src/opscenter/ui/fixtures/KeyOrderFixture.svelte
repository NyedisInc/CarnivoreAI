
<script lang="ts">
    import type { FrameHost } from '../frame-host.svelte';

    interface Props {
        host: FrameHost;
        inner: (event: KeyboardEvent) => void;
    }

    const { host, inner }: Props = $props();
</script>

<div data-row {@attach host.keys('bar')}>
    <input data-inner aria-label="inner" onkeydown={inner} />
</div>
