<!-- could not be read -->
<script lang="ts">
    import Button from '../../base/Button.svelte';
    import Field from '../../base/Field.svelte';
    import State from '../../base/State.svelte';
    import type { Translate } from '../../sessions/types';
    import AccountPathFold from '../AccountPathFold.svelte';
    import { draftRefusal, pathDefaultFor, slugFromName, type AccountDraft } from '../accounts-model';
    import { LEDGER_KEYS } from '../ledger-model';
    import type { GuideFlow } from './guide-flow.svelte';

    const { flow, taken, t }: { flow: GuideFlow; taken: readonly string[] | null; t: Translate } = $props();

    let name = $state('');
    let advanced = $state(false);
    // svelte-ignore state_referenced_locally
    let path = $state(pathDefaultFor(flow.provider));
    let refusal = $state<string | null>(null);
    let found = $state<{ id: string; name: string } | null>(null);
    let unchecked = $state(false);

    async function submit(): Promise<void> {
        if (flow.busy) return;
        found = null;
        unchecked = false;
        const draft: AccountDraft = { name, provider: flow.provider, path, managed: !advanced, color: null };
        refusal = draftRefusal(draft, null, t);
        if (refusal) return;
        const id = slugFromName(name);
        const there = await flow.existing(id);
        if (there === 'unchecked') {
            unchecked = true;
            return;
        }
        if (there && there.added !== 'yes') found = { id, name: there.account_name ?? id };
        else if (there || taken?.includes(id)) refusal = t(LEDGER_KEYS.editorIdTaken, { id });
        if (found || refusal) return;
        await flow.addNamed(draft);
    }
</script>

<form class="guide-form" onsubmit={(event) => {
    event.preventDefault();
    void submit();
}}>
    <Field
        id="ledger-account-name"
        label={t(LEDGER_KEYS.editorNameLabel)}
        autocomplete="off"
        spellcheck={false}
        disabled={flow.busy}
        placeholder={t(LEDGER_KEYS.editorNamePlaceholder)}
        bind:value={name}
        oninput={() => {
            refusal = null;
            found = null;
            unchecked = false;
            flow.problem = null;
        }}
    />
    <AccountPathFold bind:open={advanced} bind:path provider={flow.provider} busy={flow.busy} {t} />
    {#if refusal}
        <State kind="warn" inline data-ledger="editor-refusal" title={refusal} />
    {/if}
    {#if unchecked}
        <State
            kind="warn"
            inline
            data-guide-unchecked
            title={t('ledger.guide.say.name_unchecked')}
            actionLabel={t('ledger.guide.do.try_again')}
            onAction={() => void submit()}
        />
    {/if}
    {#if found}
        {@const account = found}
        <State
            kind="warn"
            inline
            data-guide-exists={account.id}
            title={t('ledger.guide.say.name_exists', { name: account.name })}
            actionLabel={t('ledger.guide.do.go_on_with', { name: account.name })}
            onAction={() => void flow.take(account.id)}
        />
    {/if}
    <div class="guide-form__actions">
        <Button type="submit" variant="confirm" data-ledger="editor-submit" disabled={flow.busy}>
            {flow.busy ? t('ledger.guide.do.opening') : advanced ? t('ledger.guide.do.add_folder') : t('ledger.guide.do.sign_in')}
        </Button>
    </div>
</form>

<style>
  @layer components {
    .guide-form {
        display: flex;
        flex-direction: column;
        gap: var(--oc-space-3);
    }

    .guide-form__actions {
        display: flex;
        flex-wrap: wrap;
        gap: var(--oc-space-2);
    }
  }
</style>
