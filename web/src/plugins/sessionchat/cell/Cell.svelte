<script lang="ts" module>
  import { defineWidget } from '../../sdk/widgets';

  const isLevel = (value: unknown): value is 'talk' | 'work' => value === 'talk' || value === 'work';

  export const SESSION_CHAT_WIDGET = defineWidget({
    id: 'core.sessionchat',
    scope: 'session',
    actions: [
      { id: 'level:talk', labelKey: 'cplug.sessionchat.action.level_talk', kind: 'choice', group: 'level' },
      { id: 'level:work', labelKey: 'cplug.sessionchat.action.level_work', kind: 'choice', group: 'level' },
      { id: 'jump-latest', labelKey: 'cplug.sessionchat.action.jump_latest', group: 'go' },
    ],
    state: { level: { home: 'device', default: 'work' as 'talk' | 'work', valid: isLevel } },
  });
</script>

<script lang="ts">
  import { Button, Segmented, type SegmentedOption } from '../../sdk/ui';
  import { NameMemory } from '../name-memory';
  import { cplugRow, t, sessionName as nameOf, sessionRow } from '../../sdk';
  import { WidgetShell, useWidget, type CellProps } from '../../sdk/widgets';
  import ChatScreen from '../ChatScreen.svelte';
  import { OpenState } from '../open-state';
  import { useChatStore } from '../use-chat-store.svelte';

  let props: CellProps = $props();
  const opened = new OpenState();

  const widget = useWidget(SESSION_CHAT_WIDGET, () => props, () => ({
    'level:talk': { on: level === 'talk', run: () => { widget.state.level = 'talk'; } },
    'level:work': { on: level === 'work', run: () => { widget.state.level = 'work'; } },
    'jump-latest': { run: () => { jump += 1; }, blocked: atLatest ? t('cplug.sessionchat.latest') : '' },
  }));
  const level: 'talk' | 'work' = $derived(widget.state.level);
  const sessionId = $derived(widget.sessionId);
  let jump: number = $state(0);
  let atLatest: boolean = $state(true);
  let asking: boolean = $state(false);
  const featureOff = $derived(cplugRow('sessionchat')?.enabled === false);
  const chat = useChatStore(() => (featureOff ? '' : sessionId), () => widget.visible === 'shown');
  const store = $derived(chat.store);

  const computer = $derived(sessionId ? (sessionRow(sessionId)?.host_label ?? '') : '');
  const names = new NameMemory();
  const sessionName = $derived(names.resolve(sessionId, nameOf(sessionId)));

  $effect(() => {
    const frame = widget.frame;
    if (!frame || !frame.drawn) return;
    frame.status = titleMark;
    return () => {
      if (frame.status === titleMark) frame.status = null;
    };
  });
  const options: SegmentedOption[] = $derived([
    { value: 'talk', label: t('cplug.sessionchat.level.talk') },
    { value: 'work', label: t('cplug.sessionchat.level.work') },
  ]);
</script>

{#snippet levelSwitch()}
  <Segmented quiet label={t('cplug.sessionchat.level.label')} {options} value={level}
             onchange={(next) => { widget.state.level = next === 'talk' ? 'talk' : 'work'; }} />
{/snippet}

{#snippet titleMark()}
  <span class="sc-title" data-sc-title>
    <span class="sc-name" data-sc-name>{sessionName}</span>
    <span class="sc-level" data-sc-level>{@render levelSwitch()}</span>
  </span>
{/snippet}

{#snippet controls(place: 'header' | 'body' | 'corner')}
  {#if !atLatest}<Button size="sm" onclick={() => { jump += 1; }}>{asking ? t('cplug.sessionchat.latest_asking') : t('cplug.sessionchat.latest')}</Button>{/if}
  
  {#if place !== 'header' && !widget.frame?.drawn}{@render levelSwitch()}{/if}
{/snippet}

<WidgetShell {widget} status={sessionId && !featureOff ? 'ready' : 'none'} note={featureOff ? t('cplug.sessionchat.state.off') : t('cplug.sessionchat.state.none')} {controls}>
  {#if store}<ChatScreen {opened} {store} {level} {jump} bind:atLatest bind:asking {computer} sessionName={sessionName || null} />{/if}
</WidgetShell>
