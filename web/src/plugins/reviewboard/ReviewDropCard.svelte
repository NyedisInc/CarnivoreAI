<script lang="ts">
  import {
    announceFailure,
    authFetchBlob,
    copyToClipboard,
    downloadBlob,
    openNotifyMedia,
    stampLabel,
    t,
  } from '../sdk';
  import { Button, Field, FoldChevron, Icon, IconButton, Tag, type TagTone } from '../sdk/ui';
  import { formatBytes, type ReviewDrop, type ReviewDropPreview, type ReviewMode } from './review-items-model';
  import { ackReviewDrop, replyReviewDrop } from './review-items-store.svelte';

  let {
    drop,
    preview = null,
    mode,
    onOpenModal,
  }: {
    drop: ReviewDrop;
    preview?: ReviewDropPreview | null;
    mode: ReviewMode;
    onOpenModal: (drop: ReviewDrop) => void;
  } = $props();

  let expanded = $state(false);
  let replyText = $state('');
  let sending = $state(false);
  let acking = $state(false);
  let downloading = $state(false);
  let copied = $state(false);
  let statusError = $state<string | null>(null);

  const kind = $derived(preview?.kind ?? 'notice');
  const isMedia = $derived((kind === 'image' || kind === 'video') && Boolean(preview?.mediaId));
  const summary = $derived(drop.body || drop.title || preview?.caption || t('cplug.reviewboard.modal.title'));
  const fullText = $derived.by(() => {
    const parts: string[] = [];
    if (drop.title && drop.title !== drop.body) parts.push(drop.title);
    if (drop.body) parts.push(drop.body);
    else if (preview?.caption) parts.push(preview.caption);
    return parts.join('\n\n') || summary;
  });

  const kindLabel = $derived.by(() => {
    if (kind === 'image') return t('cplug.reviewboard.widget.kind_image');
    if (kind === 'video') return t('cplug.reviewboard.widget.kind_video');
    if (kind === 'link') return t('cplug.reviewboard.widget.kind_link');
    if (kind === 'file') return t('cplug.reviewboard.widget.kind_file');
    return t('cplug.reviewboard.widget.kind_drop');
  });

  const kindTone = $derived<TagTone>(
    kind === 'image' || kind === 'video' ? 'accent' : kind === 'link' ? 'info' : 'neutral',
  );

  async function openLightbox(evt: MouseEvent): Promise<void> {
    if (!preview?.mediaId) {
      onOpenModal(drop);
      return;
    }
    await openNotifyMedia({
      toastId: drop.id,
      mediaId: preview.mediaId,
      returnFocus: evt.currentTarget as HTMLElement,
    });
  }

  async function handleAck(): Promise<void> {
    if (acking || sending || drop.acknowledged) return;
    acking = true;
    statusError = null;
    try {
      await ackReviewDrop(drop.id, drop.sessionId);
    } finally {
      acking = false;
    }
  }

  async function submitReply(text: string): Promise<void> {
    if (sending || acking) return;
    const trimmed = text.trim();
    if (!trimmed) {
      statusError = t('cplug.reviewboard.widget.reply_empty');
      return;
    }
    sending = true;
    statusError = null;
    try {
      const res = await replyReviewDrop(drop.id, drop.sessionId, trimmed, true);
      if (res.ok) {
        replyText = '';
      } else {
        statusError = res.error ?? t('cplug.reviewboard.widget.reply_failed');
      }
    } finally {
      sending = false;
    }
  }

  function onReplyKey(evt: KeyboardEvent): void {
    if (evt.key === 'Enter' && !evt.shiftKey) {
      evt.preventDefault();
      void submitReply(replyText);
    }
  }

  async function copyLink(): Promise<void> {
    if (!preview?.url) return;
    const ok = await copyToClipboard(preview.url);
    if (ok) copied = true;
  }

  async function downloadAttachment(): Promise<void> {
    if (!preview?.mediaId || downloading) return;
    downloading = true;
    try {
      const blob = await authFetchBlob(`/notifications/media/${preview.mediaId}`);
      downloadBlob(preview.fileName || `review-${drop.id}`, blob);
    } catch (err) {
      console.warn('reviewboard: inline download failed', { error: err instanceof Error ? err.message : String(err) });
      announceFailure(t('cplug.reviewboard.modal.file_failed'));
    } finally {
      downloading = false;
    }
  }
</script>

