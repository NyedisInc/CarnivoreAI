(function (root) {
    'use strict';

    const TITLE_ITEMS = 5;

    function words(key, params) {
        return typeof root.CloudeTr === 'function' ? root.CloudeTr(key, params) : key;
    }

    function label(row) {
        const list = row && row.stuck;
        if (!Array.isArray(list) || list.length === 0) return null;
        const lines = [words('session.stuck.title', null)];
        list.slice(0, TITLE_ITEMS).forEach(function (entry) {
            const kind = words('session.stuck.kind.' + String(entry && entry.kind != null ? entry.kind : ''), null);
            const detail = entry && typeof entry.detail === 'string' ? entry.detail : '';
            lines.push(detail ? words('session.stuck.item', { kind: kind, detail: detail }) : words('session.stuck.item_bare', { kind: kind }));
        });
        if (list.length > TITLE_ITEMS) lines.push(words('session.stuck.more', { count: list.length - TITLE_ITEMS }));
        return lines.join('\n');
    }

    function escapeAttr(value) {
        return String(value).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/'/g, '&#39;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }

    function html(text, session) {
        if (!text) return '';
        const safe = escapeAttr(text);
        const owner = session ? ' data-stuck-session="' + escapeAttr(session) + '"' : '';
        return '<span' + ' class="stuck-mark" role="img" title="' + safe + '" aria-label="' + safe + '"' + owner + '></span>';
    }

    root.StuckMark = { label: label, html: html };
})(typeof globalThis !== 'undefined' ? globalThis : window);
