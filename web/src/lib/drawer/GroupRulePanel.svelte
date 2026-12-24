
<script lang="ts">
    import { onMount } from 'svelte';
    import Glyph from '../Glyph.svelte';
    import Icon from '../../opscenter/ui/Icon.svelte';
    import Button from '../base/Button.svelte';
    import IconButton from '../base/IconButton.svelte';
    import Field from '../base/Field.svelte';
    import { t } from '../i18n/index.svelte';
    import * as GroupStore from './group-store';
    import { ATTR_RULE_FLAGS, RULE_FLAGS, STATUS_RULE_FLAGS, type GroupRule, type RuleFlag } from './group-rule';
    import { countMatchingInContainer } from './nested-groups';
    import { companySource } from '../sidebar-shell/company-source.svelte';

    type FlagIcon = { kind: 'icon'; name: string } | { kind: 'glyph'; name: string };

    const FLAG_ICON: Record<RuleFlag, FlagIcon> = {
        active: { kind: 'icon', name: 'activity' },
        waiting: { kind: 'icon', name: 'status-question' },
        error: { kind: 'icon', name: 'alert-triangle' },
        unread: { kind: 'glyph', name: 'envelope-filled' },
        idle: { kind: 'icon', name: 'status-idle' },
        running: { kind: 'glyph', name: 'bolt' },
        sleeping: { kind: 'glyph', name: 'sleeping-agent' },
        coffee: { kind: 'glyph', name: 'coffee' },
        sharing: { kind: 'glyph', name: 'telescope' },
        pinned: { kind: 'glyph', name: 'pin' },
        remote: { kind: 'glyph', name: 'globe' },
        swarm: { kind: 'glyph', name: 'users' },
    };

    interface Props {
        groupUuid: string;
        save: (rule: GroupRule) => Promise<boolean>;
    }
    let { groupUuid, save }: Props = $props();

    // svelte-ignore state_referenced_locally
    const start = GroupStore.groupByUuid(groupUuid)?.rule ?? null;
    let flags = $state<RuleFlag[]>(start ? [...start.flags] : []);
    let prefix = $state(start?.prefix ?? '');
    let suffix = $state(start?.suffix ?? '');
    let showKey = $state(false);
    let tick = $state(0);

    const rule = $derived<GroupRule>({ flags, prefix: prefix.trim(), suffix: suffix.trim() });
    const empty = $derived(flags.length === 0 && !rule.prefix && !rule.suffix);
    const activeSummary = $derived(flags.map((f) => t(`sidebar.group.rule.${f}`)).join(' · '));
    const count = $derived.by(() => (tick >= 0 && !empty ? countMatchingInContainer(rule, groupUuid, companySource()) : 0));

    onMount(() => GroupStore.subscribeRows(() => { tick += 1; }));

    function tipFor(flag: RuleFlag): string {
        return `${t(`sidebar.group.rule.${flag}`)} — ${t(`sidebar.group.rule.desc.${flag}`)}`;
    }

    function toggle(flag: RuleFlag): void {
        flags = flags.includes(flag) ? flags.filter((f) => f !== flag) : RULE_FLAGS.filter((f) => f === flag || flags.includes(f));
        void save(rule);
    }

    function clearAll(): void {
        flags = [];
        prefix = '';
        suffix = '';
        void save({ flags: [], prefix: '', suffix: '' });
    }

    function commit(): void {
        void save(rule);
    }
</script>

