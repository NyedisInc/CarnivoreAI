
<script lang="ts">
    import type { Snippet } from 'svelte';
    import type { PageFrame } from './page-frame';
    import { insetHost, isInset } from './page-inset';
    import { provideFrameHost } from './frame-host.svelte';
    import { SideSheet } from './page-side-sheet.svelte';
    import { carryFindFocus } from './page-find-focus.svelte';
    import HostedPage from './HostedPage.svelte';
    import PageSub from './PageSub.svelte';
    import { viewport } from '../engine/viewport.svelte';
    import { watchScrollAway } from './scroll-away';
    import { watchFrameStickyTop } from '../../../../client/js/frame-sticky-top.js';
    import { t } from '../../lib/i18n/index.svelte';
    import Icon from './Icon.svelte';
    import Button from '../../lib/base/Button.svelte';
    import IconButton from '../../lib/base/IconButton.svelte';
    import { raiseFlag } from '../../lib/page-flags/page-flags';
    import { closeMenuPageFromX, closeMenuPageGuarded, menuPageState, openMenuPages } from '../../lib/menu-page/menu-page-shell.svelte';
    import { MENU_PAGES } from '../../lib/menu-page/menu-pages';
    import { drawerResize } from '../../lib/menu-page/menu-page-resize';
    import { detailFocus } from './page-detail-focus';
    import Self from './Page.svelte';

    interface Props {
        title: string;
        icon?: string;
        label?: string;
        count?: string;
        onClose?: () => void;
        onBack?: () => void;
        closeLabel?: string;
        embedded?: boolean;
        ariaLabel?: string;
        class?: string;
        root?: HTMLDivElement | undefined;
        titleEl?: HTMLHeadingElement | undefined;
        onkeydown?: (event: KeyboardEvent) => void;
        onDrawerClose?: () => void;
        sub?: Snippet;
        actions?: Snippet;
        search?: Snippet;
        backIcon?: 'arrow-left' | 'chevron-left';
        controls?: Snippet;
        tabs?: Snippet;
        bar?: Snippet;
        notes?: Snippet;
        foot?: Snippet;
        children?: Snippet;
        frame: PageFrame;
        scroll?: 'frame' | 'self';
        stack?: boolean;
        toolRow?: 'wrap' | 'line';
        toolAlign?: 'end' | 'center';
        omnibar?: 'frame' | 'kit';
        omniGap?: boolean;
        detailAccent?: boolean;
        side?: Snippet;
        sideLabel?: string;
        detail?: Snippet;
        detailTitle?: string;
        detailActions?: Snippet;
        detailFill?: boolean;
        onDetailClose?: () => void;
        find?: Snippet;
        pair?: boolean;
        pairOpen?: boolean;
        pairTitle?: string;
        onPairClose?: () => void;
        pairPart?: 'list' | 'page';
        style?: string;
        [attribute: `data-${string}`]: string | undefined;
    }

    let {
        title,
        icon,
        label,
        count,
        onClose,
        onBack,
        closeLabel = 'close',
        embedded = false,
        ariaLabel,
        class: extra = '',
        root = $bindable(),
        titleEl = $bindable(),
        onkeydown,
        onDrawerClose,
        sub,
        actions,
        search,
        backIcon = 'arrow-left',
        controls,
        tabs,
        bar,
        notes,
        foot,
        children,
        frame,
        scroll,
        stack = false,
        toolRow = 'wrap',
        toolAlign = 'end',
        omnibar = 'frame',
        omniGap = false,
        detailAccent = false,
        side,
        sideLabel,
        detail,
        detailTitle,
        detailActions,
        detailFill = false,
        onDetailClose,
        find,
        pair = false,
        pairOpen = false,
        pairTitle,
        onPairClose,
        pairPart,
        ...rest
    }: Props = $props();

    const inset = isInset();
    const hostedBy = insetHost();
    const host = hostedBy ? undefined : provideFrameHost();
    const rowTabs = $derived(tabs ?? host?.tabs);
    const rowBar = $derived(bar ?? host?.bar);
    const rowNotes = $derived(notes ?? host?.notes);
    const claimedBar = $derived(!bar && !!host?.bar);
    const rowShape = $derived(claimedBar && host?.barShape ? host.barShape : { toolRow, toolAlign });
    const rowDetail = $derived(detail ? { body: detail, title: detailTitle, actions: detailActions, fill: detailFill, onClose: onDetailClose, accent: detailAccent } : host?.detail);
    $effect(() => {
        if (!import.meta.env.DEV || !host) return;
        if (tabs && host.tabs) console.warn('page-tabs-hidden-by-own-tabs', title);
        if (bar && host.bar) console.warn('page-bar-hidden-by-own-bar', title);
        if (notes && host.notes) console.warn('page-notes-hidden-by-own-notes', title);
        if (detail && host.detail) console.warn('page-detail-hidden-by-own-detail', title);
    });
    const hasSub = $derived(!!sub || !!label || !!count);
    const hasActions = $derived(!!actions);
    const showBack = $derived((!!onClose || !!onBack) && !inset && !embedded && viewport.narrow);
    function goBack(): void {
        if (onBack) onBack();
        else if (openMenuPages().length) void closeMenuPageGuarded();
        else onClose?.();
    }
    const selfScroll = $derived(frame === 'canvas' || scroll === 'self');
    const findUsable = $derived(!!find && !inset);
    const headerFind = $derived(findUsable && !viewport.narrow);
    const omniSearch = $derived(search ?? (viewport.narrow && findUsable ? find : undefined));
    $effect(() => {
        if (import.meta.env.DEV && find && inset && !hostedBy) console.warn('page-find-on-inset', title);
    });
    carryFindFocus(() => root);
    const showPicker = $derived(frame === 'nav' && !!side && !pair);
    const sheet = new SideSheet(() => root);
    const isMenuPage = $derived(!!root && MENU_PAGES.some((p) => p.containerId === root?.parentElement?.id));
    const drawer = $derived(!inset && !embedded && !viewport.narrow && menuPageState.surface && isMenuPage);
    // from the first
    const pairDrawers = $derived(pair && !pairPart && frame === 'nav' && !inset && !embedded && !viewport.narrow && menuPageState.surface);
    let pairListW = $state(0);
    $effect(() => {
        const el = root;
        if (!pairDrawers || !el || typeof ResizeObserver !== 'function') return;
        const ro = new ResizeObserver(() => (pairListW = el.getBoundingClientRect().width || pairListW));
        ro.observe(el);
        return () => ro.disconnect();
    });
    let omni = $state<HTMLElement | undefined>();
    let rowsEl = $state<HTMLElement | undefined>();
    let away = $state(false);
    $effect(() => {
        if (!viewport.narrow || inset || embedded || !root || !rowsEl) return;
        return watchScrollAway(root, rowsEl, (value) => (away = value));
    });
    $effect(() => {
        if (!viewport.narrow || inset || !root) return;
        void rowsEl;
        return watchFrameStickyTop(root);
    });

    function focusOmni(event: MouseEvent): void {
        if ((event.target as HTMLElement).closest('input')) return;
        omni?.querySelector<HTMLInputElement>('input')?.focus();
    }
