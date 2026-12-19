/* there is nothing */

console.log('[SlashCommandsBoot Module] Loading...');

(function (global) {
    'use strict';

    /** @type {string|null} The directory the loaded palette belongs to. */
    var loadedFor = null;

    /** @type {string|null} The directory an in-flight fetch is for. */
    var loadingFor = null;

    /** @type {Promise|null} The in-flight fetch, so a second call can join. */
    var inFlight = null;

    var palettes = new Map();

    var MAX_PALETTES = 8;

    var lastScope = null;

    var watching = false;
    var subscribing = false;

    var refreshDelayMs = 3000;
    var refreshTimer = null;
    var firstPushAt = 0;

    var MAX_REFRESH_WAIT_MS = 15000;

    var requestSeq = 0;

    function insert(command, ticket) {
        if (global.TerminalController) {
            global.TerminalController.insertText(command, ticket);
        }
    }

    function start(workingDir, agentType) {
        var modal = global.SlashCommandsModal;
        if (!modal) return;
        var folder = workingDir || null;
        var dir = agentType ? (folder || '') + '\u0001' + agentType : folder;
        lastScope = { folder: folder, agentType: agentType || null };

        if (modal.loaded && loadedFor === dir) {
            supersede(modal);
            return;
        }

        if (palettes.has(dir) && typeof modal.adoptGroups === 'function') {
            supersede(modal);
            modal.adoptGroups(palettes.get(dir), folder, dir);
            loadedFor = dir;
            return;
        }

        if (inFlight && loadingFor === dir) {
            return;
        }

        var mine = ++requestSeq;
        loadingFor = dir;
        var started;
        try {
            started = Promise.resolve(modal.init(insert, folder, agentType || null, dir));
        } catch (err) {
            if (mine === requestSeq) loadingFor = null;
            console.warn('[slash-commands] palette could not be started', err);
            return;
        }
        inFlight = started
            .then(function (result) {
                if (mine !== requestSeq) return;
                var answered = !result || result.ok !== false;
                if (answered) loadedFor = dir;
                if (result && result.ok === true && result.committed === true && result.scopeKey === dir && Array.isArray(result.groups)) {
                    palettes.delete(dir);
                    palettes.set(dir, result.groups);
                    if (palettes.size > MAX_PALETTES) palettes.delete(palettes.keys().next().value);
                }
            })
            .catch(function (err) {
                if (mine === requestSeq) loadedFor = null;
                console.warn('[slash-commands] palette unavailable for now', err);
            })
            .then(function () {
                if (mine !== requestSeq) return;
                inFlight = null;
                loadingFor = null;
            });
        watchLocalSkills();
    }

    function supersede(modal) {
        requestSeq += 1;
        inFlight = null;
        loadingFor = null;
        if (typeof modal.cancelPending === 'function') modal.cancelPending();
    }

    function watchLocalSkills() {
        if (watching) return;
        var push = global.ResourcePush;
        if (!push || typeof push.pushOrPoll !== 'function') return;
        watching = true;
        subscribing = true;
        try {
            push.pushOrPoll(onSkillsChanged, 10 * 60 * 1000, ['local_skills', 'catalog']);
        } finally {
            subscribing = false;
        }
    }

    function onSkillsChanged() {
        if (subscribing) return;
        palettes.clear();
        loadedFor = null;
        var modal = global.SlashCommandsModal;
        if (modal) supersede(modal);
        var now = Date.now();
        if (refreshTimer === null) firstPushAt = now;
        else clearTimeout(refreshTimer);
        var wait = Math.max(0, Math.min(refreshDelayMs, firstPushAt + MAX_REFRESH_WAIT_MS - now));
        refreshTimer = setTimeout(function () {
            refreshTimer = null;
            if (lastScope) start(lastScope.folder, lastScope.agentType);
        }, wait);
    }

    // that does nothing

    function state() {
        return { loadedFor: loadedFor, loading: inFlight !== null, held: palettes.size };
    }

    function setRefreshDelay(ms) {
        refreshDelayMs = ms;
    }

    global.SlashCommandsBoot = {
        start: start,
        state: state,
        setRefreshDelay: setRefreshDelay
    };
}(typeof window !== 'undefined' ? window : globalThis));

console.log('[SlashCommandsBoot Module] Exported as window.SlashCommandsBoot');
