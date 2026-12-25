
console.log('[NavigationGeneration Module] Loading...');

(function () {
    'use strict';

    var generation = 0;

    var currentTarget = null;

    var lastGesture = 0;

    function begin(target, options) {
        generation += 1;
        if (options && options.gesture === true) lastGesture = generation;
        currentTarget = describeTarget(target);
        if (window.SwitchTiming) window.SwitchTiming.begin(generation, currentTarget, !!(options && options.gesture === true));
        announceBegin(!!(options && options.gesture === true));
        return generation;
    }

    /* at the gesture */
    function announceBegin(gesture) {
        if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
            window.dispatchEvent(new CustomEvent('carnivore:navigation-begin', { detail: { gesture: gesture } }));
        }
    }

    function claim() {
        lastGesture = generation;
    }

    function current() {
        return generation;
    }

    function isCurrent(token) {
        return typeof token === 'number' && token === generation;
    }

    function gestureSince(token) {
        return typeof token === 'number' && lastGesture > token;
    }

    function keep(token, what) {
        if (isCurrent(token)) return true;
        console.debug(
            '[nav] dropped ' + (what || 'work') + ' from a superseded navigation',
            { token: token, current: generation, target: currentTarget }
        );
        return false;
    }

    function describeTarget(target) {
        if (target == null) return null;
        if (typeof target === 'string') return target;
        if (typeof target === 'object') {
            var inner = (target.session && typeof target.session === 'object')
                ? target.session
                : target;
            return String(target.tmux_session || inner.tmux_session
                || inner.id || inner.name || '[object]');
        }
        return String(target);
    }

    window.NavigationGeneration = {
        begin: begin,
        claim: claim,
        current: current,
        isCurrent: isCurrent,
        gestureSince: gestureSince,
        keep: keep
    };
})();

console.log('[NavigationGeneration Module] Exported as window.NavigationGeneration');
