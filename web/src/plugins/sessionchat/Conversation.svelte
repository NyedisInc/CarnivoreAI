<script lang="ts">
  /* cannot be read */
  import { tick, untrack } from 'svelte';
  import { Button } from '../sdk/ui';
  import { openSession, sessionRow, startApprovals, t, terminalAvailable, waitingItems } from '../sdk';
  import Line from './Line.svelte';
  import WorkArea from './WorkArea.svelte';
  import Message from './Message.svelte';
  import WaitCard from './WaitCard.svelte';
  import { itemFor, pendingTool, waitKind } from './wait-card';
  import { buildConversation } from './model';
  import { atBottom, centerTop, EXACT_BOTTOM, followAfterScroll, Hand, holdLine, isOwnScroll, nearTop, type Metrics } from './scroll';
  import { INDEXING_RECHECK_MS } from './store-parts';
  import type { ChatLevel } from './types';
  import type { ChatView } from './chat-view';

  let { store, level, jump = 0, atLatest = $bindable(true), asking = $bindable(false), onTerminal, noteCovers = false, waits = true }: {
    store: ChatView; level: ChatLevel; jump?: number; atLatest?: boolean; asking?: boolean; onTerminal?: () => void; noteCovers?: boolean; waits?: boolean;
  } = $props();

  startApprovals();
  const row = $derived(sessionRow(store.session));
  const waitItem = $derived(waits ? itemFor(waitingItems(), { session: store.session, rowId: row?.session?.id ?? null, tmux: row?.tmux_session ?? null }) : null);
  const waitHow = $derived(waitItem ? waitKind(waitItem) : 'words');
  const card = $derived(waitItem !== null && waitHow !== 'words');
  $effect(() => { asking = card; });
  const terminal = $derived(onTerminal ?? (terminalAvailable() ? () => { void openSession(row?.session?.id ?? store.session, row?.tmux_session ?? '', { gesture: true }); } : undefined));
  const convo = $derived(buildConversation(store.events, store.rows, level, {
    order: store.convOrder, working: store.live === 'working', capped: store.capped, asking: card && waitItem ? pendingTool(waitItem) : null,
  }));
  let log = $state<HTMLDivElement | undefined>();
  let flow = $state<HTMLDivElement | undefined>();
  let following = true;
  let written: number | null = null;
  let prevTop = 0;
  const hand = new Hand();
  let anchor: { el: Element; offset: number } | null = null;
  let resumeAtEnd = false;

  function measure(): Metrics | null {
    return log ? { height: log.scrollHeight, top: log.scrollTop, view: log.clientHeight } : null;
  }

  function setTop(top: number): void {
    if (!log) return;
    log.scrollTop = top;
    written = log.scrollTop;
    prevTop = written;
    hand.clear();
  }

  function toBottom(): void {
    if (log) setTop(log.scrollHeight);
  }

  function offsetOf(el: Element): number {
    return el.getBoundingClientRect().top - (log?.getBoundingClientRect().top ?? 0);
  }

  function captureAnchor(): void {
    anchor = null;
    if (!log || !flow) return;
    const lines = [...flow.children].filter((el) => !el.hasAttribute('data-sc-hint'));
    const shown = lines.find((el) => offsetOf(el) >= 0 && offsetOf(el) < log!.clientHeight)
      ?? lines.find((el) => offsetOf(el) + el.getBoundingClientRect().height > 1);
    if (shown) anchor = { el: shown, offset: offsetOf(shown) };
  }

  function sawInput(): void {
    hand.touch(performance.now());
    requestAnimationFrame(() => hand.drawn(performance.now()));
  }

  function showsEnd(): boolean {
    if (store.capped) return false;
    const m = measure();
    return m !== null && atBottom(m);
  }

  /* the box changed */
  function onResize(): void {
    if (!log) return;
    const height = `${log.clientHeight}px`;
    if (log.style.getPropertyValue('--sc-log-h') !== height) log.style.setProperty('--sc-log-h', height);
    if (following) toBottom();
    else if (anchor?.el.isConnected) {
      const next = holdLine(log.scrollTop, anchor.offset, offsetOf(anchor.el));
      if (Math.abs(next - log.scrollTop) >= 0.5) setTop(next);
    } else captureAnchor();
    if (resumeAtEnd && !following) {
      const m = measure();
      if (m !== null && atBottom(m)) {
        following = true;
        resumeAtEnd = false;
      }
    }
    atLatest = showsEnd();
  }

  function holdPressed(event: MouseEvent): void {
    const pressed = event.target instanceof Element ? event.target.closest('[data-sc-toggle]') : null;
    if (!pressed || !log) return;
    following = false;
    resumeAtEnd = pressed.getAttribute('aria-expanded') === 'true';
    const held = pressed.hasAttribute('data-sc-more') ? pressed.previousElementSibling ?? pressed : pressed;
    anchor = { el: held, offset: offsetOf(held) };
    atLatest = showsEnd();
  }

  async function older(): Promise<void> {
    if (!following) captureAnchor();
    await store.loadOlder();
  }

  let looks = $state(0);
  $effect(() => {
    void looks;
    if (store.indexingPct === null || store.hasOlder || !store.shown) return; // nobody is looking at
    const timer = setTimeout(() => {
      void (store.loadingOlder ? Promise.resolve() : older()).then(() => { looks += 1; });
    }, INDEXING_RECHECK_MS);
    return () => clearTimeout(timer);
  });

  function onScroll(): void {
    const m = measure();
    if (!m) return;
    const own = isOwnScroll(m.top, written);
    written = null;
    const held = !own && hand.scrolled(performance.now());
    following = followAfterScroll(m, prevTop, own, following, held);
    prevTop = m.top;
    if (following && !own && !held && !store.capped && m.height - m.top - m.view > EXACT_BOTTOM) toBottom();
    atLatest = showsEnd();
    if (!own) resumeAtEnd = false;
    if (!own && !following) captureAnchor();
    if (!own && nearTop(m) && (store.hasOlder || store.indexingPct !== null)) void older();
  }

  $effect(() => {
    if (!log || !flow || typeof ResizeObserver === 'undefined') return;
    const watch = new ResizeObserver(onResize);
    watch.observe(flow);
    watch.observe(log);
    const lines = typeof MutationObserver === 'undefined' ? null : new MutationObserver(onResize);
    lines?.observe(flow, { childList: true });
    return () => { watch.disconnect(); lines?.disconnect(); };
  });

  $effect(() => {
    void convo.items.length;
    void store.live;
    void card;
    if (following && !store.capped) void tick().then(() => following && !store.capped && toBottom());
  });

  let wasCapped = false;
  $effect(() => {
    const capped = store.capped;
    untrack(() => {
      if (capped) following = false;
      else if (wasCapped) following = true;
      wasCapped = capped;
      atLatest = showsEnd();
    });
    if (!capped && following) void tick().then(toBottom);
  });

  $effect(() => {
    void store;
    untrack(() => {
      following = true;
      anchor = null;
      written = null;
      wasCapped = store.capped;
      atLatest = showsEnd();
    });
    void tick().then(toBottom);
  });

  $effect(() => {
    if (jump === 0) return;
    untrack(() => { following = true; atLatest = showsEnd(); });
    if (!untrack(() => store.capped)) void tick().then(toBottom);
  });

  function toAnswer(rowId: string): void {
    const at = convo.items.findIndex((one) => one.kind === 'message' && one.row?.id === rowId);
    const reply = convo.items.slice(at + 1).find((one) => one.kind === 'message' && one.side === 'claude');
    const line = reply && log ? log.querySelector(`[data-sc-key="${CSS.escape(reply.key)}"]`) : null;
    if (line && log) log.scrollTop = centerTop(log.scrollTop, offsetOf(line), line.getBoundingClientRect().height, log.clientHeight);
  }
