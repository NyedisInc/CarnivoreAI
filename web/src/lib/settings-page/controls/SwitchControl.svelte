
<script lang="ts">
    import Switch from '../../base/Switch.svelte';
    import { MANAGER_KEYS } from '../../manager-frame/manager-model';
    import type { Translate } from '../../sessions/types';
    import { autoSleep, autoSleepActivity, saveAutoSleep, saveUnreadPolicy } from '../../auto-sleep/auto-sleep-store.svelte';
    import { cardSettings, followSettings, setCardSwitch } from '../../crosstalk/terminal-cards/prefs.svelte';
    import { saveAnimations } from '../../motion/animations-pref';
    import { animationsState, refreshAnimations } from '../../motion/animations-state.svelte';
    import { rowLights, saveRowLights, startRowLights } from '../../motion/row-lights.svelte';
    import { railDockNames, saveRailDockNames, startRailDockNames } from '../../sidebar-widgets/rail-dock-names.svelte';
    import { saveWaitingRow, sidebarWaitingRow, startWaitingRow } from '../../sidebar-waiting/waiting-row.svelte';
    import { bellGroups, saveBellGroup, saveWaitingGroup, sidebarWaitingGroups, startBellGroups, startWaitingGroups } from '../../sidebar-waiting/waiting-groups.svelte';
    import { quietWatched, refreshQuietWatched, saveQuietWatched } from '../../notifications/quiet-watched.svelte';
    import { optionalAlerts, saveOptionalAlerts, startOptionalAlerts } from '../../notifications/optional-alerts.svelte';
    import { sectionShown, setSectionShown } from '../../drawer/section-visibility.svelte';
    import { settingsDoc } from '../settings-doc.svelte';
    import { settingKey, type SettingDef } from '../settings-registry';

    interface Props {
        def: SettingDef;
        t: Translate;
    }

    const { def, t }: Props = $props();


    const enabled = $derived.by(() => {
        const c = def.control;
        if (c.kind === 'config-toggle') {
            return !!(settingsDoc.summary?.[c.field.group] as Record<string, unknown> | undefined)?.[c.field.key];
        }
        if (c.kind === 'auto-sleep') return !!autoSleep.data?.enabled;
        if (c.kind === 'auto-sleep-unread') return !(autoSleep.data?.unread_blocks_sleep ?? false);
        if (c.kind === 'auto-sleep-leads') return autoSleep.data?.leads_sleep ?? false;
        if (c.kind === 'animations') return animationsState.on;
        if (c.kind === 'quiet-watched') return quietWatched.on;
        if (c.kind === 'optional-alerts') return optionalAlerts.on;
        if (c.kind === 'row-lights') return rowLights.on;
        if (c.kind === 'rail-dock-names') return railDockNames.on;
        if (c.kind === 'sidebar-waiting-row') return sidebarWaitingRow.on;
        if (c.kind === 'sidebar-waiting-group') return sidebarWaitingGroups.groups[c.group];
        if (c.kind === 'bell-group') return bellGroups.groups[c.group];
        if (c.kind === 'sidebar-section') return sectionShown(c.section === 'open' ? 'open' : 'sleeping');
        if (c.kind === 'crosstalk-card') return cardSettings[c.switch];
        return false;
    });
    followSettings();
    refreshQuietWatched();
    startOptionalAlerts();
    startRowLights();
    startRailDockNames();
    startWaitingRow();
    startWaitingGroups();
    startBellGroups();
    const busy = $derived(settingsDoc.status[def.id]?.state === 'saving');
    const ready = $derived(def.control.kind !== 'config-toggle' || settingsDoc.summary !== null);

    function toggle(next: boolean): void {
        const c = def.control;
        if (c.kind === 'config-toggle') {
            void settingsDoc.applyToggle(def.id, c.field, next);
        } else if (c.kind === 'auto-sleep') {
            const minutes = autoSleep.data?.idle_minutes ?? 60;
            void settingsDoc.track(def.id, async () => ((await saveAutoSleep(next, minutes)) ? null : (autoSleepActivity.error ?? t('settings.status.error'))));
        } else if (c.kind === 'auto-sleep-unread') {
            void settingsDoc.track(def.id, async () => ((await saveUnreadPolicy({ unread_blocks_sleep: !next })) ? null : (autoSleepActivity.error ?? t('settings.status.error'))));
        } else if (c.kind === 'auto-sleep-leads') {
            void settingsDoc.track(def.id, async () => ((await saveUnreadPolicy({ leads_sleep: next })) ? null : (autoSleepActivity.error ?? t('settings.status.error'))));
        } else if (c.kind === 'crosstalk-card') {
            const which = c.switch;
            void settingsDoc.track(def.id, async () => (await setCardSwitch(which, next)));
        } else if (c.kind === 'quiet-watched') {
            void settingsDoc.track(def.id, async () => await saveQuietWatched(next));
        } else if (c.kind === 'optional-alerts') {
            void settingsDoc.track(def.id, async () => await saveOptionalAlerts(next));
        } else if (c.kind === 'row-lights') {
            void settingsDoc.track(def.id, async () => await saveRowLights(next));
        } else if (c.kind === 'rail-dock-names') {
            void settingsDoc.track(def.id, async () => await saveRailDockNames(next));
        } else if (c.kind === 'sidebar-waiting-row') {
            void settingsDoc.track(def.id, async () => await saveWaitingRow(next));
        } else if (c.kind === 'sidebar-waiting-group') {
            const group = c.group;
            void settingsDoc.track(def.id, async () => await saveWaitingGroup(group, next));
        } else if (c.kind === 'bell-group') {
            const group = c.group;
            void settingsDoc.track(def.id, async () => await saveBellGroup(group, next));
        } else if (c.kind === 'sidebar-section') {
            const section = c.section;
            void settingsDoc.track(def.id, async () => {
                setSectionShown(section, next);
                return null;
            });
        } else if (c.kind === 'animations') {
            void settingsDoc.track(def.id, async () => {
                const why = await saveAnimations(next);
                refreshAnimations();
                return why;
            });
        }
    }
</script>

{#if ready}
    <div class="st-switch">
        <Switch
            label=""
            bind:checked={() => enabled, (next) => toggle(next)}
            disabled={busy}
            aria-label={t(MANAGER_KEYS.toggleLabel, { name: t(settingKey(def.id, 'label')) })}
        />
    </div>
{:else}
    <span class="sf__hint">{t('settings.page.loading')}</span>
{/if}

<style>
    .st-switch {
        display: flex;
    }
</style>
