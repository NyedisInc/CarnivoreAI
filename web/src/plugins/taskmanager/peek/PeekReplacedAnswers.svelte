<script lang="ts">
  import { t } from '../../sdk';
  import { Button, State } from '../../sdk/ui';
  import type { PeekItem } from './peek-feed.svelte';
  import { askDraftIds, dropAskDraft, readAskDraft } from '../ask/ask-drafts';
  import { isFormAsk } from '../task-manager-posts';
  import type { AskQuestion } from '../ask/ask-model';
  import { replacedWords } from './replaced-answers';

  let { item, shown }: { item: PeekItem; shown: number | null } = $props();

  let dismissed = $state<number[]>([]);

  interface Replaced { id: number; words: string }

  const replaced = $derived.by<Replaced[]>(() => {
    void dismissed.length;
    const thread = item.thread;
    const current = shown;
    return askDraftIds().flatMap((id) => {
      const message = thread.find((m) => m.id === id);
      const draft = readAskDraft(id);
      if (!message || thread.some((m) => m.answers_to === id) || !draft || id === current || dismissed.includes(id) || !isFormAsk(message)) return [];
      const words = replacedWords((message.form ?? []) as AskQuestion[], draft, t);
      return words ? [{ id, words }] : [];
    });
  });

  function dismiss(id: number): void {
    dropAskDraft(id);
    dismissed = [...dismissed, id];
  }
</script>

{#each replaced as one (one.id)}
  <div class="pra" data-task-manager-peek-replaced={one.id}>
    <State kind="warn" inline title={t('cplug.taskmanager.peek.replaced')} />
    <pre class="pra-words" data-task-manager-peek-replaced-words>{one.words}</pre>
    <Button size="sm" variant="secondary" data-task-manager-peek-replaced-dismiss onclick={() => dismiss(one.id)}>{t('cplug.taskmanager.peek.replaced_dismiss')}</Button>
  </div>
{/each}

<style>
  @layer components {
    .pra {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: var(--oc-space-1-5);
      padding: var(--oc-space-2) 0;
      box-shadow: inset 0 1px 0 var(--oc-line-rule);
    }

    .pra-words {
      margin: 0;
      color: var(--oc-text-secondary);
      font-family: var(--font-mono);
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      user-select: text;
    }
  }
</style>
