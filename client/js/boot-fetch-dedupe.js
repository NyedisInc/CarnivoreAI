(function (root) {
    'use strict';

    const BOOT_WINDOW_MS = 8000;
    const BOOT_REUSE_MS = 1500;

    const READ_POSTS = ['/stats/query', '/stats/query-batch', '/ui/activity', '/catalog/refresh'];

    const ABOUT = new Map(Object.entries({
        'session.progress': [], 'session.bell': [], 'perf.sample': [], pong: [], 'events.open': [], 'events.closed': [],
        'session.status': ['session'], 'listing.delta': ['session'], 'timeline.delta': ['session'], 'session.note.changed': ['session'],
        pane_facts: ['session'], git_status: ['session'], session_usage: ['session'], session_timeline: ['session'], timeline: ['session'],
        session_tasks: ['session', 'cplug'],
        'stats.changed': ['stats'], 'stats.tripwire': ['stats'], stats_feed: ['stats'], machine_stats: ['machine-stats'], server_log: ['server-log'],
        cplugs: ['cplug'], cplug_slots: ['cplug'],
        pack_machines: ['pack', 'computers'], computers: ['pack', 'computers'], pack_global_sync: ['pack'], pack_cpu: ['pack'],
    }));

    let clock = () => Date.now();
    let windowMs = BOOT_WINDOW_MS;
    let reuseMs = BOOT_REUSE_MS;
    let startedAt = clock();
    let pageLoading = false;
    let loadedAt = 0;
    if (root.document && root.document.readyState === 'loading') {
        pageLoading = true;
        root.document.addEventListener('DOMContentLoaded', () => { pageLoading = false; loadedAt = clock(); }, { once: true });
    }
    const flights = new Map();
    armSweep();

    function armSweep() {
        if (typeof setTimeout !== 'function') return;
        const timer = setTimeout(clear, windowMs + reuseMs + 50);
        if (timer && typeof timer.unref === 'function') timer.unref();
    }

    function isOpen() {
        return clock() - startedAt < windowMs;
    }

    function clear() {
        flights.clear();
    }

    function scopeOf(key) {
        const m = /\/api\/v1\/([^/?#]+)/.exec(key);
        return m ? m[1] : null;
    }

    function clearFor(key) {
        const scope = scopeOf(key);
        if (scope === null) return clear();
        for (const k of [...flights.keys()]) if (scopeOf(k) === scope || scopeOf(k) === null) flights.delete(k);
    }

    function changesNothing(key, method) {
        return method === 'POST' && READ_POSTS.includes(key.replace(/^.*\/api\/v1/, '').replace(/[?#].*$/, ''));
    }

    function kindsOf(notice) {
        const topics = notice.type === 'resources.changed' && Array.isArray(notice.topics) ? notice.topics : [];
        return topics.length ? topics.map((topic) => String(topic).split(':')[0]) : [notice.type];
    }

    function forget(kinds, before) {
        for (const kind of kinds) {
            const about = ABOUT.get(kind);
            for (const [key, entry] of [...flights]) {
                const scope = scopeOf(key);
                if (entry.sentAt <= before && (!about || scope === null || about.some((name) => scope.startsWith(name)))) flights.delete(key);
            }
        }
    }

    function heard(frame) {
        if (frame.type !== 'events.hello') return forget(kindsOf(frame), clock());
        if (!Array.isArray(frame.recent)) return clear();
        for (const notice of frame.recent) forget(kindsOf(notice), clock() - notice.age_ms);
    }

    function copyOf(value) {
        if (value === null || typeof value !== 'object') return value;
        const tag = Object.prototype.toString.call(value);
        if (tag !== '[object Object]' && tag !== '[object Array]') return value;
        return JSON.parse(JSON.stringify(value));
    }

    function share(key, start) {
        let entry = flights.get(key);
        if (entry && entry.doneAt !== null && !pageLoading && clock() - Math.max(entry.doneAt, loadedAt) >= reuseMs) {
            flights.delete(key);
            entry = undefined;
        }
        let isFirst = false;
        if (!entry) {
            let flight;
            const sentAt = clock();
            try {
                flight = Promise.resolve(start());
            } catch (err) {
                flight = Promise.reject(err);
            }
            const mine = { flight, sentAt, doneAt: null };
            flight.then(() => { mine.doneAt = clock(); }, () => { if (flights.get(key) === mine) flights.delete(key); });
            flights.set(key, mine);
            entry = mine;
            isFirst = true;
        }
        return isFirst ? entry.flight : entry.flight.then(copyOf);
    }

    function run(key, init, start) {
        const options = init || {};
        const method = String(options.method || 'GET').toUpperCase();
        if (method !== 'GET') {
            if (!changesNothing(key, method)) clearFor(key);
            return start();
        }
        const isTerminalHistory = key.includes('include_scrollback=');
        if (!isOpen() || isTerminalHistory || options.body || options.signal || options.headers) return start();
        return share(key, start);
    }

    function configure(opts) {
        const o = opts || {};
        if (typeof o.now === 'function') clock = o.now;
        if (typeof o.windowMs === 'number') windowMs = o.windowMs;
        if (typeof o.reuseMs === 'number') reuseMs = o.reuseMs;
        startedAt = clock();
        clear();
    }

    root.BootFetchDedupe = { run, share, heard, clear, clearFor, isOpen, configure, BOOT_WINDOW_MS, BOOT_REUSE_MS };
})(typeof window !== 'undefined' ? window : globalThis);
