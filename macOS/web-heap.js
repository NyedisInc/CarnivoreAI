'use strict';

const ENGINE_SWITCHES = Object.freeze([
  '--heap-growing-percent=50',
  '--max-semi-space-size=16',
]);

function wireWebHeap(app) {
  app.commandLine.appendSwitch('js-flags', ENGINE_SWITCHES.join(' '));
}

module.exports = { wireWebHeap, ENGINE_SWITCHES };
