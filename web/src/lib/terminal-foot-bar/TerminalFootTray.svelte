
<script lang="ts">
  import { untrack } from 'svelte';
  import { t } from '../i18n/index.svelte';
  import Button from '../base/Button.svelte';
  import IconButton from '../base/IconButton.svelte';
  import Icon from '../../opscenter/ui/Icon.svelte';
  import { openAttachmentLightbox } from '../attachment-lightbox/open';
  import {
    dismissStagedAttachment,
    registerTraySession,
    stagedAttachmentsForSession,
    type StagedTerminalAttachment,
  } from '../terminal-attachments/store.svelte';
  import { activeTerminalFootStrips } from './strips.svelte';
  import { hostWindow } from '../sessions/env';

  interface FitHost {
    TerminalLayout?: { requestFit(reason: string): void };
  }

  let { sessionId, width = 0 }: { sessionId: string; width?: number } = $props();

  const strips = $derived(activeTerminalFootStrips());
  const attachments = $derived(stagedAttachmentsForSession(sessionId));
  let visibleStrips = $state<Record<string, boolean>>({});
  let lastShown = false;

  const anyStripVisible = $derived(strips.some((s) => visibleStrips[s.id] === true));
  const trayVisible = $derived(attachments.length > 0 || anyStripVisible);

  $effect(() => {
    const id = sessionId;
    if (!id) return;
    return registerTraySession(id);
  });

  $effect(() => {
    const shown = trayVisible;
    if (shown === lastShown) return;
    lastShown = shown;
    untrack(() => {
      const win = hostWindow() as FitHost | undefined;
      win?.TerminalLayout?.requestFit('terminal-foot-bar');
    });
  });

  function reportStripVisibility(id: string, visible: boolean): void {
    if (visibleStrips[id] === visible) return;
    visibleStrips = { ...visibleStrips, [id]: visible };
  }

  function openAttachment(evt: MouseEvent, item: StagedTerminalAttachment): void {
    if (!item.fullBlob) return;
    openAttachmentLightbox(item.fullBlob, item.filename || t('toast.attachment.unnamed'), evt.currentTarget as HTMLElement);
  }
</script>

{#if sessionId && (strips.length > 0 || attachments.length > 0)}
  <div class="tf-tray" data-terminal-foot-tray data-session-id={sessionId} data-visible={trayVisible ? '1' : '0'}>
    {#if attachments.length > 0}
      <div class="tf-tray__attachments" role="region" aria-label={t('toast.attachment.tray_label')} data-staged-attachments>
        {#each attachments as item (item.id)}
          {@const displayName = item.filename || t('toast.attachment.unnamed')}
          <div class="tf-tray__chip" data-staged-attachment={item.id}>
            {#if item.fullBlob}
              <Button
                variant="quiet"
                size="bare"
                aria-label={t('toast.attachment.open_full', { name: displayName })}
                title={displayName}
                onclick={(evt: MouseEvent) => openAttachment(evt, item)}
              >
                <span class="tf-tray__chip-inner">
                  {#if item.thumbUrl}
                    <img class="tf-tray__thumb" src={item.thumbUrl} alt={displayName} />
                  {:else}
                    <span class="tf-tray__ext" aria-hidden="true">{item.thumbLabel}</span>
                  {/if}
                  <span class="tf-tray__name">{displayName}</span>
                </span>
              </Button>
            {:else}
              <span class="tf-tray__chip-inner" title={displayName}>
                <span class="tf-tray__ext" aria-hidden="true">{item.thumbLabel}</span>
                <span class="tf-tray__name">{displayName}</span>
              </span>
            {/if}
            <IconButton
              size="sm"
              label={t('toast.attachment.remove', { name: displayName })}
              onclick={() => dismissStagedAttachment(item.id)}
            >
              <Icon name="close" size={12} />
            </IconButton>
          </div>
        {/each}
      </div>
    {/if}

    {#each strips as strip (strip.id)}
      {@const StripComponent = strip.component}
      <StripComponent
        {sessionId}
        {width}
        onVisibilityChange={(visible: boolean) => reportStripVisibility(strip.id, visible)}
      />
    {/each}
  </div>
{/if}

<style>
  @layer components {
    .tf-tray {
      position: relative;
      display: flex;
      flex-direction: column;
      min-width: 0;
      font-family: var(--font-mono);
      font-size: var(--oc-fs-label);
    }

    .tf-tray__attachments {
      display: flex;
      align-items: center;
      gap: var(--oc-space-1-5);
      min-height: 38px;
      padding: var(--oc-space-1) var(--oc-space-2);
      overflow-x: auto;
      scrollbar-width: none;
      background: var(--oc-ground-titlerow);
      border-top: var(--oc-border) solid var(--oc-line-rule);
    }

    .tf-tray__chip {
      display: inline-flex;
      align-items: center;
      flex: none;
      gap: var(--oc-space-1);
      padding: var(--oc-space-0-5) var(--oc-space-1);
      border: var(--oc-border) solid var(--oc-line-frame);
      border-radius: var(--oc-radius-sm);
      background: var(--oc-ground-card);
      color: var(--oc-text-primary);
      max-width: 220px;
    }

    .tf-tray__chip-inner {
      display: inline-flex;
      align-items: center;
      gap: var(--oc-space-1-5);
      min-width: 0;
    }

    .tf-tray__thumb {
      display: block;
      flex: none;
      width: 26px;
      height: 26px;
      object-fit: cover;
      border-radius: var(--oc-radius-xs);
      border: var(--oc-border) solid var(--oc-line-rule);
    }

    .tf-tray__ext {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex: none;
      min-width: 26px;
      height: 26px;
      padding-inline: var(--oc-space-1);
      border-radius: var(--oc-radius-xs);
      border: var(--oc-border) solid var(--oc-line-rule);
      background: var(--oc-ground-field);
      color: var(--oc-text-secondary);
      font-size: var(--oc-fs-micro);
      letter-spacing: var(--oc-tracking-micro);
    }

    .tf-tray__name {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      color: var(--oc-text-primary);
      font-size: var(--oc-fs-label);
      max-width: 120px;
    }
  }
</style>
