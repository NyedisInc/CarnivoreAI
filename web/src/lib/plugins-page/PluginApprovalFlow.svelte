<!-- no grant for a revoked plugin waiting on the owner -->
<script lang="ts">
    import Button from '../base/Button.svelte';
    import RevokedBanner from '../catalog/RevokedBanner.svelte';
    import { installedRevocationReason } from '../catalog/revocation';
    import ModalShell from '../dialog-frame/ModalShell.svelte';
    import { goToFragment } from '../approvals/waiting';
    import type { Translate } from '../sessions/types';
    import type { CplugItem, CplugSheet } from './cplugs-adapter';
    import { grantCplug, sheetStamp, type GrantOptions } from './cplug-grant';
    import { asksGrant, firstStep, grantOptionsFor, loadStep, offWithChangedCode, pluginSource, type FlowStep } from './approval-flow';
    import { paneReason, stateTone, stateWord } from './plugin-pane';
    import { PLUGINS_FRAGMENT } from './plugin-settings-link';
    import { refusalCode } from './sideload-switch';
    import type { SideloadOutcome } from './sideload-outcome';
    import PermissionSheet from './PermissionSheet.svelte';
    import PluginGrantIdentity from './PluginGrantIdentity.svelte';
    import PluginOverview from './PluginOverview.svelte';
    import UpdateConfirm from './UpdateConfirm.svelte';
    import './plugin-pane.css';

    const STALE_SHEET = new Set(['consent_stale', 'consent_mismatch']);

    interface Props {
        cplugId: string | null;
        outcome?: SideloadOutcome | null;
        t: Translate;
        close: (value: boolean | null) => void;
        load?: (cplugId: string) => Promise<FlowStep>;
        source?: (plugin: CplugItem) => Promise<string | null>;
        grant?: (cplugId: string, ticks: string[], options: GrantOptions) => Promise<unknown>;
    }

    const {
        cplugId,
        outcome = null,
        t,
        close,
        load = (id) => loadStep(id, t),
        source = (plugin) => pluginSource(plugin, t),
        grant = (id, ticks, options) => grantCplug(id, ticks, t, undefined, undefined, options),
    }: Props = $props();

    const loading: FlowStep = { kind: 'loading' };
    // svelte-ignore state_referenced_locally
    const start = outcome ? firstStep(outcome) : { step: loading, target: cplugId };
    const target = start.target;
    let step = $state<FlowStep>(start.step);
    let busy = $state(false);
    let error = $state<string | null>(null);
    let origin = $state<{ id: string; line: string | null } | null>(null);

    // svelte-ignore state_referenced_locally
    const approved = outcome !== null && outcome.kind !== 'refused';
    const plugin = $derived<CplugItem | null>('plugin' in step ? step.plugin : null);
    const owing = $derived(step.kind === 'update' || step.kind === 'sheet');
    const sheet = $derived<CplugSheet | undefined>(step.kind === 'update' || step.kind === 'sheet' ? step.sheet : undefined);
    const stamp = $derived(sheet ? sheetStamp(sheet) : '');
    const title = $derived(
        plugin
            ? t('plugins.page.flow.title', { name: plugin.name })
            : step.kind === 'refused'
              ? t('plugins.page.flow.refused_title')
              : approved
                ? t('plugins.page.flow.sideload_approved')
                : t('plugins.page.flow.title_any'),
    );

    async function show(id: string): Promise<void> {
        step = await load(id);
    }

    if (target) void show(target);

    $effect(() => {
        const shown = plugin;
        if (!shown || origin?.id === shown.cplugId) return;
        origin = { id: shown.cplugId, line: null };
        void source(shown).then((line) => {
            if (origin?.id === shown.cplugId) origin = { id: shown.cplugId, line };
        });
    });

    async function granted(ticks: string[], slotTicks?: string[], keepOff = false): Promise<void> {
        if (!plugin || busy) return;
        const id = plugin.cplugId;
        busy = true;
        error = null;
        try {
            await grant(id, ticks, grantOptionsFor(plugin, sheet, slotTicks, keepOff));
            await show(id);
        } catch (failure) {
            error = failure instanceof Error ? failure.message : String(failure);
            if (STALE_SHEET.has(refusalCode(failure) ?? '')) await show(id);
        } finally {
            busy = false;
        }
    }

    function finish(): void {
        close(step.kind === 'done' || step.kind === 'loaded' ? true : null);
    }

    function openPluginsPage(): void {
        finish();
        goToFragment(PLUGINS_FRAGMENT);
    }
