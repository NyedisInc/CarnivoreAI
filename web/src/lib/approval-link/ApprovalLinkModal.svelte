
<script lang="ts">
    import ModalShell from '../dialog-frame/ModalShell.svelte';
    import { t } from '../i18n/index.svelte';
    import { Button, Field } from '../base';
    import { ApiError } from '../../opscenter/api/auth.svelte';
    import { lookup, resolve, type LinkView } from './approval-link';

    interface Props {
        token: string;
        close: (value: boolean | null) => void;
    }

    let { token, close }: Props = $props();

    let view = $state<LinkView | null>(null);
    let busy = $state(false);
    let error = $state('');
    let done = $state(false);
    let text = $state('');
    let typed = $state('');
    let picked = $state<string[]>([]);

    function sentence(err: unknown): string {
        return err instanceof ApiError && err.message ? err.message : t('approval_link.failed');
    }

    $effect(() => {
        lookup(token).then((v) => (view = v), (err) => (error = sentence(err)));
    });

    async function decide(ids: string[]): Promise<void> {
        if (busy) return;
        busy = true;
        error = '';
        try {
            await resolve(token, ids, text.trim() || undefined, typed.trim() || undefined);
            done = true;
        } catch (err) {
            error = sentence(err);
        }
        busy = false;
    }

    function toggle(id: string): void {
        picked = picked.includes(id) ? picked.filter((p) => p !== id) : [...picked, id];
    }
</script>

<ModalShell title={t('approval_link.title')} look="titlerow" label={t('approval_link.label')} dismissable={!busy} onCancel={() => close(done)}>
    {#if done}
        <p class="al-line" role="status">{t('approval_link.done')}</p>
    {:else if view}
        <p class="al-line">{view.agent ?? ''}{view.project ? ` / ${view.project}` : ''}</p>
        <p class="al-q">{view.question}</p>
        {#if view.choices.some((c) => c.needs_text)}
            <Field id="al-text" label={t('approval_link.text')} maxlength={2000} bind:value={text} disabled={busy} />
        {/if}
        {#if view.confirm_text}
            <Field id="al-typed" label={t('approval_link.typed', { words: view.confirm_text })} bind:value={typed} disabled={busy} />
        {/if}
        <ul class="al-choices">
            {#each view.choices as c (c.id)}
                <li>
                    <Button
                        variant={c.id === 'deny' || c.id === 'cancel' ? 'secondary' : 'confirm'}
                        disabled={busy || (c.needs_text && !text.trim())}
                        onclick={() => (view?.multi_select && c.id.startsWith('opt:') ? toggle(c.id) : void decide([c.id]))}
                    >{c.label}{c.recommended ? ` (${t('approval_link.recommended')})` : ''}{picked.includes(c.id) ? ' *' : ''}</Button>
                    <span class="al-effect">{c.consequence}</span>
                </li>
            {/each}
        </ul>
        {#if view.multi_select}
            <Button variant="confirm" disabled={busy || picked.length === 0} onclick={() => void decide(picked)}>{t('approval_link.send')}</Button>
        {/if}
    {:else if !error}
        <p class="al-line">{t('approval_link.loading')}</p>
    {/if}
    {#if error}
        <p class="al-error" role="alert">{error}</p>
    {/if}
    {#snippet footer()}
        <Button disabled={busy} onclick={() => close(done)}>{t('approval_link.close')}</Button>
    {/snippet}
</ModalShell>

<style>
  @layer components {
    .al-line { margin: 0 0 var(--oc-space-2); font-size: var(--oc-fs-body); }
    .al-q { margin: 0 0 var(--oc-space-3); font-size: var(--oc-fs-body); }
    .al-choices { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--oc-space-2); }
    .al-effect { margin-left: var(--oc-space-2); font-size: var(--oc-fs-body); }
    .al-error { margin: var(--oc-gap-parts) 0 0; font-size: var(--oc-fs-body); color: var(--oc-coral); }
  }
</style>