</script>

<!-- svelte-ignore a11y_no_noninteractive_element_interactions : the handlers only note that a hand is on the log; they act on nothing -->
<div class="sc-log" bind:this={log} onscroll={onScroll} onwheel={sawInput} ontouchstart={sawInput} ontouchmove={sawInput} onpointerdown={sawInput} onkeydown={sawInput} onfocusin={sawInput} onpointermove={(e) => { if (e.buttons > 0) sawInput(); }} tabindex="-1" role="log" aria-label={t('cplug.sessionchat.log.label')} aria-live="polite" data-sc-log>
  <div class="sc-flow" bind:this={flow} onclickcapture={holdPressed}>
    {#if store.indexingPct !== null && !store.hasOlder}
      <div class="sc-hint" data-sc-hint="indexing">
        <span>{t('cplug.sessionchat.history.indexing', { pct: store.indexingPct })}</span>
        <Button size="sm" onclick={() => void older()}>{t('cplug.sessionchat.history.check_again')}</Button>
      </div>
    {:else if store.hasOlder}
      <div class="sc-hint" data-sc-hint="older">
        {#if store.loadingOlder}<span>{t('cplug.sessionchat.history.loading')}</span>
        {:else}<Button size="sm" onclick={() => void older()}>{t('cplug.sessionchat.history.older')}</Button>{/if}
      </div>
    {/if}
    {#each convo.items as item (item.key)}
      {#if item.kind === 'message'}<Message {item} {store} onAnswer={toAnswer} />{:else if item.kind === 'tools'}<WorkArea {item} {store} />{:else}<Line {item} />{/if}
    {/each}
    {#if card}
      <WaitCard item={waitItem} kind={waitHow} onTerminal={terminal} />
    {:else if store.live === 'waiting' || waitItem}
      {#if !noteCovers}<WaitCard onTerminal={terminal} />{/if}
    {:else if store.live === 'working'}
      <div class="sc-typ" data-sc-typing role="status"><i></i><i></i><i></i>{t('cplug.sessionchat.state.working')}</div>
    {/if}
  </div>
</div>
