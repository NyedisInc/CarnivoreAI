<script lang="ts">
  import { onMount } from 'svelte';
  import {
    authFetchBlob,
    buildReviewMediaUrl,
    copyToClipboard,
    openNotifyMedia,
    openPathMenu,
    stampLabel,
    t,
  } from '../sdk';
  import { Button, Icon, ModalShell } from '../sdk/ui';
  import { formatBytes, isHtmlPreviewFile, type ReviewDrop } from './review-items-model';
  import {
    ackReviewDrop,
    downloadReviewMedia,
    ensureDropPreview,
    reviewItemsState,
  } from './review-items-store.svelte';
  import './review-widget.css';

  let { drop, close }: { drop: ReviewDrop; close: (value: 'acked' | null) => void } = $props();

  let busy = $state(false);
  let copied = $state(false);
  let downloading = $state(false);
  let htmlDoc = $state<string | null>(null);
  let htmlLoading = $state(false);
  let htmlFailed = $state(false);

  const preview = $derived(reviewItemsState.previews[drop.id] ?? null);
  const liveDrop = $derived(reviewItemsState.drops.find((d) => d.id === drop.id) ?? drop);
  const when = $derived(liveDrop.createdAt ? stampLabel(liveDrop.createdAt) : '');
  const isHtmlFile = $derived(isHtmlPreviewFile(preview));
  const modalTitle = $derived(
    (isHtmlFile && preview?.fileName)
      || (liveDrop.title && liveDrop.title.toLowerCase() !== t('cplug.reviewboard.modal.title').toLowerCase() ? liveDrop.title : '')
      || liveDrop.agentLabel
      || t('cplug.reviewboard.modal.title'),
  );

  onMount(() => {
    void ensureDropPreview(drop.id);
  });

  $effect(() => {
    const mediaId = isHtmlFile ? preview?.mediaId : null;
    if (!mediaId) {
      htmlDoc = null;
      htmlFailed = false;
      return;
    }
    let cancelled = false;
    htmlLoading = true;
    htmlFailed = false;
    void authFetchBlob(`/notifications/media/${mediaId}`)
      .then((blob) => blob.text())
      .then((text) => {
        if (!cancelled) htmlDoc = text;
      })
      .catch(() => {
        if (!cancelled) htmlFailed = true;
      })
      .finally(() => {
        if (!cancelled) htmlLoading = false;
      });
    return () => {
      cancelled = true;
    };
  });

  async function markReviewed(): Promise<void> {
    if (busy || liveDrop.acknowledged) return;
    busy = true;
    try {
      const ok = await ackReviewDrop(liveDrop.id, liveDrop.sessionId);
      if (ok) close('acked');
    } finally {
      busy = false;
    }
  }

  async function openFullMedia(evt: MouseEvent): Promise<void> {
    if (!preview?.mediaId) return;
    await openNotifyMedia({
      toastId: liveDrop.id,
      mediaId: preview.mediaId,
      fullscreen: true,
      returnFocus: evt.currentTarget as HTMLElement,
    });
  }

  const mediaShareUrl = $derived(
    preview?.mediaId && (preview.kind === 'image' || preview.kind === 'video')
      ? buildReviewMediaUrl({
          remoteOrigin: preview.remoteOrigin,
          toastId: liveDrop.id,
          mediaId: preview.mediaId,
          fullscreen: true,
        })
      : null,
  );

  async function copyMediaLink(): Promise<void> {
    if (!mediaShareUrl) return;
    const ok = await copyToClipboard(mediaShareUrl);
    if (ok) copied = true;
  }

  function handleOpenIn(evt: MouseEvent): void {
    if (!preview?.sourcePath) return;
    openPathMenu(
      { sessionId: liveDrop.sessionId, path: preview.sourcePath, kind: 'file' },
      evt.currentTarget as Element,
    );
  }

  async function downloadFile(): Promise<void> {
    if (!preview?.mediaId || downloading) return;
    downloading = true;
    try {
      await downloadReviewMedia(preview.mediaId, preview.fileName);
    } finally {
      downloading = false;
    }
  }

  async function copyUrl(): Promise<void> {
    if (!preview?.url) return;
    const ok = await copyToClipboard(preview.url);
    if (ok) copied = true;
  }
</script>

<ModalShell
  look="titlerow"
  width={isHtmlFile ? 'min(92vw, 1100px)' : undefined}
  title={modalTitle}
  dismissable={!busy}
  onCancel={() => close(null)}
  data-review-item-modal={liveDrop.id}
