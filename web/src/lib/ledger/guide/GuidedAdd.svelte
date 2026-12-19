
<script lang="ts">
    import { tick, untrack } from 'svelte';
    import Button from '../../base/Button.svelte';
    import { buttonAttrs } from '../../base/classes';
    import Card from '../../base/Card.svelte';
    import Select from '../../base/Select.svelte';
    import State from '../../base/State.svelte';
    import Tag from '../../base/Tag.svelte';
    import CopyField from '../../settings-page/CopyField.svelte';
    import { t as reactiveT } from '../../i18n/index.svelte';
    import type { Translate } from '../../sessions/types';
    import type { ProviderKind } from '../accounts-model';
    import { createLedgerPoller, type LedgerHost } from '../ledger-host';
    import { LEDGER_KEYS } from '../ledger-model';
    import GuideAccountForm from './GuideAccountForm.svelte';
    import GuideTerminal from './GuideTerminal.svelte';
    import { GuideFlow } from './guide-flow.svelte';
    import { GUIDE_POLL_MS, GUIDE_STEPS, currentStep, isWarning, sentenceKey, stepState, type GuideStep, type SetupReason } from './guide-model';

    const REOPEN: readonly SetupReason[] = ['login_moved', 'login_unheld', 'no_live_login'];

    interface Props {
        host: LedgerHost;
        taken: readonly string[] | null;
        startOpen?: boolean;
        open?: boolean;
        onChanged: (provider: ProviderKind) => void | Promise<void>;
        onCloseScreen?: () => void;
        t?: Translate;
    }

    let { host, taken, startOpen = false, open = $bindable(false), onChanged, onCloseScreen, t = reactiveT }: Props = $props();

    // svelte-ignore state_referenced_locally
    const flow = new GuideFlow(host, (provider) => onChanged(provider));
    let another = $state(false);
    let steps = $state<HTMLOListElement | null>(null);

    const setup = $derived(flow.setup);
    const step = $derived(setup ? currentStep(setup) : null);
    const words = $derived({ cli: t(`ledger.guide.cli.${flow.provider}`), name: setup?.account_name ?? '', other: setup?.other_name ?? '', login: setup?.login_name ?? '' });
    const naming = $derived(
        flow.provider !== 'antigravity' && setup !== null && !setup.account_id && (setup.next === 'sign_in' || (setup.next === 'add' && another)),
    );

    let seeded = false;
    $effect(() => {
        if (startOpen && !seeded) open = true;
        seeded = startOpen;
    });

    $effect(() => {
        if (open) untrack(() => void flow.choose(flow.provider));
    });

    // nobody is looking at
    $effect(() => {
        if (!open || !flow.waiting) return;
        const poller = createLedgerPoller({
            tick: () => flow.refresh(),
            isVisible: () => document.visibilityState !== 'hidden',
            intervalMs: GUIDE_POLL_MS,
        });
        poller.start();
        return () => poller.stop();
    });

    $effect(() => {
        if (!open || flow.busy || flow.problem) return;
        if (setup?.reason === 'signed_in_here') untrack(() => void flow.add());
        else if (setup?.reason === 'save_login') untrack(() => void flow.signIn());
    });

    async function go(work: () => Promise<void>): Promise<void> {
        await work();
        await tick();
        const at = document.activeElement;
        if (at && at !== document.body && at.isConnected) return;
        steps?.querySelector<HTMLElement>('[data-state="now"] [data-guide-title], [data-guide-finish]')?.focus();
    }

    function choose(value: string): void {
        another = false;
        void flow.choose(value === 'codex' || value === 'antigravity' ? value : 'claude');
    }

    async function leave(close: boolean): Promise<void> {
        another = false;
        if (close) open = false;
        await flow.finish(close && setup?.next !== 'done');
        if (!close) await flow.choose(flow.provider);
    }

    async function useAnother(): Promise<void> {
        if (flow.provider === 'antigravity') await flow.signIn(true);
        else another = true;
    }

    function changeName(): void {
        steps?.querySelector<HTMLElement>('#ledger-account-name')?.focus();
    }

    function openTerminal(sessionId: string): void {
        onCloseScreen?.();
        void host.openSession(sessionId);
    }

    function markKey(name: GuideStep, where: 'done' | 'now' | 'ahead'): string {
        if (where !== 'done') return `ledger.guide.mark.${where}`;
        const already = (name === 'install' && flow.before.installed) || (name === 'sign_in' && flow.before.signedIn);
        return already ? 'ledger.guide.mark.already' : 'ledger.guide.mark.done';
    }
</script>

