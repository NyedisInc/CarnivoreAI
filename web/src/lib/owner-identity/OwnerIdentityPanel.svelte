
<script lang="ts">
  import { onDestroy } from 'svelte';
  import { Button, Field } from '../base';
  import { t as reactiveT } from '../i18n/index.svelte';
  import type { Translate } from '../sessions/types';
  import '../settings-page/panel-kit/panel-kit.css';
  import { followOwnerIdentity, NAME_MAX, parseAliases, readOwnerIdentity, saveOwnerIdentity } from './owner-identity';

  interface Props {
    t?: Translate;
  }
  const { t = reactiveT }: Props = $props();

  const start = readOwnerIdentity();
  let saved = $state(start);
  let name = $state(start.name);
  let aliasText = $state(start.aliases.join(', '));
  let saving = $state(false);
  let problem = $state('');
  let done = $state(false);
  const aliases = $derived(parseAliases(aliasText));
  const dirty = $derived(name.trim() !== saved.name || aliases.join('\n') !== saved.aliases.join('\n'));

  const stop = followOwnerIdentity((next) => {
    if (!dirty) {
      name = next.name;
      aliasText = next.aliases.join(', ');
    }
    saved = next;
  });
  onDestroy(stop);

  async function save(): Promise<void> {
    if (!dirty || saving) return;
    saving = true;
    done = false;
    const why = await saveOwnerIdentity({ name, aliases });
    saving = false;
    if (why) {
      problem = t('owner_identity.error.save', { reason: why === 'unavailable' ? t('owner_identity.unavailable') : why });
      return;
    }
    problem = '';
    saved = { name: name.trim(), aliases };
    done = true;
  }
</script>

<div class="tm" data-owner-identity="panel">
  <Field
    label={t('owner_identity.name_label')}
    bind:value={name}
    placeholder={t('owner_identity.name_placeholder')}
    help={t('owner_identity.name_help')}
    maxlength={NAME_MAX}
    autocomplete="off"
    spellcheck="false"
    data-owner-identity="name"
  />
  <Field
    label={t('owner_identity.aliases_label')}
    bind:value={aliasText}
    placeholder={t('owner_identity.aliases_placeholder')}
    help={t('owner_identity.aliases_help')}
    autocomplete="off"
    spellcheck="false"
    data-owner-identity="aliases"
  />
  <p class="tm__note" data-owner-identity="note">{t('owner_identity.note')}</p>
  <div class="tm__actions">
    <Button variant="confirm" size="sm" disabled={!dirty || saving} data-owner-identity="save" onclick={() => void save()}>{t('owner_identity.save')}</Button>
  </div>
  {#if saving}<p class="tm__sub" role="status">{t('owner_identity.saving')}</p>{/if}
  {#if done && !dirty}<p class="tm__sub" role="status" data-owner-identity="saved">{t('owner_identity.saved')}</p>{/if}
  {#if problem}<p class="tm__problem" role="alert">{problem}</p>{/if}
</div>
