<script lang="ts">
  import type { Snippet } from 'svelte';
  import { t } from '../../sdk';
  import { Button } from '../../sdk/ui';
  import { huddle, setApproved, approveWithNote, write } from '../huddle.svelte';
  import { askOpenQuestions } from '../task-manager-tick-confirm.svelte';
  import { placeOf } from '../tick-place';
  import type { HuddleItem } from '../huddle-model';
  import { reviewOf } from '../huddle-review';
  import ChatMarkdown from './ChatMarkdown.svelte';
  import HuddleReview from '../HuddleReview.svelte';
  import HuddleThread from '../HuddleThread.svelte';
  import SwarmDecisionKeys from '../SwarmDecisionKeys.svelte';
  import AuthorPath from './AuthorPath.svelte';
  import ChatAskForm from './ChatAskForm.svelte';
  import { formQuestion } from './chat-ask-rows';
  import { skipQuestion, type SwarmQuestion } from './chat-api';
  import { cardVariant, decisionKeys, decisionOf } from './chat-model';

  let { item, card, agentName = '', question = null, head, now = Date.now() }: {
    item: HuddleItem; card: 'done' | 'question' | 'review' | 'info'; agentName?: string; question?: SwarmQuestion | null; head?: Snippet; now?: number;
  } = $props();

  let detailsOpen = $state(false);
  const others = $derived(question?.askers?.slice(1) ?? []);
  const form = $derived(variant === 'ask' ? formQuestion(item) : null);

  const place = placeOf();
  let noting = $state(false);
  let note = $state('');
  let busy = $state(false);
  const review = $derived(reviewOf(item));
  const variant = $derived(cardVariant(item));
  const look = $derived(variant ?? card);
  const decision = $derived(variant === 'closed' ? 'closed' : decisionOf(item));
  const decidable = $derived(!decision && !variant && !decisionKeys(item) && (card === 'done' || card === 'review'));
  let skipFailed = $state('');
  async function skip(): Promise<void> {
    if (busy) return;
    busy = true;
    skipFailed = '';
    if (!(await write(() => skipQuestion(item.id)))) skipFailed = huddle.notice || t('cplug.taskmanager.refused.failed');
    busy = false;
  }
  async function approve(withNote: boolean): Promise<void> {
    if (busy) return;
    busy = true;
    const text = note.trim();
    const done = withNote && text
      ? await approveWithNote(item, text, { onOpenQuestions: (count) => askOpenQuestions(item, count, place, text) })
      : await setApproved(item, true, { onOpenQuestions: (count) => askOpenQuestions(item, count, place) });
    if (done) {
      noting = false;
      note = '';
    }
    busy = false;
  }
</script>

