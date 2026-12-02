
<script lang="ts">
    import { SKILL_KEYS } from '../../../../client/js/labels/skill.js';
    import { Button } from '../base';
    import RevokedBanner from '../catalog/RevokedBanner.svelte';
    import { installedRevocationReason, isInstalledRevoked } from '../catalog/revocation';
    import Tabs, { panelAttrs } from '../../opscenter/ui/Tabs.svelte';
    import type { Translate } from '../sessions/types';
    import type { PluginInspectorSnapshot } from '../plugins/store.svelte';
    import ActivityLog from './ActivityLog.svelte';
    import type { ActivityRow, CplugItem, CplugSheet, CplugUiSlotRow } from './cplugs-adapter';
    import DisableConfirm from './DisableConfirm.svelte';
    import PermissionSheet from './PermissionSheet.svelte';
    import PluginData from './PluginData.svelte';
    import PluginOverview from './PluginOverview.svelte';
    import PluginSettings from './PluginSettings.svelte';
    import UpdateConfirm from './UpdateConfirm.svelte';
    import { updateCard } from './update-confirm';
    import type { HealthRow } from './plugin-health';
    import { paneReason, paneTabs, type PaneTab, type PurgePrice } from './plugin-pane';
    import './plugin-pane.css';

    interface Props {
        plugin: CplugItem;
        tab: PaneTab;
        onTab: (id: PaneTab) => void;
        asking?: boolean;
        busy?: boolean;
        error?: string | null;
        onConfirmOff: () => void;
        onCancelOff: () => void;
        onGrant: (ticks: string[], slotTicks?: string[]) => void;
        uiSlots?: readonly CplugUiSlotRow[];
        sheetStamp?: string;
        sheet?: CplugSheet;
        loadActivity: (cplugId: string) => Promise<ActivityRow[]>;
        purge?: (cplugId: string, confirmToken?: string) => Promise<PurgePrice>;
        onPurged?: () => void;
        onUninstall?: () => void;
        onDisableAndUninstall?: () => void;
        uninstalling?: boolean;
        uninstallError?: string | null;
        health?: HealthRow;
        canActHealth?: boolean;
        onHealth?: () => void;
        inspector?: PluginInspectorSnapshot | null;
        onInspectLogs?: (cplugId: string) => void;
        t: Translate;
    }

    const { plugin, tab, onTab, asking = false, busy = false, error = null, onConfirmOff, onCancelOff, onGrant, uiSlots = [], sheetStamp = '', sheet, loadActivity, purge, onPurged, onUninstall, onDisableAndUninstall, uninstalling = false, uninstallError = null, health, canActHealth = false, onHealth, inspector = null, onInspectLogs, t }: Props = $props();

    const reason = $derived(paneReason(plugin, t));
    const revoked = $derived(isInstalledRevoked(plugin));
    const revocationReason = $derived(installedRevocationReason(plugin));
    const tabs = $derived(paneTabs(plugin, t));
    let laterFor = $state<string | null>(null);
    const update = $derived(laterFor !== null && laterFor === sheetStamp ? null : updateCard(plugin, sheet, t));
    const idBase = $derived(`plugin-pane-${plugin.cplugId}`);
</script>

<div class="plp" data-plugin-pane={plugin.cplugId}>
    {#if revoked}
        <RevokedBanner
            reason={revocationReason}
            since={plugin.revokedSince ?? null}
            onDisableUninstall={onDisableAndUninstall ?? onUninstall}
            busy={uninstalling || busy}
            {t}
        />
    {:else if update}
        <UpdateConfirm card={update} {busy} onConfirm={() => onGrant([], [])} onDismiss={() => (laterFor = sheetStamp)} {t} />
    {:else if reason}
        <div class="plp__why" data-plugin-reason={reason.kind}>
            <div class="plp__why-head">
                <p class="plp__why-lead">{reason.lead}</p>
                {#if reason.kind === 'grant'}
                    <span class="plp__why-act"
                        ><Button variant="confirm" data-plugin-review onclick={() => onTab('permissions')}>{t('plugins.page.pane.review')}</Button></span
                    >
                {/if}
            </div>
            <p class="plp__why-more">{reason.more}</p>
        </div>
    {/if}
    {#if error}<p class="plp__error" role="alert" data-plugin-pane-error>{error}</p>{/if}
    {#if asking}
        <DisableConfirm name={plugin.name} dependents={plugin.deps.enabledDependents} {busy} onConfirm={onConfirmOff} onCancel={onCancelOff} {t} />
    {/if}
    <Tabs class="plp-tabs" {tabs} active={tab} onSelect={(id) => onTab(id as PaneTab)} label={t('plugins.page.pane.tabs', { name: plugin.name })} {idBase} />
    <div class="plp__panel" {...panelAttrs(idBase, tab)} data-plugin-panel={tab}>
        {#key plugin.id}
            {#if tab === 'overview'}
                <PluginOverview {plugin} {health} canAct={canActHealth} onHealth={onHealth} {inspector} {onInspectLogs} onForgotten={onPurged} {t} />
            {:else if tab === 'settings'}
                <PluginSettings {plugin} {t} />
            {:else if tab === 'permissions'}
                {#key sheetStamp}
                    <PermissionSheet
                        rows={plugin.permissions}
                        {uiSlots}
                        missing={plugin.missing}
                        waiting={plugin.state === 'needs_approval'}
                        off={plugin.state === 'disabled'}
                        consent={plugin.consentRequired}
                        warnings={plugin.warnings}
                        {busy}
                        {onGrant}
                        {t}
                    />
                {/key}
                {#if plugin.state !== 'removed'}<ActivityLog load={() => loadActivity(plugin.cplugId)} {t} />{/if}
            {:else}
                <PluginData {plugin} {purge} {onPurged} {t} />
            {/if}
        {/key}
        {#if onUninstall}
            <div class="plp-region" data-plugin-uninstall>
                {#if uninstallError}<p class="plp__error" role="alert" data-plugin-uninstall-error>{uninstallError}</p>{/if}
                <div class="plp-actions">
                    <Button variant="danger" data-act="uninstall" disabled={uninstalling} onclick={onUninstall}
                        >{uninstalling ? t(SKILL_KEYS.uninstallWorking) : t(SKILL_KEYS.actionUninstall)}</Button
                    >
                </div>
            </div>
        {/if}
    </div>
</div>