{#snippet flagGlyph(flag: RuleFlag)}
  {@const spec = FLAG_ICON[flag]}
  {#if spec.kind === 'icon'}
    <Icon name={spec.name} size={14} />
  {:else}
    <Glyph name={spec.name} />
  {/if}
{/snippet}

{#snippet keyGroup(title: string, items: readonly RuleFlag[])}
  <div class="grp-rule__key-group">
    <span class="grp-rule__label">{title}</span>
    <dl class="grp-rule__key-list">
      {#each items as flag (flag)}
        <div class="grp-rule__key-row">
          <dt class="grp-rule__key-term">
            <span class="grp-rule__key-icon" aria-hidden="true">{@render flagGlyph(flag)}</span>
            <span class="grp-rule__key-name">{t(`sidebar.group.rule.${flag}`)}</span>
          </dt>
          <dd class="grp-rule__key-desc">{t(`sidebar.group.rule.desc.${flag}`)}</dd>
        </div>
      {/each}
    </dl>
  </div>
{/snippet}

<div class="grp-rule">
  <div class="grp-rule__section">
    <div class="grp-rule__head">
      <span class="grp-rule__label">{t('sidebar.group.rule.section.status')}</span>
      <Button
        variant="quiet"
        size="sm"
        aria-expanded={showKey}
        aria-controls="grp-rule-key-panel"
        onclick={() => { showKey = !showKey; }}
      >
        <Icon name="help" size={12} />
        <span>{t('sidebar.group.rule.key_btn')}</span>
      </Button>
    </div>
    <div class="grp-rule__icons" role="group" aria-label={t('sidebar.group.rule.section.status')}>
      {#each STATUS_RULE_FLAGS as flag (flag)}
        <IconButton
          label={t(`sidebar.group.rule.${flag}`)}
          tooltip={tipFor(flag)}
          pressed={flags.includes(flag)}
          onclick={() => toggle(flag)}
        >{@render flagGlyph(flag)}</IconButton>
      {/each}
    </div>
  </div>

  <div class="grp-rule__section">
    <span class="grp-rule__label">{t('sidebar.group.rule.section.attributes')}</span>
    <div class="grp-rule__icons" role="group" aria-label={t('sidebar.group.rule.section.attributes')}>
      {#each ATTR_RULE_FLAGS as flag (flag)}
        <IconButton
          label={t(`sidebar.group.rule.${flag}`)}
          tooltip={tipFor(flag)}
          pressed={flags.includes(flag)}
          onclick={() => toggle(flag)}
        >{@render flagGlyph(flag)}</IconButton>
      {/each}
    </div>
  </div>

  {#if showKey}
    <div class="grp-rule__key" id="grp-rule-key-panel" role="region" aria-label={t('sidebar.group.rule.key_title')}>
      {@render keyGroup(t('sidebar.group.rule.section.status'), STATUS_RULE_FLAGS)}
      {@render keyGroup(t('sidebar.group.rule.section.attributes'), ATTR_RULE_FLAGS)}
      <div class="grp-rule__key-note">{t('sidebar.group.rule.key_note')}</div>
    </div>
  {/if}

  <div class="grp-rule__fields">
    <Field label={t('sidebar.group.rule.prefix')} maxlength={64} bind:value={prefix} onchange={commit}
      onkeydown={(e) => { if (e.key === 'Enter') commit(); }} />
    <Field label={t('sidebar.group.rule.suffix')} maxlength={64} bind:value={suffix} onchange={commit}
      onkeydown={(e) => { if (e.key === 'Enter') commit(); }} />
  </div>

  {#if activeSummary}
    <div class="grp-rule__active">{activeSummary}</div>
  {/if}

  <div class="grp-rule__foot">
    <div class="grp-rule__count" aria-live="polite">{empty ? t('sidebar.group.rule.empty') : t('sidebar.group.rule.count', { count })}</div>
    {#if !empty}
      <Button variant="quiet" size="sm" onclick={clearAll}>{t('sidebar.group.rule.clear')}</Button>
    {/if}
  </div>
</div>

<style>
  @layer components {
    .grp-rule { display: flex; flex-direction: column; gap: var(--oc-space-2); padding: var(--oc-space-2) var(--oc-space-3); min-width: 0; font-family: var(--font-mono, ui-monospace, monospace); }
    .grp-rule__section { display: flex; flex-direction: column; gap: var(--oc-space-1); }
    .grp-rule__head { display: flex; align-items: center; justify-content: space-between; gap: var(--oc-space-2); }
    .grp-rule__label { font-size: var(--oc-fs-micro); letter-spacing: var(--oc-tracking-label); text-transform: uppercase; color: var(--oc-text-dim); }
    .grp-rule__icons { display: flex; flex-wrap: wrap; gap: var(--oc-space-1); }
    .grp-rule__key { display: flex; flex-direction: column; gap: var(--oc-space-2); padding: var(--oc-space-2); box-shadow: inset 0 0 0 1px var(--oc-line-panel); border-radius: var(--oc-radius-sm); background: var(--oc-ground-field); max-height: 16rem; overflow-y: auto; }
    .grp-rule__key-group { display: flex; flex-direction: column; gap: var(--oc-space-1); }
    .grp-rule__key-list { margin: 0; display: flex; flex-direction: column; gap: var(--oc-space-1); }
    .grp-rule__key-row { display: flex; flex-direction: column; gap: 0; }
    .grp-rule__key-term { display: inline-flex; align-items: center; gap: var(--oc-space-1); font-size: var(--oc-fs-hint); color: var(--oc-text-primary); }
    .grp-rule__key-icon { display: inline-flex; align-items: center; justify-content: center; color: var(--oc-text-secondary); flex: none; }
    .grp-rule__key-name { color: var(--oc-text-primary); }
    .grp-rule__key-desc { margin: 0; padding-left: calc(var(--oc-space-3) + var(--oc-space-2)); font-size: var(--oc-fs-micro); color: var(--oc-text-muted); }
    .grp-rule__key-note { padding-top: var(--oc-space-1); box-shadow: inset 0 1px 0 var(--oc-line-rule); font-size: var(--oc-fs-micro); color: var(--oc-text-dim); }
    .grp-rule__fields { display: flex; flex-wrap: wrap; gap: var(--oc-space-2); }
    .grp-rule__fields > :global(*) { flex: 1 1 6rem; min-width: 0; }
    .grp-rule__active { font-size: var(--oc-fs-micro); color: var(--oc-text-primary); }
    .grp-rule__foot { display: flex; align-items: center; justify-content: space-between; gap: var(--oc-space-2); }
    .grp-rule__count { font-size: var(--oc-fs-hint); color: var(--oc-text-secondary); }
  }
</style>
