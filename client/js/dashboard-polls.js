/* the home screen */
(function () {
    'use strict';

    var CONSUMER_SCREEN_IDS = ['launchpad-screen', 'terminal-screen'];

    function bundle() {
        var found = globalThis.CloudeWeb;
        return found
            && typeof found.resumeHomePolls === 'function'
            && typeof found.pauseHomePolls === 'function'
            ? found
            : null;
    }

    function wanted() {
        for (var i = 0; i < CONSUMER_SCREEN_IDS.length; i += 1) {
            var screen = document.getElementById(CONSUMER_SCREEN_IDS[i]);
            if (screen && screen.classList.contains('active')) return true;
        }
        return false;
    }

    var resumedFor = null;
    var resumedApp = null;

    function resumeKey() {
        var up = CONSUMER_SCREEN_IDS.filter(function (id) {
            var screen = document.getElementById(id);
            return !!screen && screen.classList.contains('active');
        });
        var store = globalThis.localStorage;
        return up.join(',') + '|' + ((store && store.getItem('claude_tunnel_token')) || '');
    }

    function sync() {
        var app = bundle();
        if (!app) return;
        try {
            var now = wanted() ? resumeKey() : null;
            if (now === null) app.pauseHomePolls();
            else if (now !== resumedFor || app !== resumedApp) app.resumeHomePolls();
            resumedFor = now;
            resumedApp = app;
        } catch (err) {
            console.warn('[DashboardPolls] the bundle refused a poll change', err);
        }
    }

    globalThis.DashboardPolls = {
        sync: sync,
        wanted: wanted,
        CONSUMER_SCREEN_IDS: CONSUMER_SCREEN_IDS,
    };
})();
