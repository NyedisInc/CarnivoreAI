<script lang="ts">
  /* the Task Manager */
  import { downloadBlob, noteBoardViewed, noteFileViewed, openAttachmentLightbox, roundOpener, t } from '../../sdk';
  import { messageTime, type TaskMessage } from './task-bridge';
  import { openArtifactInTab } from '../task-manager-artifact.svelte';
  import { fetchFileBlob } from '../task-manager-files-api';
  import { fetchAttachments, type AttachEntry } from '../viewed/viewed-api';

  let { item, onJump }: { item: { id: number; thread: readonly TaskMessage[] }; onJump: (message: number) => void } = $props();

  let entries = $state<AttachEntry[]>([]);
  let loaded = $state(false);
  let opened = $state<ReadonlySet<string>>(new Set());

  $effect(() => {
    const id = item.id;
    void item.thread.length;
    let current = true;
    fetchAttachments(id).then(
      (answer) => { if (current) { entries = answer.entries; opened = new Set(); loaded = true; } },
      (error: unknown) => { console.warn('task manager large view: could not read the attachments', error); if (current) loaded = true; },
    );
    return () => { current = false; };
  });

  const fresh = (entry: AttachEntry): boolean => !entry.viewed && !opened.has(entry.ref);

  async function open(entry: AttachEntry, button: HTMLElement): Promise<void> {
    opened = new Set([...opened, entry.ref]);
    try {
      if (entry.kind === 'board' && entry.slug && entry.revision) {
        noteBoardViewed(entry.slug, entry.revision);
        await roundOpener()?.({ slug: entry.slug, revision: entry.revision });
      } else if (entry.artifact) {
        await openArtifactInTab(item.id, { id: entry.file_id ?? entry.ref, title: entry.name, description: '', size: 0 });
      } else if (entry.file_id) {
        noteFileViewed(entry.file_id);
        const blob = await fetchFileBlob(item.id, entry.file_id);
        if (entry.image) openAttachmentLightbox(blob, entry.name, button);
        else downloadBlob(entry.name, blob);
      }
    } catch (error) {
      console.warn('task manager large view: could not open an attachment', error);
    }
  }
</script>

<div class="lv-sec" data-task-manager-large-attach>
  {#if loaded && entries.length === 0}<p class="lv-dim">{t('cplug.taskmanager.large.attach.none')}</p>
  {:else}
    <ul class="lv-list">
      {#each entries as entry (`${entry.message_id}:${entry.ref}`)}
        {@const lit = fresh(entry)}
        <li class="la-entry" data-task-manager-attach-entry={entry.ref} data-lit={lit ? '' : undefined}>
          <span class="lv-chip">{t(`cplug.taskmanager.large.attach.${entry.artifact ? 'artifact' : entry.kind}`)}</span>
          <span class="la-name" class:la-name--lit={lit}>{entry.name}</span>
          <span class="la-state" class:la-state--lit={lit}>{t(lit ? 'cplug.taskmanager.large.attach.new' : 'cplug.taskmanager.large.attach.opened')}</span>
          <time class="lv-dim">{messageTime(entry.at)}</time>
          <button type="button" data-btn="row" class="lv-link" data-task-manager-attach-open={entry.ref} onclick={(event) => void open(entry, event.currentTarget)}>
            {t(lit ? 'cplug.taskmanager.large.attach.open' : 'cplug.taskmanager.large.attach.open_again')}
          </button>
          <button type="button" data-btn="row" class="lv-link" onclick={() => onJump(entry.message_id)}>{t('cplug.taskmanager.large.read')}</button>
        </li>
      {/each}
    </ul>
  {/if}
</div>

<style>
  @layer components {
    .la-entry { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--oc-space-1) var(--oc-space-3); }
    .la-name { min-width: 0; color: var(--oc-text-muted); overflow-wrap: anywhere; }
    .la-name--lit { color: var(--oc-text-primary); }
    .la-state { color: var(--oc-text-dim); font-size: var(--oc-fs-micro); }
    .la-state--lit { color: var(--oc-orange); }
  }
</style>
