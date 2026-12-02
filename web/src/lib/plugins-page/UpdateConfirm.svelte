
<script lang="ts">
    import Button from '../base/Button.svelte';
    import type { Translate } from '../sessions/types';
    import type { UpdateCard } from './update-confirm';

    interface Props {
        card: UpdateCard;
        busy?: boolean;
        onConfirm: () => void;
        onDismiss: () => void;
        t: Translate;
    }

    const { card, busy = false, onConfirm, onDismiss, t }: Props = $props();
</script>

<div class="plp__confirm" data-cplug-update-confirm role="group" aria-label={card.title}>
    <p class="plp__confirm-text">
        <strong data-cplug-update-title>{card.title}</strong>
        {t('plugins.page.update.same')}
    </p>
    <p class="plp__confirm-text" data-cplug-update-holds>{card.holds}</p>
    {#if card.dropped}<p class="plp__confirm-text" data-cplug-update-dropped>{card.dropped}</p>{/if}
    <div class="plp-actions">
        <Button data-cplug-update-later disabled={busy} onclick={onDismiss}>{t('plugins.page.update.not_now')}</Button>
        <Button variant="confirm" data-cplug-update-run disabled={busy} onclick={onConfirm}>{t('plugins.page.update.confirm')}</Button>
    </div>
</div>
