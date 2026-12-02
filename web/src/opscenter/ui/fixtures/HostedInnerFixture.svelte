
<script lang="ts">
    import Page from '../Page.svelte';
    import ManagerFrame from '../../../lib/manager-frame/ManagerFrame.svelte';
    import { provideInset } from '../page-inset';
    import InsetContextProbe from './InsetContextProbe.svelte';

    interface Props {
        name: string;
        kind?: 'page' | 'manager';
        onKey?: (event: KeyboardEvent) => void;
        query?: string;
        onQuery?: (next: string) => void;
        seen?: { inset?: boolean };
    }

    const { name, kind = 'page', onKey, query = '', onQuery = () => {}, seen }: Props = $props();
    const rows = { tabs: innerTabs, omniGap: true };
    provideInset();
</script>

{#snippet innerTabs()}<span data-inner-tabs={name} tabindex="-1">tabs</span>{/snippet}

{#if kind === 'manager'}
    <ManagerFrame title={name} class="inner-mgr" items={[]} status={{ kind: 'ready' }} {query} {onQuery} t={(key) => key} />
{:else}
    <Page title={name} label="kit" count="3 items" frame="column" class="inner-cls" data-inner={name} onkeydown={onKey} {...rows}>
        {#snippet bar()}<span data-inner-bar={name} tabindex="-1">bar</span>{#if seen}<InsetContextProbe {seen} />{/if}{/snippet}
        {#snippet notes()}<span data-inner-notes={name}>note</span>{/snippet}
        {#snippet actions()}<span data-inner-act={name}>act</span>{/snippet}
        <p data-inner-body={name}>content</p>
    </Page>
{/if}