<article class="hdc-card hdc-card--{look}" data-chat-card={look} data-huddle-item={item.id}>
  {@render head?.()}
  {#if variant === 'ask' && question}
    {#if question.task}<p class="hdc-ask-task" data-chat-ask-task><span class="hdc-ask-label">{t('cplug.taskmanager.chat.ask.task')}</span> {question.task}</p>{/if}
    <p class="hdc-ask-summary" data-chat-ask-summary>{question.summary}</p>
    <button type="button" class="hdc-ask-more" aria-expanded={detailsOpen} data-chat-ask-details-toggle
            onclick={() => (detailsOpen = !detailsOpen)}>{t(detailsOpen ? 'cplug.taskmanager.chat.ask.details.hide' : 'cplug.taskmanager.chat.ask.details.show')}</button>
    {#if detailsOpen}
      <div class="hdc-ask-details" data-chat-ask-details>
        <div class="hdc-card-text"><ChatMarkdown source={question.details} /></div>
        {#if others.length}
          <span class="hdc-ask-label">{t('cplug.taskmanager.chat.ask.details.askers')}</span>
          <ul class="hdc-ask-list" data-chat-ask-askers>
            {#each others as asker, i (i)}
              <li><AuthorPath path={asker.author_path?.length ? asker.author_path : [{ kind: 'agent', name: asker.name, agent_id: asker.agent_id }]} {now} /></li>
            {/each}
          </ul>
        {/if}
      </div>
    {/if}
  {:else}
    <header class="hdc-card-head">
      <span class="hdc-card-kind">{t(`cplug.taskmanager.chat.card.${look}`)}</span>
      <h3 class="hdc-card-title">{item.title || item.text}</h3>
    </header>
    {#if item.title && item.text}<div class="hdc-card-text"><ChatMarkdown source={item.text} /></div>{/if}
  {/if}
  {#if review}<HuddleReview block={review} id={item.id} />{/if}
  
  {#if form}<ChatAskForm {item} message={form} />{/if}
  <HuddleThread {item} {agentName} noSend closed skip={form?.id ?? null} />
  <SwarmDecisionKeys {item} />
  {#if variant === 'ask' && !decision}
    <div class="hdc-card-keys" data-chat-ask-skip-row>
      <Button size="sm" disabled={busy} title={t('cplug.taskmanager.chat.ask.skip_title')} data-chat-ask-skip onclick={skip}>{t('cplug.taskmanager.chat.ask.skip')}</Button>
    </div>
    {#if skipFailed}<p class="hdc-ask-refusal" role="status" data-chat-refusal>{skipFailed}</p>{/if}
  {/if}
  {#if decision && !decisionKeys(item)}
    <p class="hdc-card-decision" data-chat-decision={decision}>{t(`cplug.taskmanager.chat.decided.${decision}`)}</p>
  {/if}
  {#if decidable}
    <div class="hdc-card-actions">
      {#if noting}
        <label class="hdc-card-label" for="hdc-note-{item.id}">{t('cplug.taskmanager.chat.note_label')}</label>
        <textarea id="hdc-note-{item.id}" class="oc-field hdc-card-note" rows="2" bind:value={note}
                  placeholder={t('cplug.taskmanager.chat.note_placeholder')}></textarea>
        <div class="hdc-card-keys">
          <button type="button" class="oc-btn oc-btn--sm" onclick={() => (noting = false)}>{t('cplug.taskmanager.chat.note_cancel')}</button>
          <button type="button" class="oc-btn oc-btn--sm oc-btn--confirm" disabled={busy || !note.trim()} onclick={() => approve(true)}>{t('cplug.taskmanager.chat.note_save')}</button>
        </div>
      {:else}
        <div class="hdc-card-keys">
          <button type="button" class="oc-btn oc-btn--sm" disabled={busy} onclick={() => (noting = true)}>{t('cplug.taskmanager.chat.approve_note')}</button>
          <button type="button" class="oc-btn oc-btn--sm oc-btn--confirm" disabled={busy} onclick={() => approve(false)}>{t('cplug.taskmanager.chat.approve')}</button>
        </div>
      {/if}
    </div>
  {/if}
</article>

<style>
  @layer components {
    .hdc-card {
      display: flex;
      flex-direction: column;
      gap: var(--oc-space-2);
      min-width: 0;
      padding: var(--oc-space-2) 0;
      box-shadow: inset 0 1px 0 var(--oc-line-faint);
    }

    .hdc-card--ask { gap: var(--oc-space-3); }

    .hdc-card :global(.hdt-box) {
      max-height: none;
      margin-left: 0;
      padding: 0;
      border: 0;
      background: none;
    }

    .hdc-card :global(.hdt-msg:not(.hdt-msg--asking)) {
      border-color: var(--oc-line-faint);
      background: none;
    }

    .hdc-card :global(.hdt-msg--asking) {
      max-width: none;
      border: 0;
      border-radius: 0;
      background: none;
      padding: var(--oc-space-2) 0 0;
      box-shadow: inset 0 1px 0 var(--oc-line-faint);
    }

    .hdc-card :global(.hdt-msg--joe) {
      background: var(--oc-ground-raised);
      box-shadow: none;
    }

    .hdc-card :global(.hdt-msg--claude .hdt-name),
    .hdc-card :global(.hdt-msg--claude .hdt-mark) {
      color: var(--oc-text-muted);
    }

    .hdc-card-head {
      display: flex;
      align-items: baseline;
      gap: var(--oc-space-2);
      min-width: 0;
    }

    .hdc-card-kind {
      flex: none;
      color: var(--oc-orange);
      font-size: var(--oc-fs-micro);
      letter-spacing: 0.1em;
      text-transform: uppercase;
    }

    .hdc-card-title {
      margin: 0;
      min-width: 0;
      color: var(--oc-text-primary);
      font-size: var(--oc-fs-label);
      font-weight: normal;
      overflow-wrap: anywhere;
    }

    .hdc-card-text {
      margin: 0;
      color: var(--oc-text-secondary);
      font-size: var(--oc-fs-label);
      overflow-wrap: anywhere;
    }

    .hdc-ask-task {
      margin: 0;
      color: var(--oc-text-secondary);
      font-size: var(--oc-fs-label);
      overflow-wrap: anywhere;
    }

    .hdc-ask-label {
      color: var(--oc-text-muted);
      font-size: var(--oc-fs-micro);
      letter-spacing: 0.1em;
      text-transform: uppercase;
    }

    .hdc-ask-summary {
      margin: 0;
      color: var(--oc-text-primary);
      font-size: var(--oc-fs-label);
      overflow-wrap: anywhere;
    }

    .hdc-ask-more {
      align-self: flex-start;
      padding: 0 var(--oc-space-0-5);
      border: 1px solid transparent;
      border-radius: var(--oc-radius-sm, 2px);
      background: none;
      color: var(--oc-text-muted);
      font-family: var(--font-mono);
      font-size: var(--oc-fs-micro);
      letter-spacing: 0.06em;
      text-decoration: underline dotted;
      text-underline-offset: 3px;
      cursor: pointer;
    }

    .hdc-ask-more:hover { color: var(--oc-text-primary); }

    .hdc-ask-details {
      display: flex;
      flex-direction: column;
      gap: var(--oc-space-1-5);
      padding-top: var(--oc-space-2);
      box-shadow: inset 0 1px 0 var(--oc-line-faint);
    }

    .hdc-ask-list {
      display: flex;
      flex-direction: column;
      gap: var(--oc-space-1);
      margin: 0;
      padding: 0;
      list-style: none;
      color: var(--oc-text-secondary);
      font-size: var(--oc-fs-micro);
      overflow-wrap: anywhere;
    }

    .hdc-card-decision {
      margin: 0;
      padding-top: var(--oc-space-2);
      color: var(--oc-green-dim);
      font-size: var(--oc-fs-micro);
      letter-spacing: 0.1em;
      text-transform: uppercase;
      box-shadow: inset 0 1px 0 var(--oc-line-faint);
    }

    .hdc-card--closed .hdc-card-decision { color: var(--oc-text-muted); }

    .hdc-card-actions {
      display: flex;
      flex-direction: column;
      gap: var(--oc-space-2);
      padding-top: var(--oc-space-2);
      box-shadow: inset 0 1px 0 var(--oc-line-faint);
    }

    .hdc-card-label {
      color: var(--oc-orange);
      font-size: var(--oc-fs-micro);
      letter-spacing: 0.1em;
      text-transform: uppercase;
    }

    .hdc-card-note {
      resize: vertical;
      min-height: 40px;
    }

    .hdc-card-keys {
      display: flex;
      justify-content: flex-end;
      gap: var(--oc-space-2);
    }

    .hdc-ask-refusal {
      margin: 0;
      color: var(--oc-coral);
      font-size: var(--oc-fs-micro);
    }
  }
</style>
