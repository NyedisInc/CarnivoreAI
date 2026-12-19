<script lang="ts">
  /* cannot be read */
  import { Button } from '../../sdk/ui';
  import { NameMemory } from '../name-memory';
  import { t, sessionName as nameOf, sessionRow } from '../../sdk';
  import type { SessionFaceProps } from '../../sdk';
  import ChatScreen from '../ChatScreen.svelte';
  import { OpenState } from '../open-state';
  import { useChatStore } from '../use-chat-store.svelte';
  import { phoneChatLatest, phoneChatLevel } from './level.svelte';
  import { NOTE_HOLD_MS } from './note-hold';

  let { sessionId, keys, onTerminal }: SessionFaceProps = $props();
  const opened = new OpenState();

  const chat = useChatStore(() => sessionId, () => true);
  const store = $derived(chat.store);
  const names = new NameMemory();
  const sessionName = $derived(names.resolve(sessionId, nameOf(sessionId)));
  const computer = $derived(sessionRow(sessionId)?.host_label ?? '');
  let atLatest = $state(true);
  let asking = $state(false);
  $effect(() => {
    phoneChatLatest.away = !atLatest;
    return () => { phoneChatLatest.away = false; };
  });
  let held = $state(false);
  $effect(() => {
    if (asking) { held = true; return undefined; }
    if (!held) return undefined;
    const timer = setTimeout(() => { held = false; }, NOTE_HOLD_MS);
    return () => clearTimeout(timer);
  });
  $effect(() => {
    phoneChatLatest.asking = asking;
    return () => { phoneChatLatest.asking = false; };
  });
  const NOTE: Record<Exclude<SessionFaceProps['keys'], 'on'>, string> = {
    question: 'cplug.sessionchat.phone.keys_question',
    unknown: 'cplug.sessionchat.phone.keys_unknown',
    elsewhere: 'cplug.sessionchat.phone.keys_elsewhere',
  };
</script>

<div class="sc-phone" data-phone-chat-face data-sc-keys={keys} data-sc-level={phoneChatLevel.value}>
  {#if store}<ChatScreen {opened} {store} level={phoneChatLevel.value} jump={phoneChatLatest.jump} bind:atLatest bind:asking {onTerminal} noteCovers={keys === 'question'} {computer} sessionName={sessionName || null} />{/if}
  {#if keys !== 'on' && !held && !asking}
    <div class="sc-keys-note" role="status" data-sc-keys-note={keys}>
      <span>{t(NOTE[keys])}</span>
      <span class="sc-keys-go"><Button onclick={onTerminal} aria-label={t('cplug.sessionchat.phone.open_terminal_label')} data-sc-open-terminal>{t('cplug.sessionchat.phone.open_terminal')}</Button></span>
    </div>
  {/if}
</div>
