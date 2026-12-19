(function () {
  'use strict';

  var nonce = null;
  var reqSeq = 0;
  var pending = Object.create(null);
  var busy = false;
  var lastStatus = null;

  var btnInstallAll = document.getElementById('btn-install-all');
  var btnRefresh = document.getElementById('btn-refresh');
  var btnDisconnectAll = document.getElementById('btn-disconnect-all');
  var binSummary = document.getElementById('bin-summary');
  var binPill = document.getElementById('bin-pill');
  var harnessCount = document.getElementById('harness-count');
  var harnessList = document.getElementById('harness-list');
  var gainMetrics = document.getElementById('gain-metrics');
  var gainTop = document.getElementById('gain-top');
  var logCard = document.getElementById('log-card');
  var logState = document.getElementById('log-state');
  var logOutput = document.getElementById('log-output');

  function callRoute(route, payload) {
    return new Promise(function (resolve, reject) {
      if (nonce === null) {
        reject(new Error('Host bridge not initialized'));
        return;
      }
      var id = 'rtk_' + (++reqSeq);
      pending[id] = { resolve: resolve, reject: reject };
      window.parent.postMessage({
        nonce: nonce,
        id: id,
        verb: 'route.call',
        route: route,
        payload: payload || {},
      }, '*');
    });
  }

  function setBusy(next) {
    busy = next;
    btnInstallAll.disabled = busy;
    btnRefresh.disabled = busy;
    btnDisconnectAll.disabled = busy || !(lastStatus && lastStatus.installed);
    var buttons = harnessList.querySelectorAll('button');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].disabled = busy;
    }
  }

  function showLog(ok, lines) {
    logCard.classList.remove('rtk-hidden');
    logState.textContent = ok ? 'OK' : 'Attention needed';
    logOutput.textContent = lines.filter(Boolean).join('\n');
  }

  function clearEl(el) {
    while (el.firstChild) el.removeChild(el.firstChild);
  }

  function renderStatus(data) {
    lastStatus = data;
    if (data.installed) {
      binSummary.textContent = 'rtk ' + (data.version || 'installed') + ' (' + data.binary_path + ')';
      binPill.textContent = 'installed';
      binPill.className = 'rtk-pill rtk-pill--ok';
      btnInstallAll.textContent = data.all_connected ? 'Re-sync All Harnesses' : 'Connect All Harnesses';
    } else {
      var via = data.installer && data.installer.kind ? 'via ' + data.installer.kind : 'no brew/cargo found';
      binSummary.textContent = 'Not installed (' + via + ')';
      binPill.textContent = 'missing';
      binPill.className = 'rtk-pill rtk-pill--warn';
      btnInstallAll.textContent = 'Install RTK & Connect All';
    }

    harnessCount.textContent = (data.connected_count || 0) + ' / ' + (data.total_harnesses || 4) + ' connected';
    clearEl(harnessList);

    (data.harnesses || []).forEach(function (h) {
      var row = document.createElement('div');
      row.className = 'rtk-harness-row';

      var meta = document.createElement('div');
      meta.className = 'rtk-harness-meta';
      var nameEl = document.createElement('span');
      nameEl.className = 'rtk-harness-name';
      nameEl.textContent = h.name;
      var detailEl = document.createElement('span');
      detailEl.className = 'rtk-harness-detail';
      detailEl.textContent = h.detail;
      meta.appendChild(nameEl);
      meta.appendChild(detailEl);

      var controls = document.createElement('div');
      controls.className = 'rtk-harness-controls';

      var pill = document.createElement('span');
      pill.className = 'rtk-pill ' + (h.connected ? 'rtk-pill--ok' : 'rtk-pill--warn');
      pill.textContent = h.connected ? 'connected' : (h.partial ? 'partial' : 'not wired');
      controls.appendChild(pill);

      var actBtn = document.createElement('button');
      actBtn.type = 'button';
      actBtn.disabled = busy;
      actBtn.textContent = h.connected ? 'Disconnect' : 'Connect';
      actBtn.addEventListener('click', function () {
        if (h.connected) {
          runAction('uninstall', { harness: h.id });
        } else if (!data.installed) {
          runAction('install', { harness: h.id });
        } else {
          runAction('wire', { harness: h.id });
        }
      });
      controls.appendChild(actBtn);

      row.appendChild(meta);
      row.appendChild(controls);
      harnessList.appendChild(row);
    });

    clearEl(gainMetrics);
    clearEl(gainTop);
    var gain = data.gain || {};
    var summary = gain.summary || {};
    var cards = [
      { label: 'Total Commands', value: summary.total_commands || '0' },
      { label: 'Input Tokens', value: summary.input_tokens || '0' },
      { label: 'Tokens Saved', value: summary.tokens_saved || '0' },
    ];
    cards.forEach(function (c) {
      var box = document.createElement('div');
      box.className = 'rtk-metric';
      var lbl = document.createElement('span');
      lbl.className = 'rtk-label';
      lbl.textContent = c.label;
      var val = document.createElement('div');
      val.className = 'rtk-metric-val';
      val.textContent = c.value;
      box.appendChild(lbl);
      box.appendChild(val);
      gainMetrics.appendChild(box);
    });

    var top = gain.top_commands || [];
    if (top.length > 0) {
      var table = document.createElement('table');
      var thead = document.createElement('thead');
      var hrow = document.createElement('tr');
      ['Command', 'Count', 'Saved', 'Reduction'].forEach(function (t) {
        var th = document.createElement('th');
        th.textContent = t;
        hrow.appendChild(th);
      });
      thead.appendChild(hrow);
      table.appendChild(thead);
      var tbody = document.createElement('tbody');
      top.forEach(function (item) {
        var tr = document.createElement('tr');
        [item.command, item.count, item.saved, item.pct].forEach(function (val) {
          var td = document.createElement('td');
          td.textContent = val;
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      gainTop.appendChild(table);
    }

    btnDisconnectAll.disabled = busy || !data.installed;
  }

  function refresh() {
    setBusy(true);
    return callRoute('status', {}).then(function (res) {
      var body = res && res.body ? res.body : res;
      if (body) renderStatus(body);
    }).catch(function (err) {
      showLog(false, ['Failed to read RTK status: ' + (err && err.message ? err.message : String(err))]);
    }).finally(function () {
      setBusy(false);
    });
  }

  function runAction(route, payload) {
    setBusy(true);
    return callRoute(route, payload).then(function (res) {
      var body = res && res.body ? res.body : res;
      if (body && body.status) renderStatus(body.status);
      var lines = [];
      if (body && body.install && body.install.message) {
        lines.push('[install] ' + body.install.message);
      }
      var stepHolder = (body && (body.wire || body.uninstall)) || {};
      (stepHolder.steps || []).forEach(function (s) {
        lines.push('[' + s.harness + '] ' + (s.ok ? 'OK: ' : 'ERR: ') + s.message);
      });
      if (stepHolder.error) lines.push(stepHolder.error);
      if (lines.length === 0) lines.push('Done.');
      showLog(Boolean(body && body.ok), lines);
    }).catch(function (err) {
      showLog(false, ['Action failed: ' + (err && err.message ? err.message : String(err))]);
    }).finally(function () {
      setBusy(false);
    });
  }

  btnInstallAll.addEventListener('click', function () {
    runAction('install', {});
  });
  btnRefresh.addEventListener('click', function () {
    refresh();
  });
  btnDisconnectAll.addEventListener('click', function () {
    runAction('uninstall', {});
  });

  window.addEventListener('message', function (event) {
    var msg = event.data;
    if (event.source !== window.parent || typeof msg !== 'object' || msg === null) return;
    if (msg.verb === 'init' && nonce === null && typeof msg.nonce === 'string') {
      nonce = msg.nonce;
      refresh();
      return;
    }
    if (nonce === null || msg.nonce !== nonce) return;
    if (msg.id && pending[msg.id]) {
      var entry = pending[msg.id];
      delete pending[msg.id];
      if (msg.ok) {
        entry.resolve(msg.result);
      } else {
        entry.reject(new Error(msg.error || 'request_failed'));
      }
    }
  });
})();
