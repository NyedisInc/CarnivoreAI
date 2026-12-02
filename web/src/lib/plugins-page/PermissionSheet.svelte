
<script lang="ts">
    import './permission-rows.css';
    import Button from '../base/Button.svelte';
    import Checkbox from '../base/Checkbox.svelte';
    import Tag from '../base/Tag.svelte';
    import type { TagTone } from '../base/classes';
    import type { Translate } from '../sessions/types';
    import { needsTick, type CplugUiSlotRow, type PermissionRow } from './cplugs-adapter';

    interface Props {
        rows: readonly PermissionRow[];
        uiSlots?: readonly CplugUiSlotRow[];
        missing: readonly string[];
        waiting: boolean;
        off?: boolean;
        consent?: boolean;
        warnings: readonly string[];
        busy?: boolean;
        onGrant: (ticks: string[], slotTicks?: string[]) => void;
        onKeepOff?: (ticks: string[], slotTicks?: string[]) => void;
        t: Translate;
    }

    const { rows, uiSlots = [], missing, waiting, off = false, consent = false, warnings, busy = false, onGrant, onKeepOff, t }: Props = $props();

    let ticked = $state<Record<string, boolean>>({});
    let slotTicked = $state<Record<string, boolean>>({});
    const isMissing = (row: PermissionRow): boolean => missing.includes(row.name) || !row.granted;
    const pending = $derived(rows.filter(isMissing));
    const mustTick = $derived(pending.filter((r) => needsTick(r.risk)));
    const blocked = $derived(pending.some((r) => r.risk === 'never'));
    const pendingSlots = $derived(uiSlots.filter((s) => !s.granted));
    const mustTickSlots = $derived(pendingSlots.filter((s) => s.needs_tick || needsTick(s.risk)));
    const blockedSlots = $derived(pendingSlots.some((s) => s.risk === 'never'));
    const codeOnly = $derived(waiting && pending.length === 0 && pendingSlots.length === 0);
    const ready = $derived(
        !blocked &&
            !blockedSlots &&
            (codeOnly ||
                (mustTick.every((r) => ticked[r.name] === true) &&
                    mustTickSlots.every((s) => slotTicked[s.slot] === true))),
    );
    const granting = $derived(waiting || (off && consent && (pending.length > 0 || pendingSlots.length > 0)));
    const grantedCount = $derived(rows.length - pending.length);
    const keepOff = $derived(codeOnly && onKeepOff !== undefined ? onKeepOff : null);

    function press(send: (ticks: string[], slotTicks?: string[]) => void): void {
        const ticks = mustTick.map((r) => r.name);
        if (uiSlots.length > 0) send(ticks, mustTickSlots.map((s) => s.slot));
        else send(ticks);
    }

    const tickable = $derived<readonly (readonly ['perm' | 'slot', string])[]>([
        ...mustTick.map((r) => ['perm', r.name] as const),
        ...mustTickSlots.map((s) => ['slot', s.slot] as const),
    ]);
    const isOn = (kind: 'perm' | 'slot', key: string): boolean => (kind === 'perm' ? ticked[key] : slotTicked[key]) === true;
    const onCount = $derived(tickable.filter(([kind, key]) => isOn(kind, key)).length);
    const allOn = $derived(tickable.length > 0 && onCount === tickable.length);
    const someOn = $derived(onCount > 0 && !allOn);

    function checkAll(on: boolean): void {
        for (const [kind, key] of tickable) {
            if (kind === 'perm') ticked[key] = on;
            else slotTicked[key] = on;
        }
    }

    function riskTone(risk: CplugUiSlotRow['risk']): TagTone {
        return risk === 'high' || risk === 'never' ? 'danger' : 'neutral';
    }

    interface PermRowView {
        gap: boolean;
        risk: CplugUiSlotRow['risk'];
        title: string;
        id: string;
        reason: string;
        needsTick: boolean;
        ticked: boolean;
        onTick: (on: boolean) => void;
        tickLabel: string;
        attrs: Record<string, string>;
        tickAttrs: Record<string, string>;
        grantedAttrs: Record<string, boolean>;
        reasonAttrs: Record<string, string>;
    }
</script>

