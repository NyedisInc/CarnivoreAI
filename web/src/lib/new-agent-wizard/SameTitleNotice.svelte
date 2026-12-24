
<script lang="ts">
    import Button from '../base/Button.svelte';
    import type { Translate } from '../sessions/types';
    import type { SameTitleMatch } from './same-title';

    interface Props {
        match: SameTitleMatch;
        onReopen: () => void;
        onStartNew: () => void;
        t: Translate;
    }

    let { match, onReopen, onStartNew, t }: Props = $props();
</script>

<div class="naw-same-title" role="status">
    <span class="naw-same-title-line">{t('newagent.same_title.line', { name: match.title })}</span>
    <div class="naw-same-title-actions">
        <Button variant="confirm" size="sm" onclick={onReopen}>{t('newagent.same_title.reopen')}</Button>
        <Button variant="secondary" size="sm" onclick={onStartNew}>{t('newagent.same_title.start_new')}</Button>
    </div>
</div>

<style>
    @layer components {
        .naw-same-title {
            display: flex;
            flex-direction: column;
            gap: var(--oc-space-2);
            padding: var(--oc-space-3);
            border: var(--oc-border) solid var(--oc-line-panel);
            border-radius: var(--oc-radius-control);
            font-size: var(--oc-fs-label);
            font-family: var(--font-mono);
        }

        .naw-same-title-line {
            color: var(--oc-text-primary);
        }

        .naw-same-title-actions {
            display: flex;
            gap: var(--oc-space-2);
        }
    }
</style>
