<script lang="ts">
  import {
    announceFailure,
    authFetchBlob,
    buildReviewMediaUrl,
    copyToClipboard,
    openNotifyMedia,
    openPathMenu,
    stampLabel,
    t,
  } from '../sdk';
  import { Button, Field, Icon, IconButton } from '../sdk/ui';
  import {
    isHtmlPreviewFile,
    isLongMessage,
    safeInlineFileMime,
    type ReviewDrop,
    type ReviewDropPreview,
    type ReviewMode,
  } from './review-items-model';
  import { ackReviewDrop, downloadReviewMedia, replyReviewDrop } from './review-items-store.svelte';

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

  let showFullText = $state(false);
  let replyOpen = $state(false);
  let replyText = $state('');
  let sending = $state(false);
  let acking = $state(false);
  let opening = $state(false);
  let downloading = $state(false);
  let linkCopied = $state(false);
  let statusError = $state<string | null>(null);

  const kind = $derived(preview?.kind ?? 'notice');
  const isMedia = $derived((kind === 'image' || kind === 'video') && Boolean(preview?.mediaId));
  const isHtmlFile = $derived(isHtmlPreviewFile(preview));
  const inlineMime = $derived(safeInlineFileMime(preview));
  const message = $derived.by(() => {
    const body = drop.body.trim();
    const title = drop.title.trim();
    if (body) return body;
    if (title && title.toLowerCase() !== t('cplug.reviewboard.modal.title').toLowerCase()) return title;
    if (preview?.caption?.trim()) return preview.caption.trim();
    if (preview?.linkTitle?.trim()) return preview.linkTitle.trim();
    return title || t('cplug.reviewboard.modal.title');
  });
  const canExpandText = $derived(isLongMessage(message));
  const showTop = $derived((mode === 'all' && Boolean(drop.agentLabel)) || Boolean(drop.createdAt));

  const mediaShareUrl = $derived(
    isMedia && preview?.mediaId
      ? buildReviewMediaUrl({
          remoteOrigin: preview.remoteOrigin,
          toastId: drop.id,
          mediaId: preview.mediaId,
          fullscreen: true,
        })
      : null,
  );

  async function openLightbox(evt: MouseEvent, fullscreen = false): Promise<void> {
    if (!preview?.mediaId) {
      onOpenModal(drop);
      return;
    }
    await openNotifyMedia({
      toastId: drop.id,
      mediaId: preview.mediaId,
      fullscreen,
      returnFocus: evt.currentTarget as HTMLElement,
    });
  }

  async function handleCopyMediaLink(): Promise<void> {
    if (!mediaShareUrl) return;
    const ok = await copyToClipboard(mediaShareUrl);
    if (ok) {
      linkCopied = true;
      setTimeout(() => { linkCopied = false; }, 2000);
    }
  }

  function openLink(): void {
    if (!preview?.url) return;
    window.open(preview.url, '_blank', 'noopener,noreferrer');
  }

  function handleOpenIn(evt: MouseEvent): void {
    if (!preview?.sourcePath) return;
    openPathMenu(
      { sessionId: drop.sessionId, path: preview.sourcePath, kind: 'file' },
      evt.currentTarget as Element,
    );
  }

  async function handleDownload(): Promise<void> {
    if (!preview?.mediaId || downloading) return;
    downloading = true;
    try {
      await downloadReviewMedia(preview.mediaId, preview.fileName);
    } finally {
      downloading = false;
    }
  }

  async function openOrDownloadFile(): Promise<void> {
    if (!preview?.mediaId || opening) return;
    if (isHtmlFile) {
      onOpenModal(drop);
      return;
    }
    if (!inlineMime) {
      await handleDownload();
      return;
    }
    opening = true;
    try {
      const blob = await authFetchBlob(`/notifications/media/${preview.mediaId}`);
      const url = URL.createObjectURL(new Blob([blob], { type: inlineMime }));
      window.open(url, '_blank', 'noopener');
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (err) {
      console.warn('reviewboard: open file failed', { error: err instanceof Error ? err.message : String(err) });
      announceFailure(t('cplug.reviewboard.modal.file_failed'));
    } finally {
      opening = false;
    }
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
        replyOpen = false;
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
</script>

<article class="rb-entry" data-review-drop={drop.id} data-review-kind={kind} data-session-id={drop.sessionId}>
  {#if isMedia}
    <div class="rb-entry-media-wrap">
      <Button
        variant="row"
        aria-label={t(kind === 'video' ? 'cplug.reviewboard.widget.play_thumb' : 'cplug.reviewboard.widget.open_thumb', { title: message })}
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
        </span>
      </Button>
    </div>
  {/if}

  <div class="rb-entry-content">
    {#if showTop}
      <div class="rb-entry-top">
        {#if mode === 'all' && drop.agentLabel}
          <span class="rb-entry-agent" data-review-row-agent>{drop.agentLabel}</span>
        {/if}
        {#if drop.createdAt}
          <span class="rb-entry-time">{stampLabel(drop.createdAt)}</span>
        {/if}
      </div>
    {/if}

    <p
      class="rb-entry-msg"
      class:rb-entry-msg--clamped={canExpandText && !showFullText}
      data-review-message={drop.id}
    >{message}</p>

    {#if canExpandText}
      <div class="rb-entry-more">
        <Button
          variant="quiet"
          size="sm"
          onclick={() => (showFullText = !showFullText)}
          data-review-more={drop.id}
        >
          {t(showFullText ? 'cplug.reviewboard.widget.show_less' : 'cplug.reviewboard.widget.show_more')}
        </Button>
      </div>
    {/if}

    {#if kind === 'link' && preview?.mixedScript}
      <p class="rb-modal-warn">{t('cplug.reviewboard.modal.mixed_script')}</p>
    {/if}

    <div class="rb-entry-actions">
      {#if isMedia}
        <Button
          variant="secondary"
          size="sm"
          onclick={(evt: MouseEvent) => void openLightbox(evt, true)}
          data-review-drop-fullscreen={drop.id}
        >
          <Icon name="expand" size={12} />
          {t('cplug.reviewboard.modal.full_screen')}
        </Button>
      {/if}
      {#if mediaShareUrl}
        <IconButton
          label={t(linkCopied ? 'cplug.reviewboard.modal.copied' : 'cplug.reviewboard.modal.copy_link')}
          onclick={() => void handleCopyMediaLink()}
          data-review-drop-copy-link={drop.id}
        >
          <Icon name={linkCopied ? 'check' : 'link'} size={13} />
        </IconButton>
      {/if}
      {#if kind === 'link' && preview?.url}
        <Button
          variant="secondary"
          size="sm"
          onclick={openLink}
          data-review-drop-open={drop.id}
        >
          <Icon name="external" size={12} />
          {t('cplug.reviewboard.widget.open')}
        </Button>
      {:else if kind === 'file' && preview?.mediaId && (isHtmlFile || inlineMime)}
        <Button
          variant="secondary"
          size="sm"
          disabled={opening}
          onclick={() => void openOrDownloadFile()}
          data-review-drop-open={drop.id}
        >
          <Icon name="external" size={12} />
          {t('cplug.reviewboard.widget.open')}
        </Button>
      {/if}

      {#if preview?.sourcePath}
        <Button
          variant="secondary"
          size="sm"
          onclick={handleOpenIn}
          data-review-drop-open-in={drop.id}
        >
          <Icon name="files" size={12} />
          {t('cplug.reviewboard.widget.open_in')}
        </Button>
      {/if}

      {#if preview?.mediaId}
        <IconButton
          label={t('cplug.reviewboard.widget.download')}
          disabled={downloading}
          onclick={() => void handleDownload()}
          data-review-drop-download={drop.id}
        >
          <Icon name="save" size={13} />
        </IconButton>
      {/if}

      <Button
        variant="secondary"
        size="sm"
        aria-expanded={replyOpen}
        disabled={sending || acking}
        onclick={() => { replyOpen = !replyOpen; statusError = null; }}
        data-review-reply-toggle={drop.id}
      >
        <Icon name="chat" size={12} />
        {t('cplug.reviewboard.widget.reply')}
      </Button>

      <div class="rb-entry-dismiss">
        <Button
          variant="confirm"
          size="sm"
          disabled={acking || sending}
          onclick={() => void handleAck()}
          data-review-drop-ack={drop.id}
        >
          <Icon name="check" size={12} />
          {t('cplug.reviewboard.widget.dismiss')}
        </Button>
      </div>
    </div>

    {#if replyOpen}
      <div class="rb-entry-reply" data-review-reply-box={drop.id}>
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

        {#if statusError}
          <p class="rb-entry-err" role="status" data-review-reply-err={drop.id}>{statusError}</p>
        {/if}
      </div>
    {/if}
  </div>
</article>
