
console.log('[TerminalScrollbackPaint Module] Loading...');

(function (global) {
    'use strict';

    function decodeCapture(b64) {
        var bin = atob(b64);
        var bytes = new Uint8Array(bin.length);
        for (var i = 0; i < bin.length; i++) {
            bytes[i] = bin.charCodeAt(i) & 0xff;
        }
        return bytes;
    }

    var REPLAY_OSC = 7791;

    function readView(term) {
        var buf = term.buffer && term.buffer.active;
        if (!buf) return null;
        var view = { up: buf.baseY - buf.viewportY, sel: null };
        var at = term.hasSelection && term.hasSelection() && term.getSelectionPosition();
        if (at) {
            view.sel = { x: at.start.x, fromEnd: buf.length - at.start.y, text: term.getSelection(),
                length: (at.end.y - at.start.y) * term.cols + at.end.x - at.start.x };
        }
        return view;
    }

    function restoreView(controller, view) {
        var term = controller.term;
        if (view && view.up > 0) term.scrollToLine(Math.max(0, term.buffer.active.baseY - view.up));
        else if (typeof controller._forceScrollToBottom === 'function') controller._forceScrollToBottom();
        if (!view || !view.sel) return;
        term.select(view.sel.x, Math.max(0, term.buffer.active.length - view.sel.fromEnd), view.sel.length);
        if (term.getSelection() !== view.sel.text) term.clearSelection();
    }

    /* from the first */
    function repaintUnder(controller, history, frames) {
        var term = controller.term;
        var view = null;
        var grid = null;
        var end = { parts: [] };
        var steps = [];
        frames.forEach(function (frame) {
            var last = steps[steps.length - 1];
            if (!last || last.cols !== frame.cols || last.rows !== frame.rows) {
                last = { cols: frame.cols, rows: frame.rows, parts: [] };
                steps.push(last);
            }
            last.parts.push(frame.bytes);
        });
        steps.push(end);
        var onto = function (step) {
            if (!grid || term.cols !== grid.cols || term.rows !== grid.rows) return;
            grid = { cols: step.cols, rows: step.rows };
            if (term.cols === grid.cols && term.rows === grid.rows) return;
            if (global.TerminalProvider) global.TerminalProvider.wrap(term).clearRenderer();
            term.resize(grid.cols, grid.rows);
        };
        term.write('', function () {
            view = readView(term);
            grid = { cols: term.cols, rows: term.rows };
            end.cols = term.cols;
            end.rows = term.rows;
            onto(steps[0]);
        });
        var stdinOff = term.options && term.options.disableStdin;
        var quiet = term.parser && term.parser.registerOscHandler(REPLAY_OSC, function () {
            term.options.disableStdin = true;
            return true;
        });
        var head = new TextEncoder().encode('\x1bc\x1b]' + REPLAY_OSC + ';\x07\x1b[?1049l\x1b[2J\x1b[H');
        steps[0].parts.unshift(head, history);
        steps.slice(0, -1).forEach(function (step, i) {
            var all = new Uint8Array(step.parts.reduce(function (n, part) { return n + part.length; }, 0));
            step.parts.reduce(function (at, part) { all.set(part, at); return at + part.length; }, 0);
            term.write(all, function () {
                onto(steps[i + 1]);
                if (steps[i + 1] !== end) return;
                if (quiet) {
                    quiet.dispose();
                    term.options.disableStdin = stdinOff;
                }
                restoreView(controller, view);
            });
        });
    }

    async function paint(controller, b64, what, opts) {
        if (controller) global.TerminalReadiness?.recordPrepaint?.(controller, null);
        if (!controller || !controller.term || !b64) return 'nothing';
        var connection = controller._connGen;
        var clearScrollback = !!(opts && opts.clearScrollback);

        var still = typeof controller._containerEl === 'function'
            && global.TerminalReadiness?.unmoved?.(controller, controller._containerEl());
        var frames = still || !global.TerminalLayoutWait ? 0
            : await global.TerminalLayoutWait.settleFrames(2);

        if (opts && typeof opts.stillValid === 'function' && !opts.stillValid()) return 'stale';

        var measured = fitBeforePaint(controller, what);
        if (what === 'adopt' || what === 'rejoin') {
            global.TerminalReadiness?.recordPrepaint?.(controller, measured, frames, connection);
        }

        try {
            var bytes = decodeCapture(b64);
            global.TerminalFont?.observeOutput?.(bytes);
            var shown = opts && typeof opts.replay === 'function' ? opts.replay() : null;
            if (shown && shown.length) {
                global.SwitchTiming?.mark('history_ms', controller);
                repaintUnder(controller, bytes, shown);
            } else {
                controller.term.write((clearScrollback ? '\x1b[3J' : '')
                    + '\x1b[?1049l\x1b[2J\x1b[H');
                global.SwitchTiming?.mark('history_ms', controller);
                controller.term.write(bytes, function () {
                    if (typeof controller._forceScrollToBottom === 'function') {
                        controller._forceScrollToBottom();
                    }
                });
            }
            console.log('Terminal: painted ' + bytes.length + ' bytes of '
                + (what || 'session') + ' scrollback');
            return 'painted';
        } catch (err) {
            console.warn('Terminal: ' + (what || 'session')
                + ' scrollback paint failed, continuing without it:', err);
            return 'decode_failed';
        }
    }

    function fitBeforePaint(controller, what) {
        var metrics = global.TerminalMetrics;
        if (metrics && typeof metrics.guardedFit === 'function') {
            var r = metrics.guardedFit(controller._sizedBy || controller);
            if (!r.fitted) {
                console.warn('Terminal: pre-paint fit skipped, reason=' + r.reason
                    + ' path=' + (what || 'session'));
            }
            return r;
        }
        try {
            if (controller.fitAddon && typeof controller.fitAddon.fit === 'function') {
                controller.fitAddon.fit();
                return { fitted: true, reason: 'unguarded' };
            }
        } catch (err) {
            console.warn('pre-paint fit failed (continuing):', err);
        }
        return { fitted: false, reason: 'fit-failed' };
    }

    global.TerminalScrollbackPaint = {
        paint: paint,
        decodeCapture: decodeCapture
    };
}(typeof window !== 'undefined' ? window : globalThis));

console.log('[TerminalScrollbackPaint Module] Exported as window.TerminalScrollbackPaint');
