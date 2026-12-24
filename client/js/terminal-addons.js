
console.log('[TerminalAddons Module] Loading...');

(function (global) {
    'use strict';

    var WEBGL_CONTEXT_CAP = 16;

    var REARM_MIN_INTERVAL_MS = 5000;

    var MAX_REARMS = 2;

    var records = [];
    var passTimer = null;
    var focusTimer = null;
    var listening = false;

    function liveCount() {
        var n = 0;
        for (var i = 0; i < records.length; i += 1) if (records[i].live) n += 1;
        return n;
    }

    function canvasesOf(term) {
        var el = term.element;
        return el && typeof el.querySelectorAll === 'function' ? Array.prototype.slice.call(el.querySelectorAll('canvas')) : [];
    }

    function loseContext(canvas) {
        if (!canvas) return;
        try {
            var gl = canvas.getContext('webgl2');
            var ext = gl && gl.getExtension('WEBGL_lose_context');
            if (ext && !gl.isContextLost()) ext.loseContext();
        } catch (err) {  }
    }

    function attach(rec) {
        var addon = new WebglAddon.WebglAddon();
        var before = canvasesOf(rec.term);
        rec.term.loadAddon(addon);
        var added = canvasesOf(rec.term).filter(function (c) { return before.indexOf(c) < 0; });
        rec.addon = addon;
        rec.live = true;
        if (rec.holder) rec.holder._webglAddon = addon;
        var released = false;
        function release() {
            if (released) return false;
            released = true;
            if (rec.addon === addon) {
                rec.addon = null;
                rec.live = false;
                if (rec.holder && rec.holder._webglAddon === addon) rec.holder._webglAddon = null;
            }
            return true;
        }
        var dispose = addon.dispose;
        addon.dispose = function () {
            var result = dispose.apply(addon, arguments);
            added.forEach(loseContext);
            if (release()) { if (!rec.released) rec.retired = true; schedulePass(); }
            return result;
        };
        addon.onContextLoss(function () {
            console.warn('Terminal: WebGL context lost - disposing addon, '
                + 'falling back to DOM renderer');
            release();
            rec.lastAt = Date.now();
            try { addon.dispose(); } catch (err) {  }
        });
        return addon;
    }

    function loadWebgl(term, holder) {
        var rec = { term: term, holder: holder || null, addon: null, live: false,
            rearms: 0, retired: false, released: false, lastAt: -Infinity };
        prune();
        var addon = null;
        if (makeRoom(isPainted(term.element, global.document))) {
            try {
                addon = attach(rec);
            } catch (err) {
                console.warn('Terminal: WebGL addon unavailable - using DOM renderer', err);
                return null;
            }
        } else {
            rec.released = true;
        }
        records.push(rec);
        listenOnce();
        redrawWhenPaintedAgain(term, rec);
        return addon;
    }

    function makeRoom(painted) {
        if (liveCount() < WEBGL_CONTEXT_CAP) return true;
        if (!painted) return false;
        for (var i = 0; i < records.length && liveCount() >= WEBGL_CONTEXT_CAP; i += 1) {
            var other = records[i];
            if (!other.live || !other.addon || isPainted(other.term.element, global.document)) continue;
            other.released = true;
            try { other.addon.dispose(); } catch (err) {  }
        }
        return liveCount() < WEBGL_CONTEXT_CAP;
    }

    var UNPAINTED_POLL_MS = 100;

    function isPainted(el, doc) {
        if (!el || !el.isConnected) return false;
        if (doc && doc.visibilityState === 'hidden') return false;
        if (global.CarnivoreWindowHidden === true) return false;
        if (typeof el.checkVisibility === 'function') {
            return el.checkVisibility({ visibilityProperty: true, contentVisibilityAuto: true });
        }
        var view = el.ownerDocument && el.ownerDocument.defaultView;
        if (!view || typeof view.getComputedStyle !== 'function') return true;
        var style = view.getComputedStyle(el);
        return style.visibility !== 'hidden' && style.display !== 'none';
    }

    function redrawWhenPaintedAgain(term, rec) {
        if (!term || typeof term.onRender !== 'function') return;
        var doc = global.document;
        var dirty = false;
        var pollTimer = null;
        var redrawTimer = null;
        var cachedPainted = null;
        var canObserveTransitions = !!(doc && doc.body && typeof global.MutationObserver === 'function');
        var bodyObserver = null;

        function invalidate() {
            cachedPainted = null;
            if (!term.element || !term.element.isConnected) {
                teardown();
                return;
            }
            if (dirty && checkPainted()) {
                scheduleRedraw();
            } else if (!dirty && rec && !rec.live && !rec.retired && checkPainted()) {
                schedulePass();
            }
        }

        function checkPainted() {
            var el = term.element;
            if (!el || !el.isConnected) return false;
            if (doc && doc.visibilityState === 'hidden') return false;
            if (global.CarnivoreWindowHidden === true) return false;
            if (!canObserveTransitions || !el.ownerDocument) {
                return isPainted(el, doc);
            }
            if (cachedPainted === null || cachedPainted === false) {
                cachedPainted = isPainted(el, doc);
            }
            return cachedPainted;
        }

        if (rec) rec._notifyPainted = invalidate;

        function teardown() {
            if (bodyObserver) {
                bodyObserver.disconnect();
                bodyObserver = null;
            }
            if (doc && typeof doc.removeEventListener === 'function') {
                doc.removeEventListener('visibilitychange', invalidate);
            }
            if (typeof global.removeEventListener === 'function') {
                global.removeEventListener('focus', invalidate);
                global.removeEventListener('blur', invalidate);
                global.removeEventListener('carnivore:window-hidden', invalidate);
            }
        }

        if (canObserveTransitions) {
            if (typeof doc.addEventListener === 'function') {
                doc.addEventListener('visibilitychange', invalidate);
            }
            if (typeof global.addEventListener === 'function') {
                global.addEventListener('focus', invalidate);
                global.addEventListener('blur', invalidate);
                global.addEventListener('carnivore:window-hidden', invalidate);
            }
            try {
                bodyObserver = new global.MutationObserver(invalidate);
                bodyObserver.observe(doc.body, { attributes: true, attributeFilter: ['class', 'data-menu-page'] });
            } catch (err) {
                canObserveTransitions = false;
            }
        }

        function redraw() {
            redrawTimer = null;
            if (!term.element || !term.element.isConnected) { teardown(); return; }
            if (rec && !rec.live) { schedulePass(); return; }
            term.refresh(0, term.rows - 1);
        }

        function scheduleRedraw() {
            dirty = false;
            if (redrawTimer === null) redrawTimer = setTimeout(redraw, UNPAINTED_POLL_MS);
        }

        function poll() {
            pollTimer = null;
            if (!term.element || !term.element.isConnected) { teardown(); return; }
            if (isPainted(term.element, doc)) {
                cachedPainted = true;
                scheduleRedraw();
                return;
            }
            pollTimer = setTimeout(poll, UNPAINTED_POLL_MS);
        }

        term.onRender(function () {
            if (!checkPainted()) {
                dirty = true;
                if (!canObserveTransitions && pollTimer === null) {
                    pollTimer = setTimeout(poll, UNPAINTED_POLL_MS);
                }
            } else if (dirty) {
                scheduleRedraw();
            } else if (rec && !rec.live && !rec.retired) {
                schedulePass();
            }
        });
    }

    function prune() {
        records = records.filter(function (rec) {
            return rec.live || (!rec.retired && rec.term.element && rec.term.element.isConnected);
        });
    }

    function rearm(rec) {
        if (rec.live || rec.retired) return false;
        if (!rec.released && rec.rearms >= MAX_REARMS) return false;
        if (!isPainted(rec.term.element, global.document)) return false;
        if (!makeRoom(true)) return false;
        if (!rec.released && Date.now() - rec.lastAt < REARM_MIN_INTERVAL_MS) return false;
        if (!rec.released) rec.rearms += 1;
        rec.released = false;
        rec.lastAt = Date.now();
        try {
            attach(rec);
        } catch (err) {
            console.warn('Terminal: WebGL re-arm failed - staying on the DOM renderer', err);
            return false;
        }
        rec.term.refresh(0, rec.term.rows - 1);
        return true;
    }

    function runPass() {
        passTimer = null;
        prune();
        for (var i = 0; i < records.length; i += 1) rearm(records[i]);
    }

    function schedulePass() {
        if (passTimer === null) passTimer = setTimeout(runPass, UNPAINTED_POLL_MS);
    }

    function refreshLive() {
        focusTimer = null;
        for (var i = 0; i < records.length; i += 1) {
            var rec = records[i];
            if (rec.live && isPainted(rec.term.element, global.document)) {
                rec.term.refresh(0, rec.term.rows - 1);
            }
        }
    }

    function listenOnce() {
        if (listening) return;
        listening = true;
        if (typeof global.addEventListener === 'function') {
            global.addEventListener('focus', function () {
                if (focusTimer === null) focusTimer = setTimeout(refreshLive, UNPAINTED_POLL_MS);
                schedulePass();
            });
        }
        var doc = global.document;
        if (doc && typeof doc.addEventListener === 'function') {
            doc.addEventListener('visibilitychange', schedulePass);
        }
    }

    function loadUnicode11(term) {
        try {
            term.loadAddon(new Unicode11Addon.Unicode11Addon());
            term.unicode.activeVersion = '11';
        } catch (err) {
            console.warn('Unicode11 addon not available', err);
        }
    }

    function notifyPainted(term) {
        if (!term) return;
        for (var i = 0; i < records.length; i += 1) {
            if (records[i].term === term) {
                if (typeof records[i]._notifyPainted === 'function') records[i]._notifyPainted();
                return;
            }
        }
    }

    global.TerminalAddons = {
        loadWebgl: loadWebgl,
        loadUnicode11: loadUnicode11,
        isPainted: isPainted,
        notifyPainted: notifyPainted,
        UNPAINTED_POLL_MS: UNPAINTED_POLL_MS,
        WEBGL_CONTEXT_CAP: WEBGL_CONTEXT_CAP,
        REARM_MIN_INTERVAL_MS: REARM_MIN_INTERVAL_MS,
        MAX_REARMS: MAX_REARMS,
    };
}(typeof window !== 'undefined' ? window : globalThis));

console.log('[TerminalAddons Module] Exported as window.TerminalAddons');
