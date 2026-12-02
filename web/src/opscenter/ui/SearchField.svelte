
<script lang="ts">
    import IconButton from '../../lib/base/IconButton.svelte';

    interface Props {
        value: string;
        onInput: (next: string) => void;
        label?: string;
        placeholder?: string;
        ariaLabel?: string;
        keyshortcuts?: string;
        input?: HTMLInputElement | undefined;
        onkeydown?: (event: KeyboardEvent) => void;
        clearLabel?: string;
        [attribute: `data-${string}`]: string | undefined;
    }

    let { value, onInput, label, placeholder, ariaLabel, keyshortcuts, input = $bindable(), onkeydown, clearLabel, ...rest }: Props = $props();
</script>

{#snippet field()}
<label class="oc-page__search">
    {#if label}<span class="oc-label">{label}</span>{/if}
    <input
        bind:this={input}
        class="oc-field"
        data-base-exempt="bare-search-in-the-page-omnibar"
        type="search"
        autocomplete="off"
        spellcheck="false"
        {placeholder}
        aria-label={ariaLabel ?? (label ? undefined : placeholder)}
        aria-keyshortcuts={keyshortcuts}
        {value}
        {onkeydown}
        {...rest}
        oninput={(event) => onInput((event.currentTarget as HTMLInputElement).value)}
    />
</label>
{/snippet}

{#if clearLabel}
    <span class="oc-search-clearable">
        {@render field()}
        {#if value !== ''}
            <IconButton variant="close" icon="close" iconSize={10} label={clearLabel} data-search-clear onclick={() => { onInput(''); input?.focus(); }} />
        {/if}
    </span>
{:else}
    {@render field()}
{/if}
