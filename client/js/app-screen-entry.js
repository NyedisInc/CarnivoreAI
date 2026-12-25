(function () {
    'use strict';

    function revealAuthedChrome(app) {
        app.logoutBtn.classList.remove('hidden');
        if (app.settingsBtn) app.settingsBtn.classList.remove('hidden');
        if (app.configEditorBtn) app.configEditorBtn.classList.remove('hidden');
        if (app.sessionNotesBtn) app.sessionNotesBtn.classList.remove('hidden');
    }

    function tmuxNameOf(session, inner) {
        return (session && (session.tmux_session || session.name))
            || (inner && (inner.tmux_session || inner.name))
            || null;
    }

    function paintSessionChrome(app, session, inner, cameFromTerminal) {
        var sessionName = tmuxNameOf(session, inner);
        window.ThemeNavigation.applyForSession(session, sessionName);
        app._syncSessionUrl(sessionName, cameFromTerminal);
        if (window.SessionSidebar) {
            var activeSid = (inner && inner.id) || (session && session.id) || null;
            window.SessionSidebar.show();
            window.SessionSidebar.setActiveSession(activeSid, sessionName);
        }
        paintIdentity(session, inner, sessionName);
        return sessionName;
    }

    function paintIdentity(session, inner, sessionName) {
        var label = (session && session.label) || (inner && inner.label) || null;
        setHeaderIdentity({
            icon: 'cloude',
            title: sessionDisplayName({ label: label, name: sessionName }) || 'session'
        });
        setPageTitle({ label: label, name: sessionName });
    }

    /* the pushed listing */
    function catchUp(info, was, full, nav) {
        if (!full) return;
        var newer = function (key) {
            return info[key] === was[key] && (full[key] || null) !== (was[key] || null);
        };
        var renamed = newer('label');
        var pinned = newer('pinned_theme');
        if (!renamed && !pinned) return;
        [info, info.session].forEach(function (level) {
            if (!level) return;
            if (renamed) level.label = full.label;
            if (pinned) level.pinned_theme = full.pinned_theme;
        });
        if (!window.TerminalController || window.TerminalController._currentSession !== info) return;
        if (window.NavigationGeneration && !window.NavigationGeneration.isCurrent(nav)) return;
        var name = tmuxNameOf(info, info.session);
        if (renamed) paintIdentity(info, info.session, name);
        var themes = window.Themes;
        if (pinned && themes && themes.resolveTerminalThemeId() === themes.resolveTerminalThemeId({ pinnedTheme: was.pinned_theme })) {
            window.ThemeNavigation.applyForSession(info, name);
        }
    }

    function paletteScope(session, inner) {
        return {
            workingDir: (inner && inner.working_dir) || (session && session.working_dir) || null,
            agentType: (session && session.agent_type) || (inner && inner.agent_type) || null
        };
    }

    function whenBound(run, ms) {
        var timer = null;
        var once = function () {
            clearTimeout(timer);
            window.removeEventListener('cloude:primary-session-bound', once);
            run();
        };
        window.addEventListener('cloude:primary-session-bound', once);
        timer = setTimeout(once, ms);
    }

    async function enterTerminal(app, session, inner, what, connect) {
        var nav = window.NavigationGeneration
            ? window.NavigationGeneration.current() : null;
        if (window.Router && typeof window.Router.clearError === 'function') {
            window.Router.clearError(nav);
        }
        var cameFromTerminal = app.currentScreen === 'terminal';
        app.hideAllScreens();
        document.getElementById('terminal-screen').classList.add('active');
        if (!cameFromTerminal) window.TerminalReadiness?.forgetLayout?.(window.TerminalController);
        revealAuthedChrome(app);
        app.currentScreen = 'terminal';
        window.ScreenChrome.apply('terminal');
        app._placeStatusLight('terminal');
        paintSessionChrome(app, session, inner, cameFromTerminal);

        if (!window.TerminalController.term) {
            await window.TerminalController.init();
        }
        if (window.SlashCommandsBoot) {
            var palette = paletteScope(session, inner);
            window.SlashCommandsBoot.start(palette.workingDir, palette.agentType);
        }
        if (window.NavigationGeneration
            && !window.NavigationGeneration.keep(nav, what)) return;
        connect(nav);
        if (window.TerminalPrimaryHold) {
            window.TerminalPrimaryHold.navigatedTo([session && session.id, inner && inner.id, tmuxNameOf(session, inner)]);
        }
        app.focusTerminal([session && session.id, inner && inner.id, tmuxNameOf(session, inner)], cameFromTerminal ? whenBound : setTimeout);
    }

    window.AppScreenEntry = {
        revealAuthedChrome: revealAuthedChrome,
        enterTerminal: enterTerminal,
        catchUp: catchUp,
        paletteScope: paletteScope,
    };
})();
