
console.log('[TerminalHistoryGate Module] Loading...');

(function (global) {
    'use strict';

    var HELD_MAX_BYTES = 4 * 1024 * 1024;

    var HISTORY_HOLD_MS = 2000;

    function active(controller) {
        var hold = controller && controller._historyGate;
        return hold && hold.on ? hold : null;
    }

    function holding(controller) {
        return !!active(controller);
    }

    function offer(controller, bytes) {
        var hold = active(controller);
        if (!hold) return false;
        if (hold.bytes + bytes.length > HELD_MAX_BYTES) {
            console.warn('[terminal] over', HELD_MAX_BYTES, 'bytes of live output while history loaded, history follows');
            hold.unpainted = true;
            release(controller, 'overflow');
            return false;
        }
        hold.frames.push(bytes);
        hold.bytes += bytes.length;
        hold.direct = hold.direct && !!controller.term && !controller._paintHeld
            && !(controller.queue && controller.queue.length);
        if (hold.direct) {
            hold.grids.push({ cols: controller.term.cols, rows: controller.term.rows });
            hold.shown += 1;
            hold.wrote = true;
            global.TerminalFont?.observeOutput?.(bytes);
            global.SwitchTiming?.mark('screen_ms', controller);
            controller.term.write(bytes);
        }
        return true;
    }

    function release(controller, reason) {
        var hold = active(controller);
        if (!hold) return;
        global.SwitchTiming?.mark('gave_up', controller);
        hold.on = false;
        clearTimeout(hold.timer);
        var frames = hold.frames.slice(hold.shown);
        hold.frames = [];
        console.log('Terminal: history hold released (' + reason + '), '
            + frames.length + ' waiting frames follow');
        for (var i = 0; i < frames.length; i++) controller.enqueue(frames[i]);
    }

    /* nothing was written */
    function drained(controller) {
        var hold = controller && controller._historyGate;
        if (!hold || !hold.wrote || !controller.term) return null;
        return new Promise(function (resolve) {
            controller.term.write('', function () { hold.wrote = false; resolve(); });
        });
    }

    function discard(controller, reason) {
        var hold = active(controller);
        if (!hold) return;
        if (hold.wrote) controller._historyPartial = true;
        hold.on = false;
        clearTimeout(hold.timer);
        console.log('Terminal: history hold discarded (' + reason + '), '
            + hold.frames.length + ' kept frames dropped');
        hold.frames = [];
    }

    function valid(controller, hold) {
        if (controller._historyGate !== hold || !hold.on) return false;
        if (controller._connGen !== hold.gen) return false;
        return typeof controller._navCurrent !== 'function' || controller._navCurrent('history');
    }

    function followUp(controller, hold, b64) {
        if (global.TerminalHistoryFollowup) global.TerminalHistoryFollowup.start(controller, hold, b64);
    }

    /* the pushed listing */
    function sessionGone(controller, hold, err) {
        if (!global.NavigationGeneration?.gestureSince(hold.nav)) {
            global.WriteFailureNotice?.notify('session.row.switch_agent.failed', { detail: err.message },
                { titleKey: 'notice.action_failed.title', surface: hold.name, logPrefix: 'Terminal:' });
        }
        if (controller._historyGate !== hold || controller._connGen !== hold.gen) return;
        if (typeof controller._navCurrent === 'function' && !controller._navCurrent('history')) return;
        discard(controller, 'session-gone');
        if (!controller.sessionActive || controller.isReconnecting) return;
        if (controller.ws) {
            controller._intentionalClose = true;
            controller.ws.close();
        }
        global.TerminalPageOwner?.declareGone(controller, hold.name);
    }

    async function onHistory(controller, hold, b64) {
        if (b64 && b64.gone) return sessionGone(controller, hold, b64.gone);
        var outcome = 'nothing';
        try {
            if (valid(controller, hold) && b64 && global.TerminalScrollbackPaint) {
                outcome = await global.TerminalScrollbackPaint.paint(controller, b64, 'rejoin', {
                    stillValid: function () { return valid(controller, hold); },
                    replay: function () {
                        var grids = hold.grids.splice(0);
                        var shown = hold.frames.splice(0, hold.shown).map(function (bytes, i) {
                            return { bytes: bytes, cols: grids[i].cols, rows: grids[i].rows };
                        });
                        hold.shown = 0;
                        hold.wrote = true;
                        return shown;
                    }
                });
            }
        } catch (err) {
            console.warn('Terminal: history paint failed, continuing without it:', err);
        }
        if (!hold.on || controller._historyGate !== hold) {
            if (hold.unpainted && outcome !== 'painted') followUp(controller, hold, b64);
            return;
        }
        if (valid(controller, hold)) {
            release(controller, 'history ' + outcome);
            if (outcome !== 'painted') followUp(controller, hold, b64);
        } else discard(controller, 'stale connection or navigation');
    }

    function begin(controller, pending, opts) {
        discard(controller, 'a new hold begins');
        var hold = {
            on: true, gen: controller._connGen, frames: [], grids: [], bytes: 0, shown: 0, direct: true, wrote: false, timer: null,
            nav: controller._navToken, unpainted: false,
            name: typeof controller._currentTmuxName === 'function' ? controller._currentTmuxName() : null,
            sid: typeof controller._sessionId === 'function' ? controller._sessionId() : null
        };
        controller._historyGate = hold;
        var ms = opts && opts.holdMs > 0 ? opts.holdMs : HISTORY_HOLD_MS;
        hold.timer = setTimeout(function () {
            if (controller._historyGate === hold) {
                hold.unpainted = true;
                release(controller, 'bound ' + ms + ' ms');
            }
        }, ms);
        Promise.resolve(pending).then(function (b64) {
            return onHistory(controller, hold, b64);
        }, function () {
            return onHistory(controller, hold, null);
        });
    }

    global.TerminalHistoryGate = {
        HELD_MAX_BYTES: HELD_MAX_BYTES,
        HISTORY_HOLD_MS: HISTORY_HOLD_MS,
        begin: begin,
        holding: holding,
        offer: offer,
        release: release,
        discard: discard,
        drained: drained
    };
}(typeof window !== 'undefined' ? window : globalThis));

console.log('[TerminalHistoryGate Module] Exported as window.TerminalHistoryGate');