</script>

<ModalShell look="titlerow" {title} overlayClass="na-flow" onCancel={finish} data-plugin-flow={plugin?.cplugId ?? target ?? ''}>
    <div class="plp" data-plugin-flow-step={step.kind}>
        {#if approved}
            <div class="plp__why"><p class="plp__why-lead" data-tone="on" role="status" data-plugin-flow-approved>{t('plugins.page.flow.sideload_approved')}</p></div>
        {/if}
        {#if step.kind === 'loading'}
            <p class="plp-note" role="status">{t('plugins.page.flow.loading')}</p>
        {:else if step.kind === 'refused'}
            <p class="plp__error" role="alert" data-plugin-flow-refused>{t('plugins.page.flow.refused', { reason: step.message })}</p>
        {:else if step.kind === 'error'}
            <p class="plp__error" role="alert" data-plugin-flow-error>{step.message}</p>
        {:else if step.kind === 'unnamed'}
            <p class="plp-note" role="status" data-plugin-flow-unnamed>{t('plugins.page.sideload.flow_unnamed')}</p>
        {:else if step.kind === 'loaded'}
            <p class="plp-note" role="status" data-plugin-flow-loaded>{t('plugins.page.flow.loaded', { name: step.name })}</p>
        {:else if step.kind === 'revoked'}
            <RevokedBanner reason={installedRevocationReason(step.plugin)} since={step.plugin.revokedSince ?? null} {t} />
            <PluginGrantIdentity plugin={step.plugin} source={origin?.line ?? null} {t} />
        {:else if step.kind === 'done'}
            {@const why = paneReason(step.plugin, t)}
            <div class="plp__why">
                <p class="plp__why-lead" data-tone={stateTone(step.plugin)} role="status" data-plugin-flow-done={step.plugin.state}>
                    {step.plugin.state === 'active'
                        ? t('plugins.page.flow.running', { name: step.plugin.name })
                        : t('plugins.page.flow.now', { name: step.plugin.name, state: stateWord(step.plugin, t) })}
                </p>
                {#if why}<p class="plp__why-more">{why.more}</p>{/if}
            </div>
            {#if error}<p class="plp__error" role="alert" data-plugin-flow-error>{error}</p>{/if}
            <PluginOverview plugin={step.plugin} {t} />
        {:else}
            {#if approved}
                <p class="plp-note" data-plugin-flow-next>{t(asksGrant(step) ? 'plugins.page.flow.next' : 'plugins.page.flow.next_approve')}</p>
            {/if}
            <PluginGrantIdentity plugin={step.plugin} source={origin?.line ?? null} {t} />
            {#if error}<p class="plp__error" role="alert" data-plugin-flow-error>{error}</p>{/if}
            {#if step.kind === 'update'}
                
                <UpdateConfirm card={step.card} {busy} onConfirm={() => void granted([], [])} onDismiss={finish} {t} />
            {:else}
                {@const offOwed = offWithChangedCode(step.plugin)}
                {#if offOwed}<p class="plp-note" data-plugin-flow-turns-on>{t('plugins.page.flow.turns_on')}</p>{/if}
                {#key stamp}
                    <PermissionSheet
                        rows={step.plugin.permissions}
                        uiSlots={step.uiSlots}
                        missing={step.plugin.missing}
                        waiting={step.plugin.state === 'needs_approval' || offOwed}
                        off={step.plugin.state === 'disabled'}
                        consent={step.plugin.consentRequired}
                        warnings={step.plugin.warnings}
                        {busy}
                        onGrant={(ticks, slotTicks) => void granted(ticks, slotTicks)}
                        onKeepOff={offOwed ? (ticks, slotTicks) => void granted(ticks, slotTicks, true) : undefined}
                        {t}
                    />
                {/key}
            {/if}
        {/if}
    </div>
    {#snippet footer()}
        {#if step.kind === 'unnamed'}
            <Button size="sm" data-plugin-flow-open-page="" onclick={openPluginsPage}>{t('plugins.page.sideload.flow_open_page')}</Button>
        {/if}
        <Button size="sm" data-plugin-flow-close="" onclick={finish}>{t(owing || step.kind === 'loading' ? 'plugins.page.flow.later' : 'plugins.page.flow.done')}</Button>
    {/snippet}
</ModalShell>