>
  <div class="rb-modal-body">
    {#if liveDrop.agentLabel || when}
      <div class="rb-modal-meta">
        {#if liveDrop.agentLabel}
          <span data-review-modal-agent>{liveDrop.agentLabel}</span>
        {/if}
        {#if when}
          <span>{when}</span>
        {/if}
      </div>
    {/if}

    {#if liveDrop.body}
      <p class="rb-modal-text" data-review-modal-body>{liveDrop.body}</p>
    {/if}

    {#if preview}
      {#if (preview.kind === 'image' || preview.kind === 'video') && preview.mediaId}
        <div class="rb-modal-preview" data-review-modal-media={preview.kind}>
          {#if preview.thumbUrl}
            <Button
              variant="row"
              aria-label={t(preview.kind === 'video' ? 'cplug.reviewboard.modal.play_video' : 'cplug.reviewboard.modal.open_full')}
              onclick={openFullMedia}
              data-review-modal-thumb
            >
              <img class="rb-modal-img" src={preview.thumbUrl} alt={liveDrop.body || liveDrop.title || t('cplug.reviewboard.modal.preview_alt')} />
            </Button>
          {:else}
            <Icon name={preview.kind === 'video' ? 'cap-video' : 'image'} size={28} />
          {/if}
          <div class="rb-modal-actions">
            <Button variant="secondary" size="sm" onclick={openFullMedia} data-review-modal-open-media>
              <Icon name="expand" size={13} />
              {t('cplug.reviewboard.modal.full_screen')}
            </Button>
            {#if mediaShareUrl}
              <Button variant="secondary" size="sm" onclick={() => void copyMediaLink()} data-review-modal-copy-media-link>
                <Icon name="link" size={13} />
                {t(copied ? 'cplug.reviewboard.modal.copied' : 'cplug.reviewboard.modal.copy_link')}
              </Button>
            {/if}
            {#if preview.sourcePath}
              <Button variant="secondary" size="sm" onclick={handleOpenIn} data-review-modal-open-in>
                <Icon name="files" size={13} />
                {t('cplug.reviewboard.widget.open_in')}
              </Button>
            {/if}
            <Button variant="secondary" size="sm" disabled={downloading} onclick={downloadFile} data-review-modal-download>
              <Icon name="save" size={13} />
              {t('cplug.reviewboard.widget.download')}
            </Button>
          </div>
        </div>
      {:else if preview.kind === 'link' && preview.url}
        <div class="rb-modal-attach" data-review-modal-link>
          {#if preview.linkTitle}
            <strong>{preview.linkTitle}</strong>
          {/if}
          <a class="rb-modal-link" href={preview.url} target="_blank" rel="noopener noreferrer">{preview.url}</a>
          {#if preview.mixedScript}
            <p class="rb-modal-warn">{t('cplug.reviewboard.modal.mixed_script')}</p>
          {/if}
          <div class="rb-modal-actions">
            <Button variant="secondary" size="sm" onclick={copyUrl} data-review-modal-copy>
              <Icon name="copy" size={13} />
              {t(copied ? 'cplug.reviewboard.modal.copied' : 'cplug.reviewboard.modal.copy_link')}
            </Button>
          </div>
        </div>
      {:else if isHtmlFile && preview.mediaId}
        <div class="rb-modal-html" data-review-modal-html={liveDrop.id}>
          {#if htmlLoading}
            <p class="rb-w-empty" role="status">{t('cplug.reviewboard.widget.loading')}</p>
          {:else if htmlFailed}
            <p class="rb-modal-warn">{t('cplug.reviewboard.modal.file_failed')}</p>
          {:else if htmlDoc !== null}
            <iframe
              class="rb-modal-frame"
              sandbox="allow-scripts"
              srcdoc={htmlDoc}
              title={preview.fileName || t('cplug.reviewboard.modal.title')}
              data-review-html-frame={liveDrop.id}
            ></iframe>
          {/if}
          <div class="rb-modal-actions">
            {#if preview.sourcePath}
              <Button variant="secondary" size="sm" onclick={handleOpenIn} data-review-modal-open-in>
                <Icon name="files" size={13} />
                {t('cplug.reviewboard.widget.open_in')}
              </Button>
            {/if}
            <Button variant="secondary" size="sm" disabled={downloading} onclick={downloadFile} data-review-modal-download>
              <Icon name="save" size={13} />
              {t('cplug.reviewboard.widget.download')}
            </Button>
          </div>
        </div>
      {:else if preview.kind === 'file' && preview.mediaId}
        <div class="rb-modal-attach" data-review-modal-file>
          <span>{preview.fileName || t('cplug.reviewboard.modal.unnamed_file')}</span>
          {#if preview.mime || preview.bytes}
            <span class="rb-w-row-meta">
              {#if preview.mime}<span>{preview.mime}</span>{/if}
              {#if preview.bytes}<span>{formatBytes(preview.bytes)}</span>{/if}
            </span>
          {/if}
          <div class="rb-modal-actions">
            {#if preview.sourcePath}
              <Button variant="secondary" size="sm" onclick={handleOpenIn} data-review-modal-open-in>
                <Icon name="files" size={13} />
                {t('cplug.reviewboard.widget.open_in')}
              </Button>
            {/if}
            <Button variant="secondary" size="sm" disabled={downloading} onclick={downloadFile} data-review-modal-download>
              <Icon name="save" size={13} />
              {t('cplug.reviewboard.widget.download')}
            </Button>
          </div>
        </div>
      {/if}
    {/if}
  </div>

  {#snippet footer()}
    <div class="rb-modal-foot">
      <Button variant="secondary" size="sm" disabled={busy} onclick={() => close(null)} data-review-modal-close>
        {t('cplug.reviewboard.action.close')}
      </Button>
      {#if !liveDrop.acknowledged}
        <Button variant="confirm" size="sm" disabled={busy} onclick={markReviewed} data-review-modal-ack>
          <Icon name="check" size={14} />
          {t('cplug.reviewboard.widget.dismiss')}
        </Button>
      {/if}
    </div>
  {/snippet}
</ModalShell>
