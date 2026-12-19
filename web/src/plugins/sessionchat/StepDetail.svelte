<script lang="ts">
  import { t } from '../sdk';
  import { Button } from '../sdk/ui';
  import type { StepEntry } from './steps.svelte';
  import { isLaunched } from './work-facts';
  import type { StepDetail, StepText } from './step-types';

  let { entry, stopped = false, onRetry }: { entry: StepEntry<StepDetail> | undefined; stopped?: boolean; onRetry: () => void } = $props();

  const manyQuestions = (d: StepDetail): boolean => (d.questions?.length ?? 0) > 1;
  const fieldsOf = (d: StepDetail): Array<[string, string]> => Object.entries(d.input).filter(([field]) => !(field === 'questions' && manyQuestions(d)));
  const cutWords = (shown: number, total: number | null): string =>
    total === null ? t('cplug.sessionchat.work.cut_unknown', { shown }) : t('cplug.sessionchat.work.cut', { shown, total });
  const noteKey = (d: StepDetail): string => {
    const state = d.state === 'running' && stopped ? 'interrupted' : d.state;
    return isLaunched(d) ? 'note_launched' : state === 'running' ? 'note_running' : state === 'interrupted' ? 'note_interrupted' : state === 'unknown' ? 'note_unknown' : '';
  };
</script>

{#snippet text(label: string, body: StepText | null, bad: boolean)}
  {#if body !== null}
    <div class="sc-wk-f" data-bad={bad ? '' : undefined}>
      <span class="sc-wk-fl">{label}</span>
      {#if body.text !== ''}<!-- svelte-ignore a11y_no_noninteractive_tabindex (a box that scrolls must take the keyboard to be read) -->
      <pre class="sc-wk-pre" tabindex="0" aria-label={label}>{body.text}</pre>{:else}<span class="sc-wk-quiet">{t('cplug.sessionchat.work.note_empty')}</span>{/if}
      {#if body.truncated}<span class="sc-wk-cut" data-sc-cut>{cutWords(body.text.length, body.chars)}</span>{/if}
    </div>
  {/if}
{/snippet}

<div class="sc-wk-det" data-sc-step-detail>
  {#if entry === undefined || entry.status === 'loading'}
    <span class="sc-wk-quiet" role="status">{t('cplug.sessionchat.work.detail_loading')}</span>
  {:else if entry.status === 'failed'}
    <span class="sc-wk-note" role="status">{t('cplug.sessionchat.work.detail_failed')}<Button size="sm" onclick={onRetry}>{t('cplug.sessionchat.work.retry')}</Button></span>
  {:else if entry.status === 'missing'}
    <span class="sc-wk-quiet" role="status">{t(`cplug.sessionchat.work.gone_${entry.reason}`)}</span>
  {:else}
    {@const d = entry.value}
    {#if manyQuestions(d)}
      {#each d.questions ?? [] as q, at (at)}
        <div class="sc-wk-f" data-sc-question>
          <span class="sc-wk-fl">{q.header ?? at + 1}</span>
          <span>{q.question}</span>
          <span class="sc-wk-quiet" data-sc-answer>{q.answer ?? t('cplug.sessionchat.work.question_unanswered')}</span>
        </div>
      {/each}
    {/if}
    {#each fieldsOf(d) as [field, body] (field)}
      <div class="sc-wk-f"><span class="sc-wk-fl">{field}</span>
        <!-- svelte-ignore a11y_no_noninteractive_tabindex (a box that scrolls must take the keyboard to be read) -->
        <pre class="sc-wk-pre" tabindex="0" aria-label={field}>{body}</pre></div>
    {/each}
    {#if d.input_truncated}<span class="sc-wk-cut" data-sc-cut>{t('cplug.sessionchat.work.input')}: {cutWords(fieldsOf(d).reduce((sum, [, body]) => sum + body.length, 0), d.input_chars)}</span>{/if}
    {@render text(t('cplug.sessionchat.work.result'), d.result, false)}
    {@render text(t('cplug.sessionchat.work.error'), d.error, true)}
    {#if noteKey(d)}<span class="sc-wk-quiet" data-sc-step-note={d.state === 'running' && stopped ? 'interrupted' : d.state}>{t(`cplug.sessionchat.work.${noteKey(d)}`)}</span>{/if}
  {/if}
</div>
