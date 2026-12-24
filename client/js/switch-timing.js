(function (global) {
    'use strict';

    const URL_PATH = '/dev/perf/switches';
    const MAX_MS = 600000;
    const MAX_RECORDS = 20;
    const HINT_MS = 2000;
    const SEND_AFTER_MS = 1000;

    const OPENS = new Map([
        ['session', 'agent'], ['goto', 'agent'], ['open', 'agent'], ['attach', 'agent'],
        ['toast', 'agent'], ['deeplink', 'agent'], ['wake', 'agent'],
        ['layout', 'layout'], ['create', 'new_agent_window'],
    ]);
    const HOW = new Map([['wake', 'wake'], ['toast', 'link'], ['deeplink', 'link']]);

    let open = null;
    let boot = null;
    let hint = null;
    let hiddenAt = -1;
    let finished = [];
    let sendTimer = null;

    const now = () => global.performance.now();
    const isHidden = () => global.document?.visibilityState === 'hidden';
    const isPrimary = (ctl) => !!ctl && ctl === global.TerminalController;
    const isRemote = (id) => String(id ?? '').startsWith('remote:');

    function record(what, how, start, nav) {
        return { nav, start, name: '', hidden: isHidden(), counted: [], out: { what, how } };
    }

    function since(rec) {
        return Math.min(MAX_MS, Math.max(0, Math.round(now() - rec.start)));
    }

    function set(rec, step) {
        if (rec.out[step] === undefined) rec.out[step] = since(rec);
    }

    function finish(rec, abandoned) {
        if (rec === open) open = null;
        if (rec === boot) boot = null;
        if (rec.hidden || hiddenAt >= rec.start) rec.out.hidden = true;
        if (abandoned) rec.out.abandoned = true;
        finished.push(rec.out);
        if (!abandoned && sendTimer === null) sendTimer = setTimeout(send, SEND_AFTER_MS);
    }

    function finishBoot() {
        const out = boot.out;
        const whole = out.list_ms !== undefined && out.live_ms !== undefined && (out.screen_ms !== undefined || !boot.connecting);
        finish(boot, !whole);
    }

    function send() {
        clearTimeout(sendTimer);
        sendTimer = null;
        const records = finished.slice(-MAX_RECORDS);
        finished = [];
        const token = global.API?.getToken?.();
        if (!records.length || !token) return;
        global.fetch(global.API.baseURL + URL_PATH, {
            method: 'POST',
            keepalive: true,
            headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
            body: JSON.stringify({ records }),
        }).catch(() => {});
    }

    function continues(kind, name) {
        if (!open || !OPENS.has(kind)) return false;
        if (open.kind === 'wake') return open.name === name;
        return open.kind === 'deeplink' && kind !== 'deeplink' && open.out.details_ms === undefined;
    }

    function begin(nav, target, gesture) {
        const [kind, ...rest] = String(target ?? '').split(':');
        const name = rest.join(':');
        const what = OPENS.get(kind);
        const click = hint && hint.nav === nav - 1 && now() - hint.at < HINT_MS ? hint : null;
        hint = null;
        if (!click && continues(kind, name)) {
            open.nav = nav;
            open.out.what = what;
            return;
        }
        if (open) finish(open, true);
        if (global.App?.currentScreen === 'auth') boot = null;
        const asked = click || (what !== 'new_agent_window' && (gesture || kind === 'deeplink')
            && global.navigator?.userActivation?.hasBeenActive !== false);
        if (!what || !asked) return;
        if (boot) finishBoot();
        open = record(what, HOW.get(kind) ?? click?.how ?? 'other', click?.at ?? now(), nav);
        open.kind = kind;
        open.name = name;
    }

    function from(how) {
        hint = { how, at: now(), nav: global.NavigationGeneration.current() };
    }

    function mark(step, owner, id) {
        if (boot) markBoot(step, owner);
        if (!open) return;
        const ctl = owner && typeof owner === 'object' ? owner : null;
        if ((ctl ? ctl._navToken : owner) !== open.nav) return;
        const out = open.out;
        if (isRemote(id ?? ctl?._sessionId?.())) out.remote = true;
        if (out.what === 'layout') {
            if ((step === 'screen_ms' || step === 'history_ms') && !ctl._paintHeld) paint([ctl]);
        } else if (out.what === 'new_agent_window') {
            if (step === 'open_ms') { set(open, step); finish(open, false); }
        } else if (!ctl || isPrimary(ctl) || open.kind === 'wake') {
            markAgent(step, ctl);
        }
    }

    function markAgent(step, ctl) {
        const out = open.out;
        if (step === 'gave_up') {
            if (out.history_ms === undefined) out.history = 'gave_up';
        } else {
            if (step === 'history_ms') set(open, 'screen_ms');
            if (step !== 'history_ms' || out.history === undefined) set(open, step);
        }
        if (out.screen_ms === undefined || out.socket_ms === undefined) return;
        if (out.history_ms === undefined && out.history === undefined && global.TerminalHistoryGate?.holding(ctl)) return;
        finish(open, false);
    }

    function markBoot(step, owner) {
        if (step === 'list_ms' || step === 'live_ms') set(boot, step);
        else if (!isPrimary(owner)) return;
        else if (step === 'screen_ms' || step === 'history_ms') set(boot, 'screen_ms');
        else boot.connecting = true;
        const out = boot.out;
        if (out.list_ms !== undefined && out.live_ms !== undefined && out.screen_ms !== undefined) finishBoot();
    }

    function paint(ctls) {
        const { out, counted } = open;
        for (const ctl of ctls) if (!counted.includes(ctl)) counted.push(ctl);
        if (ctls.some((ctl) => isRemote(ctl._sessionId?.()))) out.remote = true;
        if (counted.length) set(open, 'first_pane_ms');
        if (out.panes === undefined || counted.length < out.panes) return;
        set(open, 'last_pane_ms');
        finish(open, false);
    }

    function reuse(ctls) {
        if (open?.out.what !== 'layout') return;
        const back = ctls.filter((ctl) => ctl?._bytesEverSeen && ctl._navToken !== open.nav && !open.counted.includes(ctl));
        open.out.reused = (open.out.reused ?? 0) + back.length;
        paint(back);
    }

    function panes(nav, count, ctls) {
        if (open?.nav !== nav || open.out.what !== 'layout' || open.out.panes !== undefined) return;
        open.out.panes = count;
        reuse(ctls);
    }

    function opened(what, start) {
        const rec = record(what, 'other', start, null);
        set(rec, 'open_ms');
        finish(rec, false);
    }

    function safe(fn) {
        return (...args) => {
            try { fn(...args); } catch (err) { console.debug('[SwitchTiming] skipped a mark:', err); }
        };
    }

    boot = record('app_start', (global.location?.pathname ?? '/') === '/' ? 'other' : 'link', 0, null);
    global.document?.addEventListener('visibilitychange', () => { if (isHidden()) hiddenAt = now(); });
    global.addEventListener?.('pagehide', safe(() => {
        if (open) finish(open, true);
        if (boot) finishBoot();
        send();
    }));

    global.SwitchTiming = {
        begin: safe(begin), from: safe(from), mark: safe(mark), panes: safe(panes), reuse: safe(reuse), opened: safe(opened),
    };
}(typeof window !== 'undefined' ? window : globalThis));
