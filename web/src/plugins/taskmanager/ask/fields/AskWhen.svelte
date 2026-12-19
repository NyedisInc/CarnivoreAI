<script lang="ts">
  import { t } from '../../../sdk';
  import { Field } from '../../../sdk/ui';
  import type { AskQuestion, AskValue } from '../ask-model';
  import { mdPlain } from '../../task-manager-markdown';
  import { isoToLocal, localToIso } from './when-iso';

  let { question, value, past = false, onChange }: { question: AskQuestion; value: AskValue | undefined; past?: boolean; onChange: (patch: AskValue) => void } = $props();
  const local = $derived(isoToLocal(value?.text ?? ''));
</script>

<Field block type="datetime-local" value={local} aria-label={mdPlain(question.prompt)} data-ask-field={question.id}
       oninput={(event) => onChange({ text: localToIso(event.currentTarget.value) })} />
{#if past}<div class="hdq-note hdq-note--error" role="alert" data-ask-when-note={question.id}>{t('cplug.taskmanager.ask.time_past_note')}</div>{/if}
