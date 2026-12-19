<script lang="ts">
  import { tick } from 'svelte';
  import { buttonAttrs } from '../../sdk/ui';
  import { titleWhenTruncated } from '../../sdk/ui';
  import { t } from '../../sdk';
  import { Icon } from '../../sdk/ui';
  import TaskManagerMarkdown from '../TaskManagerMarkdown.svelte';
  import TaskManagerFiles from '../TaskManagerFiles.svelte';
  import type { Inspection, Task } from '../task-manager-design/model';
  import { anchorOf, restoreAnchor } from '../task-manager-design/scroll-anchor';
  import { loadThread } from '../huddle.svelte';
  import { unread } from '../task-manager-design/unread';

  let { task, view, onResource, source = -1, detailed = false, newest = false }: { task: Task; view: Inspection; onResource: (id: string) => void; source?: number; detailed?: boolean; newest?: boolean } = $props();

  const NEAR_END_PX = 24;
  let chat: HTMLDivElement | undefined = $state();
  let atEnd = true;

  async function toggleEarlier(): Promise<void> {
    if (hidden > 0 && !view.earlier) await loadThread(task.id);
    const anchor = chat ? anchorOf(chat) : null;
    view.earlier = !view.earlier;
    await tick();
    if (chat && anchor) restoreAnchor(chat, anchor);
  }

  const hidden = $derived(task.hiddenCount ?? 0);
  const boundary = $derived(view.boundary);
  const start = $derived(view.earlier || source >= 0 ? 0 : boundary >= 0 ? boundary : Math.max(0, task.messages.length - 3));

  $effect(() => {
    const id = task.id;
    const located = source;
    void tick().then(() => {
      if (chat) { if (located >= 0) chat.querySelector(`[data-message-index="${located}"]`)?.scrollIntoView({ block: 'nearest' }); else if (!newest || view.scroll > 0) chat.scrollTop = view.scroll; }
    });
    return () => { void id; };
  });

  $effect(() => {
    void task.messages.length;
    if (!newest || source >= 0) return;
    void tick().then(() => {
      if (!chat || !atEnd) return;
      chat.scrollTop = chat.scrollHeight;
      view.scroll = chat.scrollTop;
    });
  });

  function pictureSettled(): void {
    if (!chat || !newest || !atEnd || source >= 0) return;
    chat.scrollTop = chat.scrollHeight;
    view.scroll = chat.scrollTop;
  }

  function onScroll(): void {
    if (!chat) return;
    view.scroll = chat.scrollTop;
    atEnd = chat.scrollHeight - chat.scrollTop - chat.clientHeight <= NEAR_END_PX;
  }
</script>

{#if start > 0 || hidden > 0 || view.earlier}
  <button type="button" class="tn-history-toggle" use:titleWhenTruncated {...buttonAttrs('secondary', 'sm')} data-task-manager-earlier onclick={() => void toggleEarlier()}>
    {view.earlier ? t('opscenter.cell.task_manager_mk2.hide_read') : t('opscenter.cell.task_manager_mk2.show_read', { n: start + hidden })}
  </button>
{/if}
<div class="tn-chat" class:tn-chat--tall={detailed} role="region" aria-label={t('cplug.taskmanager.tm.conversation_for', { title: task.title })} tabindex="0" bind:this={chat} onscroll={onScroll}>
  {#each task.messages as message, index}
    {#if index >= start}
      {#if index === boundary}<div class="tn-newline" data-task-manager-new-line>{t('cplug.taskmanager.tm.new_messages_line')}</div>{/if}
      {#if message.system}
        <div class="tn-status-line" data-message-index={index} data-mk2-status-line>{message.text}<time>{message.time}</time></div>
      {:else if message.event}
        <div class="tn-history-event" data-message-index={index}>{message.text} <time>{message.time}</time></div>
      {:else}
        <article class:owner={message.by === 'you'} class:new={message.by === 'agent' && !message.read} class:located={source === index} class="tn-message" data-message-index={index}>
          <div class="tn-message-top"><strong>{message.by === 'you' ? t('cplug.taskmanager.tm.you') : task.agent}</strong>
            {#if message.by === 'agent'}<span class="tn-subtle">{t('cplug.taskmanager.tm.agent_role')}</span>{/if}
            {#if message.kind === 'question'}<span class="ask"><Icon name="help" size={12} strokeWidth={2} />{t('cplug.taskmanager.tm.question')}</span>{:else if message.comment}<span class="tn-subtle">{t('cplug.taskmanager.tm.comment')}</span>{/if}
            <time>{message.time}</time>
            {#if message.by === 'agent' && !message.read}<span class="tm-new-mark">{t('cplug.taskmanager.tm.new')}</span>{/if}
          </div>
          {#if message.quote}<blockquote>{message.quote}</blockquote>{/if}
          <div class="tn-md"><TaskManagerMarkdown text={message.text} /></div>
          {#each message.sharedIds ?? [] as id}
            {@const resource = task.shared?.find(r => r.id === id)}
            {#if resource?.type === 'image' && resource.shared?.file && newest}<TaskManagerFiles itemId={task.id} files={[resource.shared.file]} large onSettled={pictureSettled} />
            {:else if resource}<button type="button" class="tn-resource" use:titleWhenTruncated {...buttonAttrs('secondary', 'sm')} onclick={() => onResource(id)}><Icon name={resource.type === 'image' ? 'image' : 'docs'} size={12} strokeWidth={2} />{resource.name}</button>{/if}
          {/each}
        </article>
      {/if}
    {/if}
  {/each}
  {#if task.messages.length === 0}<p class="tn-empty">{t('cplug.taskmanager.tm.no_messages')}</p>{/if}
</div>
{#if !unread(task)}<p class="tn-subtle">{t('cplug.taskmanager.tm.caught_up_reading')}</p>{/if}
