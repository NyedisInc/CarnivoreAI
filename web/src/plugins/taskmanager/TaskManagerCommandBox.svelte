<script lang="ts">
  import { acquireSidecarCommandActions, commandActionsFor, copyToClipboard, releaseSidecarCommandActions, t, type OfferedCommandAction } from '../sdk';
  import { Button, Icon, Tag } from '../sdk/ui';

  let { text, copyText = undefined, lang = '', actions = false }: { text: string; copyText?: string; lang?: string; actions?: boolean } = $props();

  const COPIED_MS = 1600;
  let copied = $state(false);
  let code = $state<HTMLElement | null>(null);
  let timer: ReturnType<typeof setTimeout> | undefined;

  function copy(): void {
    clearTimeout(timer);
    void copyToClipboard(copyText ?? text).then((ok) => {
      if (ok) {
        copied = true;
        timer = setTimeout(() => (copied = false), COPIED_MS);
        return;
      }
      copied = false;
      if (!code) return;
      const range = document.createRange();
      range.selectNodeContents(code);
      const selection = window.getSelection();
      selection?.removeAllRanges();
      selection?.addRange(range);
    });
  }

  $effect(() => {
    if (!actions) return;
    acquireSidecarCommandActions();
    return releaseSidecarCommandActions;
  });

  const offered = $derived<OfferedCommandAction[]>(actions ? commandActionsFor(copyText ?? text) : []);
  let busy = $state<string[]>([]);

  function runAction(offer: OfferedCommandAction): void {
    const key = `${offer.action.plugin}:${offer.action.id}`;
    if (busy.includes(key)) return;
    busy = [...busy, key];
    void Promise.resolve()
      .then(() => offer.action.run(offer.target))
      .catch((err: unknown) => {
        console.error(`command action ${key} failed`, err);
      })
      .finally(() => (busy = busy.filter((held) => held !== key)));
  }

  $effect(() => () => clearTimeout(timer));
  const label = $derived(copied ? t('cplug.taskmanager.command.copied') : t('cplug.taskmanager.command.copy'));
</script>

<div class="hcb" data-task-manager-command>
  {#if lang}<span class="hcb-lang" data-task-manager-command-lang>{lang}</span>{/if}
  <pre class="hmd-pre hcb-pre"><code bind:this={code}>{text}</code></pre>
  <button type="button" class="hcb-copy" class:hcb-copy--done={copied} title={label} aria-label={label} data-task-manager-copy onclick={copy}>
    <Icon name={copied ? 'check' : 'copy'} size={14} />
  </button>
  <span class="hcb-live" role="status" aria-live="polite">{copied ? label : ''}</span>
  {#if offered.length}
    <div class="hcb-actions" data-task-manager-command-actions>
      {#each offered as offer (`${offer.action.plugin}:${offer.action.id}`)}
        <Button size="sm" data-task-manager-command-action={offer.action.id} disabled={busy.includes(`${offer.action.plugin}:${offer.action.id}`)} onclick={() => runAction(offer)}>{offer.action.label()}</Button>
        {#if offer.action.mark}<Tag data-task-manager-command-mark>{offer.action.mark()}</Tag>{/if}
      {/each}
    </div>
  {/if}
</div>

<style>
  @layer components {
    .hcb {
      position: relative;
      min-width: 0;
    }

    .hcb-pre {
      margin: 0;
      padding: var(--oc-space-2) 2.5rem var(--oc-space-2) var(--oc-space-2);
      overflow-x: auto;
      border: var(--oc-border) solid var(--oc-line-faint);
      border-radius: var(--oc-radius-sm);
      background: var(--oc-ground-hover);
      font-family: var(--font-mono);
      font-size: 0.92em;
      white-space: pre;
    }

    .hcb-lang {
      position: absolute;
      right: 2.5rem;
      top: 0;
      padding: 0 var(--oc-space-1);
      color: var(--oc-text-secondary);
      font-family: var(--font-mono);
      font-size: var(--oc-fs-micro);
      letter-spacing: var(--oc-tracking-label, 0.1em);
      text-transform: uppercase;
      pointer-events: none;
    }

    .hcb-copy {
      position: absolute;
      top: 0;
      right: 0;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 2.25rem;
      height: 2.25rem;
      padding: 0;
      border: var(--oc-border) solid transparent;
      border-radius: var(--oc-radius-sm);
      background: transparent;
      color: var(--oc-text-secondary);
      cursor: pointer;
    }

    .hcb-copy:hover {
      background: var(--oc-ground-field);
      color: var(--oc-text-primary);
    }

    .hcb-copy--done {
      color: var(--oc-green);
    }

    .hcb-actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--oc-space-1);
      margin-top: var(--oc-space-1);
    }

    .hcb-live {
      position: absolute;
      width: 0.0625rem;
      height: 0.0625rem;
      overflow: hidden;
      clip-path: inset(50%);
    }
  }
</style>
