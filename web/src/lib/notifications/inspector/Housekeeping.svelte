
<script lang="ts">
    import { onMount } from 'svelte';
    import Check from '../../../opscenter/ui/Check.svelte';
    import { Button, Fold, Segmented } from '../../base';
    import type { Translate } from '../../sessions/types';
    import MutesPanel from '../mute/MutesPanel.svelte';
    import SyncPanel from '../sync/SyncPanel.svelte';
    import { linkKindKey, linkReasonKey } from '../matrix/logic';
    import { matrix, setPaused } from '../matrix/store.svelte';
    import { ghostMode, saveGhostMode, startGhostMode, type GhostModeValue } from '../ghost-mode.svelte';

    interface Props { advanced: boolean; onAdvanced: () => void; t: Translate }
    const { advanced, onAdvanced, t }: Props = $props();
    const link = $derived(matrix.settings.link);
    const ghostHint = $derived(
        ghostMode.mode === 'off' ? t('settings.notify.ghost_mode.hint.off')
        : ghostMode.mode === 'helpers' ? t('settings.notify.ghost_mode.hint.helpers')
        : t('settings.notify.ghost_mode.hint.all'),
    );
    const ghostOptions = $derived([
        { value: 'off', label: t('settings.notify.ghost_mode.off'), attrs: { 'data-ghost-mode': 'off' } },
        { value: 'helpers', label: t('settings.notify.ghost_mode.helpers'), attrs: { 'data-ghost-mode': 'helpers' } },
        { value: 'all', label: t('settings.notify.ghost_mode.all'), attrs: { 'data-ghost-mode': 'all' } },
    ]);

    onMount(() => {
        startGhostMode();
    });
</script>

<section class="ins-panel ins-house" data-ins="house">
    <div class="ins-bar"><h2>{t('notify.routing.house.title')}</h2></div>
    <div class="ins-house__pause">
        <Check role="switch" label={t('settings.notify.pause.label')} hint={t('settings.notify.pause.hint')} checked={matrix.settings.paused} data-ins="pause" onToggle={(next) => void setPaused(next)} />
    </div>
    <div class="ins-house__pause" data-ins="ghost-mode">
        <span class="ins-dim">{t('settings.notify.ghost_mode.label')}</span>
        <Segmented label={t('settings.notify.ghost_mode.label')} size="sm" options={ghostOptions}
            bind:value={() => ghostMode.mode, (next) => void saveGhostMode(next as GhostModeValue)} />
        <p class="ins-dim">{ghostHint}</p>
    </div>
    {#if !advanced && link.kind === 'none'}
        <div class="ins-warn ins-warn--row" role="note" data-ins="no-link">
            <span>{t('notify.routing.house.no_link')}</span>
            <Button size="sm" data-ins="no-link-go" onclick={onAdvanced}>{t('notify.routing.house.no_link.go')}</Button>
        </div>
    {/if}
    <Fold label={t('notify.routing.house.muted')}>{#snippet children()}<MutesPanel {t} />{/snippet}</Fold>
    <Fold label={t('notify.routing.house.sync')}>{#snippet children()}<SyncPanel {t} />{/snippet}</Fold>
    {#if advanced}
        <Fold label={t('notify.routing.house.link')} open>
            {#snippet children()}
                <div class="ins-link" data-ins="link-panel">
                    <p class="ins-dim">{t('notify.routing.house.link.what')}</p>
                    <p><span class="ins-chip" data-ins="link-kind">{t(linkKindKey(link.kind))}</span>{#if link.base} <code data-ins="link-base">{link.base}</code>{/if}</p>
                    <p class="ins-dim" data-ins="link-reason">{t(linkReasonKey(link.reason))}</p>
                </div>
            {/snippet}
        </Fold>
    {/if}
</section>
