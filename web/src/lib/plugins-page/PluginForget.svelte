
<script lang="ts">
    import Button from '../base/Button.svelte';
    import { failureDetail, nonEmptyErrorMessageOr } from '../errors/failure-reason';
    import type { Translate } from '../sessions/types';
    import type { CplugItem } from './cplugs-adapter';
    import { forgetPlugin } from './plugin-pane';

    interface Props {
        plugin: CplugItem;
        forget?: (name: string) => Promise<unknown>;
        onForgotten?: () => void;
        t: Translate;
    }

    const { plugin, forget = forgetPlugin, onForgotten, t }: Props = $props();

    let asking = $state(false);
    let busy = $state(false);
    let error = $state<string | null>(null);

    async function go(): Promise<void> {
        busy = true;
        error = null;
        try {
            await forget(plugin.cplugId);
            asking = false;
            onForgotten?.();
        } catch (failure) {
            error = failureDetail(failure) || nonEmptyErrorMessageOr(failure, t('plugins.page.forget.failed'));
        } finally {
            busy = false;
        }
    }
</script>

<div class="plp-region" data-plugin-forget>
    <h3 class="pl-label">{t('plugins.page.forget.label')}</h3>
    <p class="plp-brief">{t('plugins.page.forget.what', { name: plugin.name })}</p>
    {#if !asking}
        <div class="plp-actions">
            <Button variant="danger" data-forget-ask disabled={busy} onclick={() => (asking = true)}>{t('plugins.page.forget.button')}</Button>
        </div>
    {:else}
        <div class="plp-price" data-forget-confirm role="group" aria-label={t('plugins.page.forget.label')}>
            <p class="plp-brief">{t('plugins.page.forget.confirm', { name: plugin.name })}</p>
            <div class="plp-actions">
                <Button data-forget-cancel disabled={busy} onclick={() => (asking = false)}>{t('plugins.page.disable.cancel')}</Button>
                <Button variant="danger" data-forget-go disabled={busy} onclick={() => void go()}>{t('plugins.page.forget.go')}</Button>
            </div>
        </div>
    {/if}
    {#if error}<p class="plp-fail" data-forget-error>{error}</p>{/if}
</div>
