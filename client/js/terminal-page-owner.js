(function () {
    'use strict';

    function isPageOwner(role) {
        return !!(role && role.pageOwner === true);
    }

    function declareGone(controller, tmuxName) {
        controller.sessionActive = false;
        controller.stopReconnecting();
        controller.updateStatus(globalThis.CloudeTr('terminal.status.session_ended'), 'error');
        if (!isPageOwner(controller._role)) return;
        window.dispatchEvent(new CustomEvent('cloude:primary-session-gone', { detail: { tmuxName } }));
    }

    window.TerminalPageOwner = {
        isPageOwner: isPageOwner,
        declareGone: declareGone
    };
})();