{#snippet permRow(r: PermRowView)}
    <li class="plp-row plp-perm" data-perm-missing={granting && r.gap ? "" : undefined} {...r.attrs} data-risk={r.risk}>
        {#if granting && r.gap && r.needsTick}
            <span class="plp-perm__tick">
                <Checkbox
                    {...r.tickAttrs}
                    aria-label={r.tickLabel}
                    checked={r.ticked}
                    disabled={busy}
                    onchange={(e) => r.onTick(e.currentTarget.checked)}
                />
            </span>
        {/if}
        <span class="plp-perm__title">{r.title}</span>
        <span class="plp-perm__tags">
            <Tag tone={riskTone(r.risk)}>{t(`plugins.page.risk.${r.risk}`)}</Tag>
            <Tag {...r.grantedAttrs} tone={r.gap ? (granting ? 'warn' : 'neutral') : 'ok'}>
                {t(r.gap ? 'plugins.page.sheet.not_granted' : 'plugins.page.sheet.granted')}
            </Tag>
        </span>
        <code class="plp-perm__id">{r.id}</code>
        <span class="plp-perm__reason" {...r.reasonAttrs}>{r.reason || t('plugins.page.sheet.no_reason')}</span>
    </li>
{/snippet}

<section class="plp-region" data-perm-sheet aria-label={t('plugins.page.sheet.title')}>
    <h3 class="pl-label">
        {t('plugins.page.sheet.asks')}
        {#if rows.length}<span class="plp-label__count" data-perm-count>{t('plugins.page.sheet.count', { granted: grantedCount, total: rows.length })}</span>{/if}
    </h3>
    {#each warnings as warning (warning)}
        <p class="plp-warn" data-perm-warning>{warning}</p>
    {/each}
    {#if granting && tickable.length > 0}
        
        <div class="plp-check-all" data-perm-check-all-row>
            <Checkbox
                data-perm-check-all
                label={t('plugins.page.sheet.check_all')}
                aria-label={t('plugins.page.sheet.check_all_count', { on: onCount, total: tickable.length })}
                checked={allOn}
                indeterminate={someOn}
                disabled={busy}
                onchange={(e) => checkAll(e.currentTarget.checked)}
            />
        </div>
    {/if}
    <ul class="plp-rows">
        {#each rows as row (row.name)}
            {@render permRow({
                gap: isMissing(row),
                risk: row.risk,
                title: row.label,
                id: row.name,
                reason: row.reason,
                needsTick: needsTick(row.risk),
                ticked: ticked[row.name] === true,
                onTick: (on) => (ticked[row.name] = on),
                tickLabel: t('plugins.page.sheet.tick', { name: row.label }),
                attrs: { 'data-perm-row': row.name },
                tickAttrs: { 'data-perm-tick': row.name },
                grantedAttrs: { 'data-perm-granted': !isMissing(row) },
                reasonAttrs: { 'data-perm-reason': '' },
            })}
        {:else}
            <li class="plp-row plp-row--empty">{t('plugins.page.fact.asks_nothing')}</li>
        {/each}
    </ul>
    {#if uiSlots.length > 0}
        <h3 class="pl-label">{t('plugins.page.sheet.ui_slots_heading')}</h3>
        <ul class="plp-rows" data-perm-ui-slots>
            {#each uiSlots as slot (slot.slot)}
                {@render permRow({
                    gap: !slot.granted,
                    risk: slot.risk,
                    title: t('plugins.page.sheet.ui_slot_label', { slot: slot.slot, count: slot.count }),
                    id: `ui.slot:${slot.slot}`,
                    reason: slot.reason,
                    needsTick: slot.needs_tick || needsTick(slot.risk),
                    ticked: slotTicked[slot.slot] === true,
                    onTick: (on) => (slotTicked[slot.slot] = on),
                    tickLabel: t('plugins.page.sheet.tick_slot', { slot: slot.slot }),
                    attrs: { 'data-perm-slot-row': slot.slot },
                    tickAttrs: { 'data-perm-slot-tick': slot.slot },
                    grantedAttrs: { 'data-perm-slot-granted': !!slot.granted },
                    reasonAttrs: { 'data-perm-slot-reason': '' },
                })}
            {/each}
        </ul>
    {/if}
    {#if granting}
        <div class="plp-actions">
            <span class="plp-actions__note"
                >{codeOnly ? t('plugins.page.sheet.changed_note') : blocked || blockedSlots ? t('plugins.page.sheet.never') : t('plugins.page.sheet.low_note')}</span
            >
            
            {#if keepOff}
                {@const send = keepOff}
                <Button data-cplug-approve-keep-off title={t('plugins.page.approve.keep_off_title')} disabled={busy || !ready} onclick={() => press(send)}
                    >{t('plugins.page.approve.keep_off')}</Button
                >
            {/if}
            <Button
                variant="confirm"
                data-cplug-grant
                title={t(codeOnly ? 'plugins.page.approve.title' : 'plugins.page.grant.title')}
                disabled={busy || !ready}
                onclick={() => press(onGrant)}
                >{keepOff
                    ? t('plugins.page.approve.on')
                    : codeOnly
                      ? t('plugins.page.approve')
                      : t(waiting ? 'plugins.page.grant' : 'plugins.page.grant.on', { count: pending.length + pendingSlots.length })}</Button
            >
        </div>
    {:else if off && (rows.length > 0 || uiSlots.length > 0)}
        <p class="plp-note">{t('plugins.page.sheet.off_note')}</p>
    {/if}
</section>