</script>

{#if hostedBy}
    <HostedPage host={hostedBy} {title} class={extra} bind:root {onkeydown} {tabs} {bar} {toolRow} {toolAlign} {notes} {sub} {label} {count} {actions} {find} {stack}
        {detail} {detailTitle} {detailActions} {detailFill} {detailAccent} {onDetailClose} selfScroll={selfScroll} dropped={{ side, foot, controls, pair, search, omniGap, omnibar: omnibar === 'kit' }}
        {children} {...rest} />
{:else if pairDrawers}
    <Self {title} {icon} {label} {count} {onClose} {onBack} {closeLabel} {ariaLabel} class={extra} {onkeydown} {sub} {actions} {controls} {find} {search} {backIcon} {omnibar}
        frame="nav" {scroll} {side} {sideLabel} pair pairPart="list" bind:root bind:titleEl {...rest} />
    {#if pairOpen}
        <Self title={pairTitle ?? title} class={extra} {onkeydown} onDrawerClose={onPairClose} {tabs} {bar} {toolRow} {toolAlign} {omniGap} {notes} {foot} {children}
            frame="nav" {scroll} {stack} {detail} {detailTitle} {detailActions} {detailFill} {detailAccent} {onDetailClose} pair pairPart="page"
            {...rest} style={`--oc-drawer-offset: ${pairListW}px`} />
    {/if}
{:else}
<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<div
    bind:this={root}
    class="oc-page {extra}"
    class:oc-page--drawer-list={pairPart === 'list'}
    class:oc-page--drawer-stacked={pairPart === 'page'}
    {...rest}
    data-pair={pair ? (pairPart ?? 'one') : undefined}
    class:oc-page--embedded={embedded || inset}
    class:oc-page--inset={inset}
    class:oc-page--away={away}
    data-oc-base
    data-frame={frame}
    data-omni-gap={omniGap ? '' : undefined}
    role="region"
    aria-label={ariaLabel ?? title}
    {onkeydown}
>
    {#if !inset}
        <header class="oc-titlebar" class:oc-titlebar--search={!!omniSearch} class:oc-titlebar--find={headerFind} class:oc-titlebar--back={showBack} class:oc-titlebar--drawer={drawer} data-frame-region="header" data-btn-density="frame" data-omni={omnibar === 'kit' ? 'kit' : undefined}>
            {#if drawer}
                <IconButton label={t('sidebar.flyout.close', { name: title })} variant="close" icon="close" iconSize={14}
                    data-drawer-close onclick={() => (onDrawerClose ? onDrawerClose() : void closeMenuPageFromX())} />
            {/if}
            {#if showBack}
                <button type="button" class="oc-titlebar__back" data-btn="row" data-size="auto" data-overflow="visible" data-page-back aria-label={t('opscenter.components.back')} onclick={goBack} {@attach () => raiseFlag('page-back')}>
                    <Icon name={backIcon} size={backIcon === 'arrow-left' ? 20 : 14} strokeWidth={backIcon === 'arrow-left' ? 1.75 : 1.3} />
                </button>
            {/if}
            {#if omniSearch}
                <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
                <div class="oc-titlebar__omni oc-focus-host" bind:this={omni} onclick={focusOmni}>
                    <h1 class="oc-titlebar__title" tabindex="-1" bind:this={titleEl}>{title}</h1>
                    <div class="oc-titlebar__omni-row" role="search">
                        <Icon name="search" size={12} strokeWidth={2} />
                        {@render omniSearch()}
                    </div>
                </div>
            {:else}
                <h1 class="oc-titlebar__title" tabindex="-1" bind:this={titleEl}>{#if icon}<span class="oc-titlebar__icon"><Icon name={icon} size={14} /></span>{/if}{title}</h1>
                <span class="oc-titlebar__sub"><PageSub {sub} {label} {count} /></span>
            {/if}
            {#if headerFind && find}<div class="oc-titlebar__find" role="search" data-frame-region="find">{@render find()}</div>{/if}
            {#if controls}<div class="oc-titlebar__controls">{@render controls()}</div>{/if}
            {#if hasActions}<div class="oc-titlebar__actions">{@render actions?.()}</div>{/if}
        </header>
    {/if}

    {#if frame === 'nav'}
        <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
        
        <div class="oc-page__frame" class:oc-page__frame--detail={!!rowDetail} data-frame-region="frame" data-scroll={selfScroll ? 'self' : 'frame'} data-pair={pair ? '' : undefined} {@attach sheet.escape}>
            {#if side}
                <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
                <aside id={sheet.id} class="oc-page__side" data-frame-region="side" data-open={sheet.open ? '' : undefined} aria-label={ariaLabel ?? title} onclick={sheet.picked} bind:this={sheet.el}>
                    <div class="oc-page__sheet-head"><IconButton label={t('opscenter.page.side_close')} icon="close" variant="close" onclick={() => sheet.close()} /></div>
                    {@render side()}
                </aside>
            {/if}
            {#if pairPart !== 'list'}
                <div class="oc-page__col">
                    {@render rows()}
                    {@render notesRow()}
                    {@render body()}
                </div>
                {@render detailRegion()}
            {/if}
        </div>
    {:else}
        {@render rows()}
        {@render notesRow()}
        {@render body()}
    {/if}

    {#if foot}
        <div class="oc-page__foot" data-frame-region="foot">{@render foot()}</div>
    {/if}
    {#if drawer && pairPart !== 'list'}
        
        <div class="oc-page__resize" role="separator" aria-orientation="vertical" tabindex="0" aria-label={t('drawer.resize.label')}
            aria-valuemin={0} {@attach drawerResize(() => root)}></div>
    {/if}
</div>
{/if}


{#snippet rows()}
    {#if rowTabs || rowBar || showPicker || (inset && (hasSub || hasActions))}
        <div class="oc-page__away" bind:this={rowsEl}>
        {#if rowTabs}
            <div class="oc-page__tabs" data-frame-region="tabs" data-btn-density="frame" {@attach !tabs && host ? host.keys('tabs') : undefined}>{@render rowTabs()}</div>
        {/if}

        {#if rowBar || showPicker || (inset && (hasSub || hasActions))}
            <div class="oc-page__bar" class:oc-page__bar--picker={showPicker && !rowBar} data-frame-region="tools" data-tool-row={rowShape.toolRow} data-tool-align={rowShape.toolAlign === 'center' ? 'center' : undefined} data-btn-density="frame"
                data-hosted={claimedBar ? '' : undefined} {@attach claimedBar && host ? host.keys('bar') : undefined}>
                {#if showPicker}
                    <span class="oc-page__picker">
                        <Button bind:element={sheet.picker} variant="secondary" aria-controls={sheet.id} aria-expanded={sheet.open} onclick={sheet.toggle}>{sideLabel ?? title}</Button>
                    </span>
                {/if}
                {#if rowBar}{@render rowBar()}{/if}
                {#if inset && (hasSub || hasActions)}
                    <div class="oc-page__inset-end">
                        {#if hasSub}<span class="oc-titlebar__sub"><PageSub {sub} {label} {count} /></span>{/if}
                        {#if hasActions}<div class="oc-titlebar__actions">{@render actions?.()}</div>{/if}
                    </div>
                {/if}
            </div>
        {/if}
        </div>
    {/if}
{/snippet}

{#snippet notesRow()}
    {#if rowNotes}
        <div class="oc-page__notes" data-frame-region="notes" {@attach !notes && host ? host.keys('notes') : undefined}>{@render rowNotes()}</div>
    {/if}
{/snippet}


{#snippet body()}
        <div class="oc-page__body" class:oc-page__body--detail={frame === 'column' && !!rowDetail} data-scroll={selfScroll ? 'self' : 'frame'} data-frame-region="body">
            {#if selfScroll}
                <div class="oc-page__fill">{@render children?.()}</div>
            {:else}
                <div class="oc-page__scroll"><div class="oc-page__main" class:oc-page__main--stack={stack}>{@render children?.()}</div></div>
            {/if}
            {#if frame === 'column'}{@render detailRegion()}{/if}
        </div>
{/snippet}


{#snippet detailRegion()}
    {#if rowDetail}
        <aside class="oc-page__detail oc-page__detail--frame" class:oc-page__detail--fill={rowDetail.fill} data-frame-region="detail" aria-label={rowDetail.title ?? title}
            {@attach detailFocus()} {@attach !detail && host ? host.keys('detail') : undefined}>
            <div class="oc-page__detail-head" data-btn-density="frame">
                <h2 class="oc-page__detail-title" tabindex="-1" data-detail-focus data-tone={rowDetail.accent ? 'accent' : undefined}>{rowDetail.title ?? ''}</h2>
                {#if rowDetail.actions}<div class="oc-page__detail-actions">{@render rowDetail.actions()}</div>{/if}
                {#if rowDetail.onClose}<IconButton label={t('opscenter.page.detail_close')} icon="close" variant="close" onclick={rowDetail.onClose} />{/if}
            </div>
            <div class="oc-page__detail-body">{@render rowDetail.body()}</div>
        </aside>
    {/if}
{/snippet}
