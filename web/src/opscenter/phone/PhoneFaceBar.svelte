<script lang="ts">
  import Segmented from '../../lib/base/Segmented.svelte';
  import { t } from '../../lib/i18n/index.svelte';
  import { TERMINAL_FACE } from '../../lib/session-faces/registry.svelte';
  import type { SessionInfo } from '../api';
  import { activeFace, offeredFaces, setPhoneFace } from './session-face.svelte';

  let { row }: { row: SessionInfo | null } = $props();

  const faces = $derived(offeredFaces(row));
  const options = $derived([
    { value: TERMINAL_FACE, label: t('opscenter.phone.face.terminal'), attrs: { 'data-face': TERMINAL_FACE } },
    ...faces.map((face) => ({ value: face.id, label: t(face.labelKey), attrs: { 'data-face': face.id } })),
  ]);
  const shown = $derived(activeFace(row));
  const value = $derived(shown?.id ?? TERMINAL_FACE);
  const Controls = $derived(shown?.controls);
</script>

{#if faces.length > 0}
  <div class="tw:flex tw:min-h-11 tw:min-w-0 tw:items-center tw:justify-between tw:gap-2 tw:border-b tw:border-[var(--oc-line-chrome)] tw:bg-[var(--oc-ground-titlerow)] tw:px-2" data-phone-face-bar>
    <Segmented quiet label={t('opscenter.phone.face.label')} {options} {value} onchange={setPhoneFace} />
    {#if Controls}<span class="tw:flex tw:min-w-0 tw:items-center" data-phone-face-controls><Controls /></span>{/if}
  </div>
{/if}
