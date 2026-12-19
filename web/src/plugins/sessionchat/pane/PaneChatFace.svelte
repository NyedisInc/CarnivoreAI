<script lang="ts">
  import { tick } from 'svelte';
  import type { PaneFaceProps } from '../../sdk';
  import ChatScreen from '../ChatScreen.svelte';
  import './pane-face.css';
  import { NameMemory } from '../name-memory';
  import { OpenState } from '../open-state';
  import { keyboardMayLand, t, sessionName as nameOf, sessionRow, watchOwnerElsewhere } from '../../sdk';
  import { useChatStore } from '../use-chat-store.svelte';
  import PhoneLevelSwitch from '../phone/PhoneLevelSwitch.svelte';
  import { phoneChatLevel, type ChatLatest } from '../phone/level.svelte';

  const FOLLOW_UP_MS = 3000;
  let { sessionId, shown, focusRequest = 0, onTerminal }: PaneFaceProps = $props();
  const opened = new OpenState();
  const chat = useChatStore(() => sessionId, () => shown);
  const store = $derived(chat.store);
  const names = new NameMemory();
  const sessionName = $derived(names.resolve(sessionId, nameOf(sessionId)));
  const computer = $derived(sessionRow(sessionId)?.host_label ?? '');
  let atLatest = $state(true);
  let asking = $state(false);
  const latest = $state<ChatLatest>({ away: false, jump: 0, asking: false });
  $effect(() => { latest.away = !atLatest; });
  $effect(() => { latest.asking = asking; });
  let root = $state<HTMLElement | null>(null);
  $effect(() => { root?.toggleAttribute('inert', !shown); });

  let handled = 0;
  let wanting = $state(false);
  $effect(() => {
    if (focusRequest === handled) return;
    handled = focusRequest;
    wanting = true;
  });
  let taken = $state<HTMLElement | null>(null);
  $effect(() => {
    if (!taken) return;
    const timer = setTimeout(() => { taken = null; }, FOLLOW_UP_MS);
    return () => clearTimeout(timer);
  });
  $effect(() => {
    if ((!wanting && !taken) || !root) return;
    return watchOwnerElsewhere(root, () => { wanting = false; taken = null; });
  });
  $effect(() => {
    if ((!wanting && !taken) || !shown || !root || !store) return;
    const phase = store.phase;
    void tick().then(() => {
      if (taken && !taken.isConnected) { taken = null; wanting = true; }
      if (!wanting) return;
      const box = root?.querySelector<HTMLElement>('textarea');
      if (box && root && keyboardMayLand(root)) { box.focus({ preventScroll: true }); taken = box; }
      if (box || phase !== 'loading') wanting = false;
    });
  });
</script>

<div class="sc-pane" bind:this={root} data-pane-chat-face data-sc-shown={shown} data-sc-level={phoneChatLevel.value}>
  <div class="sc-pane-bar" data-pane-chat-bar><PhoneLevelSwitch {latest} /></div>
  {#if store}<ChatScreen {opened} {store} level={phoneChatLevel.value} jump={latest.jump} bind:atLatest bind:asking {onTerminal} {computer} sessionName={sessionName || null} />{/if}
</div>
