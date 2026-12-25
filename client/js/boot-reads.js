(function (root) {
    'use strict';

    if (!root.API || !root.Auth || !root.Auth.isAuthenticated()) return;
    for (const read of [root.API.checkAuthStatus(), root.API.call('/preferences')]) {
        read.catch(() => {  });
    }
})(typeof window !== 'undefined' ? window : globalThis);
