
<script lang="ts">
    import Page from '../Page.svelte';
    import HostedInnerFixture from './HostedInnerFixture.svelte';

    interface Props {
        layout: 'column' | 'nav-side' | 'nav-pair';
        kind?: 'page' | 'manager';
        second?: boolean;
        ownNotes?: boolean;
        onKey?: (event: KeyboardEvent) => void;
        query?: string;
        onQuery?: (next: string) => void;
        seen?: { inset?: boolean };
    }

    const { layout, kind = 'page', second = false, ownNotes = false, onKey, query, onQuery, seen }: Props = $props();
    // svelte-ignore state_referenced_locally
    let showSecond = $state(second);

    const selfScroll = { scroll: 'self' } as const;

    export function dropSecond(): void {
        showSecond = false;
    }
</script>

{#snippet hostSide()}<nav data-host-side>rail</nav>{/snippet}
{#snippet hostNotes()}<span data-host-notes tabindex="-1">own note</span>{/snippet}
{#snippet inner()}
    <HostedInnerFixture name="first" {kind} {onKey} {query} {onQuery} {seen} />
    {#if showSecond}<HostedInnerFixture name="second" />{/if}
{/snippet}

{#if layout === 'column'}
    <Page title="host" frame="column" {...selfScroll} notes={ownNotes ? hostNotes : undefined} data-host-root="">{@render inner()}</Page>
{:else if layout === 'nav-side'}
    <Page title="host" frame="nav" {...selfScroll} side={hostSide} notes={ownNotes ? hostNotes : undefined} data-host-root="">{@render inner()}</Page>
{:else}
    <Page title="host" frame="nav" {...selfScroll} pair pairOpen pairTitle="pane" side={hostSide} notes={ownNotes ? hostNotes : undefined} data-host-root="">
        {@render inner()}
    </Page>
{/if}
