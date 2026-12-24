
<script lang="ts">
    import { onMount } from 'svelte';
    import { Button } from '../base';
    import ModalShell from '../dialog-frame/ModalShell.svelte';
    import { t } from '../i18n/index.svelte';
    import type { LastSessionChoice } from './confirm';

    interface Props {
        project: string;
        close: (value: LastSessionChoice | null) => void;
    }

    let { project, close }: Props = $props();

    let cancelButton: HTMLElement | null = $state(null);

    onMount(() => cancelButton?.focus());
</script>

<ModalShell look="titlerow" title={t('last_session_lead.title')} overlayClass="last-session-lead" onCancel={() => close(null)}>
    <div data-last-session-lead>
        <p class="last-session-lead__text">{t('last_session_lead.body', { project })}</p>
    </div>
    {#snippet footer()}
        <Button bind:element={cancelButton} onclick={() => close(null)}>{t('last_session_lead.cancel')}</Button>
        <Button data-last-session-lead-choice="archive_anyway" variant="danger" onclick={() => close('archive_anyway')}>{t('last_session_lead.archive_anyway')}</Button>
        <Button data-last-session-lead-choice="archive_project" variant="danger" onclick={() => close('archive_project')}>{t('last_session_lead.archive_project')}</Button>
        <Button data-last-session-lead-choice="sleep_instead" variant="confirm" onclick={() => close('sleep_instead')}>{t('last_session_lead.sleep_instead')}</Button>
    {/snippet}
</ModalShell>

<style>
    @layer components {
        .last-session-lead__text { margin: 0; color: var(--oc-text-bright); }
    }
</style>
