<script lang="ts">
  /* a refused send keeps the text one message is sent once the session in front of the box waits until it is answered */
  import { Button, Field } from '../sdk/ui';
  import { t } from '../sdk';
  import { draftRefusal } from './composer';
  import { drafts } from './drafts.svelte';
  import type { ChatStore } from './store.svelte';

  let { store, readOnly = null, sessionName = null, asking = false }: { store: ChatStore; readOnly?: 'codex' | null; sessionName?: string | null; asking?: boolean } = $props();

  const STALLED_TEXT_CHARS = 200;

  let refused = $state('');
  let box = $state<HTMLInputElement | HTMLTextAreaElement | null>(null);
  let shownFor = store.session;

  $effect.pre(() => {
    const session = store.session;
    if (session === shownFor) return;
    shownFor = session;
    refused = '';
    if (box && document.activeElement === box) box.blur();
  });

  const text = $derived(drafts.get(store.session));
  const pending = $derived(store.pending);
  const refusal = $derived(draftRefusal(text));
  const hint = $derived(refusal === 'command' ? t('cplug.sessionchat.composer.command') : refused || (pending?.phase === 'stalled' ? pending.message : ''));
  const placeholder = $derived(sessionName ? t('cplug.sessionchat.composer.placeholder_named', { name: sessionName }) : t('cplug.sessionchat.composer.placeholder'));

  function remember(value: string): void {
    drafts.set(store.session, value);
    refused = '';
  }

  async function send(): Promise<void> {
    const target = store;
    if (target.pending || refusal !== null || readOnly) return;
    refused = '';
    const result = await target.send(drafts.get(target.session));
    if (!result.ok && !target.pending && target === store) refused = result.message;
  }

  function onKey(event: KeyboardEvent): void {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (!event.repeat) void send();
  }
</script>

<div class="sc-cmp" data-sc-composer data-sc-readonly={readOnly ?? undefined}>
  <div class="sc-cmp-row">
    {#if readOnly}
      <Field aria-label={t('cplug.sessionchat.composer.label')} multiline rows={1} placeholder={t('cplug.sessionchat.composer.codex')} disabled value="" />
      <Button variant="confirm" disabled>{t('cplug.sessionchat.composer.send')}</Button>
    {:else}
      <Field aria-label={t('cplug.sessionchat.composer.label')} multiline rows={2} {placeholder} bind:element={box}
             bind:value={() => text, remember} onkeydown={onKey} aria-invalid={hint ? 'true' : undefined} data-sc-input />
      <Button variant="confirm" disabled={pending !== undefined || refusal !== null} onclick={() => void send()}>{t('cplug.sessionchat.composer.send')}</Button>
    {/if}
  </div>
  {#if hint}
    <div class="sc-hint sc-hint--bad" role="alert" data-sc-refused>
      <span>{hint}</span>
      {#if pending?.phase === 'stalled' && !refused}
        <Button size="sm" onclick={() => void store.retrySend()}>{t('cplug.sessionchat.composer.retry')}</Button>
        <Button size="sm" onclick={() => store.discardSend()} data-sc-discard>{t('cplug.sessionchat.composer.discard')}</Button>
      {/if}
    </div>
    {#if pending?.phase === 'stalled' && !refused}<div class="sc-hint" data-sc-stalled-text>{t('cplug.sessionchat.composer.stalled_text', { text: pending.text.slice(0, STALLED_TEXT_CHARS) })}</div>
      <div class="sc-hint" data-sc-discard-note>{t('cplug.sessionchat.composer.discard_note')}</div>{/if}
  {:else if pending && !readOnly}<div class="sc-hint" data-sc-sending>{t('cplug.sessionchat.composer.sending')}</div>
  {:else if asking && !readOnly}<div class="sc-hint" data-sc-held-note>{t('cplug.sessionchat.composer.held_by_question')}</div>
  {:else if store.live === 'asleep' && !readOnly}<div class="sc-hint" data-sc-asleep>{t('cplug.sessionchat.composer.asleep')}</div>
  {:else if store.live === 'ended' && !readOnly}<div class="sc-hint" data-sc-ended>{t('cplug.sessionchat.composer.ended')}</div>{/if}
</div>