<article class="rb-entry" data-review-drop={drop.id} data-review-kind={kind} data-expanded={expanded || undefined} data-session-id={drop.sessionId}>
  {#if isMedia}
    <div class="rb-entry-media-wrap">
      <Button
        variant="row"
        aria-label={t(kind === 'video' ? 'cplug.reviewboard.widget.play_thumb' : 'cplug.reviewboard.widget.open_thumb', { title: summary })}
        onclick={openLightbox}
        data-review-thumb={drop.id}
      >
        <span class="rb-entry-media">
          {#if preview?.thumbUrl}
            <img class="rb-entry-img" src={preview.thumbUrl} alt="" />
          {:else if kind === 'video' && preview?.videoUrl}
            <video class="rb-entry-video" src={`${preview.videoUrl}#t=0.1`} preload="metadata" muted playsinline aria-hidden="true"></video>
          {:else}
            <span class="rb-entry-media-fallback" aria-hidden="true">
              <Icon name={kind === 'video' ? 'cap-video' : 'image'} size={24} />
            </span>
          {/if}
          {#if kind === 'video'}
            <span class="rb-entry-play" aria-hidden="true">
              <Icon name="play" size={16} />
            </span>
          {/if}
          <span class="rb-entry-media-pill" aria-hidden="true">{kindLabel}</span>
        </span>
      </Button>
    </div>
  {/if}

  <div class="rb-entry-head">
    <div class="rb-entry-head-main">
      <Button
        variant="row"
        aria-expanded={expanded}
        aria-label={t(expanded ? 'cplug.reviewboard.widget.collapse_item' : 'cplug.reviewboard.widget.expand_item', { title: summary })}
        onclick={() => (expanded = !expanded)}
        data-review-card-toggle={drop.id}
      >
        <span class="rb-entry-head-inner">
          <FoldChevron />
          <span class="rb-entry-summary">{summary}</span>
        </span>
      </Button>
    </div>
    <div class="rb-entry-head-actions">
      <IconButton
        label={t('cplug.reviewboard.widget.open_drop', { title: summary })}
        onclick={() => onOpenModal(drop)}
        data-review-drop-open={drop.id}
      >
        <Icon name="external" size={13} />
      </IconButton>
      <IconButton
        label={t('cplug.reviewboard.widget.mark_reviewed')}
        disabled={acking || sending}
        onclick={() => void handleAck()}
        data-review-drop-ack={drop.id}
      >
        <Icon name="check" size={14} />
      </IconButton>
    </div>
  </div>

  <div class="rb-entry-meta">
    <Tag tone={kindTone}>{kindLabel}</Tag>
    {#if mode === 'all' && drop.agentLabel}
      <span class="rb-entry-meta-text" data-review-row-agent>{drop.agentLabel}</span>
    {/if}
    {#if preview?.host}
      <span class="rb-entry-meta-text">{preview.host}</span>
    {:else if preview?.fileName}
      <span class="rb-entry-meta-text">{preview.fileName}</span>
    {/if}
    {#if drop.createdAt}
      <span class="rb-entry-meta-time">{stampLabel(drop.createdAt)}</span>
    {/if}
  </div>

  {#if expanded}
    <div class="rb-entry-body" data-review-card-body={drop.id}>
      <div class="rb-entry-textbox" role="region" aria-label={t('cplug.reviewboard.modal.title')} data-review-textbox={drop.id}>
        {fullText}
      </div>

      {#if kind === 'link' && preview?.url}
        <div class="rb-entry-attach" data-review-card-link={drop.id}>
          <a class="rb-modal-link" href={preview.url} target="_blank" rel="noopener noreferrer">{preview.linkTitle || preview.url}</a>
          {#if preview.mixedScript}
            <p class="rb-modal-warn">{t('cplug.reviewboard.modal.mixed_script')}</p>
          {/if}
          <div class="rb-entry-actions">
            <Button variant="secondary" size="sm" onclick={() => void copyLink()}>
              <Icon name="copy" size={12} />
              {t(copied ? 'cplug.reviewboard.modal.copied' : 'cplug.reviewboard.modal.copy_link')}
            </Button>
          </div>
        </div>
      {:else if kind === 'file' && preview?.mediaId}
        <div class="rb-entry-attach" data-review-card-file={drop.id}>
          <span class="rb-entry-meta-text">
            {preview.fileName || t('cplug.reviewboard.modal.unnamed_file')}
            {#if preview.bytes} · {formatBytes(preview.bytes)}{/if}
          </span>
          <div class="rb-entry-actions">
            <Button variant="secondary" size="sm" disabled={downloading} onclick={() => void downloadAttachment()}>
              <Icon name="files" size={12} />
              {t('cplug.reviewboard.modal.download_file')}
            </Button>
          </div>
        </div>
      {/if}

      <div class="rb-entry-reply">
        <div class="rb-entry-reply-row">
          <div class="rb-entry-reply-grow">
            <Field
              block
              aria-label={t('cplug.reviewboard.widget.reply_label')}
              placeholder={t('cplug.reviewboard.widget.reply_placeholder')}
              bind:value={replyText}
              disabled={sending || acking}
              onkeydown={onReplyKey}
              data-review-reply-input={drop.id}
            />
          </div>
          <Button
            variant="confirm"
            size="sm"
            disabled={sending || acking || !replyText.trim()}
            onclick={() => void submitReply(replyText)}
            data-review-reply-send={drop.id}
          >
            {t(sending ? 'cplug.reviewboard.widget.sending' : 'cplug.reviewboard.widget.send_reply')}
          </Button>
        </div>

        <div class="rb-entry-actions">
          <Button
            variant="secondary"
            size="sm"
            disabled={sending || acking}
            onclick={() => void submitReply(t('cplug.reviewboard.widget.approve_text'))}
            data-review-approve={drop.id}
          >
            <Icon name="check" size={12} />
            {t('cplug.reviewboard.widget.approve')}
          </Button>
          <Button
            variant="quiet"
            size="sm"
            disabled={sending || acking}
            onclick={() => void handleAck()}
          >
            {t('cplug.reviewboard.widget.mark_reviewed')}
          </Button>
        </div>

        {#if statusError}
          <p class="rb-entry-err" role="status" data-review-reply-err={drop.id}>{statusError}</p>
        {/if}
      </div>
    </div>
  {/if}
</article>
