let nonce = null;
let next = 0;
window.addEventListener('message', (event) => {
  const msg = event.data || {};
  if (msg.verb === 'init') nonce = msg.nonce;
  if (msg.verb === 'run' && msg.nonce === nonce) {
    document.getElementById('status').textContent = msg.outcome === 'running' ? 'running' : `${msg.outcome} ${msg.exit_code ?? ''}`.trim();
  }
});
document.getElementById('start').addEventListener('click', () => {
  if (nonce) window.parent.postMessage({ nonce, id: ++next, verb: 'route.call', route: 'start', payload: {} }, '*');
});