{#snippet doing()}
    {#if setup}
        {@const agy = flow.provider === 'antigravity'}
        {#if setup.next === 'install'}
            <Button variant="confirm" data-guide="install" disabled={flow.busy} onclick={() => void go(() => flow.install())}>
                {flow.busy ? t('ledger.guide.do.opening') : t(setup.reason === 'install_ended' ? 'ledger.guide.do.install_again' : 'ledger.guide.do.install', words)}
            </Button>
            <a {...buttonAttrs('quiet', 'md')} href={setup.install_page} target="_blank" rel="noopener noreferrer" data-guide="install-page">{t('ledger.guide.do.install_page')}</a>
        {:else if setup.reason === 'save_unsure_again'}
            <Button variant="confirm" data-guide="unsaved" disabled={flow.busy} onclick={() => void go(() => flow.signIn(true))}>{t('ledger.guide.do.unsaved')}</Button>
            <Button variant="quiet" data-guide="sign-in" disabled={flow.busy} onclick={() => void go(() => flow.signIn())}>{t('ledger.guide.do.reopen_agy')}</Button>
        {:else if setup.reason === 'save_failed' || setup.reason === 'save_unsure'}
            <Button variant="confirm" data-guide="sign-in" disabled={flow.busy} onclick={() => void go(() => flow.signIn())}>{t(setup.reason === 'save_unsure' ? 'ledger.guide.do.reopen_agy' : 'ledger.guide.do.try_again')}</Button>
            <Button variant="quiet" data-guide="unsaved" disabled={flow.busy} onclick={() => void go(() => flow.signIn(true))}>{t('ledger.guide.do.unsaved')}</Button>
        {:else if setup.reason === 'login_moved_again'}
            <Button variant="confirm" data-guide="add-anyway" disabled={flow.busy} onclick={() => void go(() => flow.add(true))}>{t('ledger.guide.do.add_anyway')}</Button>
            <Button variant="quiet" data-guide="sign-in" disabled={flow.busy} onclick={() => void go(() => flow.signIn())}>{t('ledger.guide.do.reopen_agy')}</Button>
        {:else if (setup.next === 'sign_in' || REOPEN.includes(setup.reason)) && !naming}
            <Button variant="confirm" data-guide="sign-in" disabled={flow.busy} onclick={() => void go(() => flow.signIn())}>
                {flow.busy ? t('ledger.guide.do.opening') : t(setup.reason === 'login_seen' ? 'ledger.guide.do.open_agy_look' : REOPEN.includes(setup.reason) ? 'ledger.guide.do.reopen_agy' : agy ? 'ledger.guide.do.open_agy' : 'ledger.guide.do.sign_in')}
            </Button>
        {:else if setup.reason === 'unlisted_waiting' || (setup.next === 'add' && !naming && setup.reason !== 'signed_in_here')}
            <Button variant="confirm" data-guide="add" disabled={flow.busy} onclick={() => void go(() => flow.add())}>
                {t(['add_failed', 'login_changed'].includes(setup.reason) ? 'ledger.guide.do.try_again' : 'ledger.guide.do.add_login')}
            </Button>
            {#if setup.next === 'add'}
                <Button variant="quiet" data-guide="another-login" disabled={flow.busy} onclick={() => void go(() => useAnother())}>{t('ledger.guide.do.different')}</Button>
            {/if}
        {:else if setup.next === 'check_again' || setup.next === 'wait_check'}
            <Button variant="confirm" data-guide="check" onclick={() => void go(() => flow.check())}>{t('ledger.guide.do.check')}</Button>
            {#if setup.account_id && setup.can_replace}
                <Button variant="quiet" data-guide="sign-in" disabled={flow.busy} onclick={() => void go(() => flow.signIn(true))}>{t('ledger.guide.do.sign_in_anyway')}</Button>
            {/if}
        {/if}
        {#if setup.session_id && setup.next !== 'done'}
            <Button variant="secondary" data-guide="terminal" onclick={() => openTerminal(setup.session_id!)}>{t('ledger.guide.do.terminal')}</Button>
        {/if}
        {#if setup.session_id || setup.account_id || flow.waiting}
            <Button variant="quiet" data-guide="cancel" onclick={() => void leave(true)}>{t('ledger.guide.do.cancel')}</Button>
        {/if}
    {/if}
{/snippet}

{#snippet current()}
    {#if setup}
        {#if !flow.problem}
            <State kind={isWarning(setup.reason) ? 'warn' : flow.waiting ? 'loading' : 'empty'} inline data-guide-say={setup.reason} title={t(sentenceKey(setup), words)} />
        {/if}
        {#if setup.next === 'install'}
            <p class="guide__help">{t('ledger.guide.command_help')}</p>
            <CopyField value={setup.install_command} {t} label={t('ledger.guide.command_label')} />
        {/if}
        {#if naming}
            {#key flow.provider}<GuideAccountForm {flow} {taken} {t} />{/key}
        {/if}
        {#if setup.session_id}
            <GuideTerminal sessionId={setup.session_id} label={t('ledger.guide.terminal_label', words)} {t} />
        {/if}
        <div class="guide__actions">{@render doing()}</div>
    {/if}
{/snippet}

<Card id="ledger-add-panel" data-ledger="editor" hidden={!open} foldable bind:open title={t(LEDGER_KEYS.editorSummary)} headingLevel={2}>
    {#snippet children()}
        <div class="guide" data-guide-provider={flow.provider} data-guide-next={setup?.next}>
            <Select
                id="ledger-account-provider"
                label={t(LEDGER_KEYS.editorProviderLabel)}
                disabled={flow.busy}
                value={flow.provider}
                options={[
                    { value: 'claude', label: t(LEDGER_KEYS.editorProviderClaude) },
                    { value: 'codex', label: t(LEDGER_KEYS.editorProviderCodex) },
                    { value: 'antigravity', label: t(LEDGER_KEYS.editorProviderAntigravity) },
                ]}
                onchange={(event) => choose((event.currentTarget as HTMLSelectElement).value)}
            />

            {#if flow.problem}
                <State
                    kind="error"
                    inline
                    data-guide-problem={flow.problem}
                    title={t(`ledger.guide.problem.${flow.problem}`)}
                    actionLabel={t(flow.problem === 'name_refused' ? 'ledger.guide.do.change_name' : 'ledger.guide.do.try_again')}
                    onAction={() => (flow.problem === 'name_refused' ? changeName() : void go(() => flow.again()))}
                />
            {:else if !setup}
                <State kind="loading" inline title={t('ledger.guide.looking')} />
            {/if}

            {#if setup}
                <ol class="guide__steps" bind:this={steps}>
                    {#each GUIDE_STEPS as name, index (name)}
                        {@const where = stepState(setup, name)}
                        <li class="guide__step" data-step={name} data-state={where} aria-current={where === 'now' ? 'step' : undefined}>
                            <div class="guide__head">
                                <span class="guide__title" data-guide-title tabindex="-1">{index + 1}. {t(`ledger.guide.step.${name}`, words)}</span>
                                <Tag tone={where === 'done' ? 'ok' : where === 'now' ? 'info' : 'neutral'}>{t(markKey(name, where))}</Tag>
                            </div>
                            {#if name === step}
                                <div class="guide__body">{@render current()}</div>
                            {/if}
                        </li>
                    {/each}
                </ol>
                {#if setup.next === 'done'}
                    <State
                        kind={isWarning(setup.reason) ? 'warn' : 'empty'}
                        inline
                        data-guide-say={setup.reason}
                        title={t(sentenceKey(setup), words)}
                        hint={setup.provider === 'codex' && flow.profilesReady ? t('ledger.guide.codex_ready') : undefined}
                    />
                    <div class="guide__actions">
                        {#if isWarning(setup.reason)}
                            {#if setup.can_replace}
                                <Button variant="confirm" data-guide="sign-in" disabled={flow.busy} onclick={() => void go(() => flow.signIn(true))}>{t('ledger.guide.do.different')}</Button>
                            {:else}
                                <Button variant="confirm" data-guide="another" onclick={() => void go(() => leave(false))}>{t('ledger.guide.do.another')}</Button>
                            {/if}
                            <Button variant="secondary" data-guide="done" onclick={() => void leave(true)}>{t('ledger.guide.do.keep')}</Button>
                        {:else}
                            <Button variant="confirm" data-guide="done" data-guide-finish onclick={() => void leave(true)}>{t('ledger.guide.do.done')}</Button>
                            <Button variant="secondary" data-guide="another" onclick={() => void go(() => leave(false))}>{t('ledger.guide.do.another')}</Button>
                        {/if}
                    </div>
                {/if}
            {/if}
        </div>
    {/snippet}
</Card>

<style>
  @layer components {
    .guide,
    .guide__body {
        display: flex;
        flex-direction: column;
        gap: var(--oc-space-3);
        min-width: 0;
    }

    .guide__steps {
        display: flex;
        flex-direction: column;
        margin: 0;
        padding: 0;
        list-style: none;
    }

    .guide__step {
        display: flex;
        flex-direction: column;
        gap: var(--oc-space-3);
        padding: var(--oc-space-3) 0;
        border-top: var(--oc-border) solid var(--oc-line-hairline);
    }

    .guide__head {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: var(--oc-space-2);
    }

    .guide__title {
        min-width: 0;
        color: var(--oc-text-secondary);
        overflow-wrap: anywhere;
    }

    .guide__step[data-state='now'] .guide__title {
        color: var(--oc-text-primary);
    }

    .guide__help {
        margin: 0;
        color: var(--oc-text-secondary);
        font-size: var(--oc-fs-hint);
    }

    .guide__actions {
        display: flex;
        flex-wrap: wrap;
        gap: var(--oc-space-2);
    }
  }
</style>
