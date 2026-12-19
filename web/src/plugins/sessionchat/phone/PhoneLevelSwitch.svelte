<script lang="ts">
  import { Button, Segmented, type SegmentedOption } from '../../sdk/ui';
  import { t } from '../../sdk';
  import { phoneChatLatest, phoneChatLevel, setPhoneChatLevel, type ChatLatest } from './level.svelte';

  let { latest = phoneChatLatest }: { latest?: ChatLatest } = $props();

  const options: SegmentedOption[] = $derived([
    { value: 'talk', label: t('cplug.sessionchat.level.talk'), attrs: { 'data-level': 'talk' } },
    { value: 'work', label: t('cplug.sessionchat.level.work'), attrs: { 'data-level': 'work' } },
  ]);
</script>

{#if latest.away}<Button size="sm" data-sc-latest onclick={() => { latest.jump += 1; }}>{latest.asking ? t('cplug.sessionchat.latest_asking') : t('cplug.sessionchat.latest')}</Button>{/if}
<Segmented quiet label={t('cplug.sessionchat.level.label')} {options} value={phoneChatLevel.value} onchange={(next) => setPhoneChatLevel(next === 'talk' ? 'talk' : 'work')} />
