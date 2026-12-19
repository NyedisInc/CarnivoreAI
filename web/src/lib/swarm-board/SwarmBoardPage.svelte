
<script lang="ts">
    import Page from '../../opscenter/ui/Page.svelte';
    import { t } from '../i18n/index.svelte';
    import SwarmBoard from './SwarmBoard.svelte';

    interface Props {
        close?: () => void;
        embedded?: boolean;
    }
    const { close, embedded = false }: Props = $props();
</script>

<Page title={t('swarm.board.title')} onClose={close} {embedded} frame="column" scroll="self">
    <div class="pkg-body" data-swarm-board-page>
        <SwarmBoard />
    </div>
</Page>

<style>
  @layer components {
    .pkg-body {
        min-width: 0;
        min-height: 0;
        padding: var(--oc-space-3);
    }

    @media (min-width: 768px) {
        .pkg-body {
            overflow-y: auto;
        }
    }
  }
</style>
