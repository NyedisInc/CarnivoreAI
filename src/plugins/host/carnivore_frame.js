(function () {
  'use strict';
  var nonce = null;

  function isField(el) {
    if (!el || !el.tagName) return false;
    var tag = el.tagName.toLowerCase();
    return tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable === true;
  }

  function canScroll(el, dx, dy) {
    var style = window.getComputedStyle(el);
    var vertical = dy !== 0 && /(auto|scroll)/.test(style.overflowY) && el.scrollHeight > el.clientHeight;
    var horizontal = dx !== 0 && /(auto|scroll)/.test(style.overflowX) && el.scrollWidth > el.clientWidth;
    return vertical || horizontal;
  }

  function scrollAt(x, y, dx, dy) {
    var el = document.elementFromPoint(x, y);
    while (el && el !== document.documentElement && !canScroll(el, dx, dy)) el = el.parentElement;
    if (el && el !== document.documentElement) el.scrollBy(dx, dy);
    else window.scrollBy(dx, dy);
  }

  function clickAt(x, y) {
    var el = document.elementFromPoint(x, y);
    if (!el || el === document.documentElement) return;
    var init = { bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y, button: 0 };
    var fire = function (Type, type, extra) { el.dispatchEvent(new Type(type, Object.assign({}, init, extra || {}))); };
    fire(window.PointerEvent || MouseEvent, 'pointerdown', { isPrimary: true, buttons: 1 });
    fire(MouseEvent, 'mousedown', { buttons: 1 });
    if (typeof el.focus === 'function') el.focus();
    fire(window.PointerEvent || MouseEvent, 'pointerup', { isPrimary: true });
    fire(MouseEvent, 'mouseup');
    fire(MouseEvent, 'click');
  }

  window.addEventListener('message', function (event) {
    var msg = event.data;
    if (event.source !== window.parent || typeof msg !== 'object' || msg === null) return;
    if (msg.verb === 'init' && nonce === null && typeof msg.nonce === 'string') {
      nonce = msg.nonce;
      return;
    }
    if (nonce === null || msg.nonce !== nonce) return;
    var n = function (v) { return typeof v === 'number' && isFinite(v) ? v : 0; };
    if (msg.verb === 'click') { clickAt(n(msg.x), n(msg.y)); return; }
    if (msg.verb !== 'scroll') return;
    scrollAt(n(msg.x), n(msg.y), n(msg.dx), n(msg.dy));
  });

  window.addEventListener('keydown', function (event) {
    if (nonce === null || event.key !== 'Escape' || event.defaultPrevented || event.repeat) return;
    if (event.shiftKey || event.ctrlKey || event.altKey || event.metaKey || isField(event.target)) return;
    window.parent.postMessage({ nonce: nonce, verb: 'ui.escape' }, '*');
  });
})();
