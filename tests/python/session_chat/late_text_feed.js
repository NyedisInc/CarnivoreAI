(() => {
  const feed = (window.__chatFeed = { cfg: { delay: 400, paras: 6, turns: 60, first: 12, older: 20, shortTurns: 2 }, names: { ses_billingapi: 'billing-api', ses_docssite: 'docs-site' }, log: [], open: 0 });
  const LONG = 'ses_billingapi';
  const iso = (o) => new Date(Date.parse('2026-12-10T14:00:00Z') + o * 1000).toISOString();
  const event = (conv, o, kind) => ({
    id: `${conv}:main:${o}:0:s${o}`, v: 8, pos: { conv, file_key: 'main', offset: o, serial: `serial-${o}` }, n: 0, t: iso(o), src: 'transcript',
    family: 'claude', thread: 'main', turn: o, parent: null, msg: null, kind, data: kind === 'prompt' ? { origin: 'human', plain: true } : { final: true }, level: 1,
  });
  const eventsOf = (session) => {
    const conv = `conv-${session}`;
    const count = session === LONG ? feed.cfg.turns : feed.cfg.shortTurns;
    return { conv, events: Array.from({ length: count }, (_, i) => event(conv, 10 + i * 3, i % 2 === 0 ? 'prompt' : 'reply')) };
  };
  const json = (body) => new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });
  const bodyText = (offset) => Array.from({ length: feed.cfg.paras }, (_, k) => `paragraph ${k + 1} of the message at ${offset}: words that wrap onto a second line in a narrow box, so a loaded text is far taller than its one line placeholder.`).join('\n\n');
  const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  async function answer(session, tail, url) {
    const { conv, events } = eventsOf(session);
    const last = events.length ? events[events.length - 1].pos.offset : 0;
    if (tail === '/state') {
      return { session_uuid: `uuid-${session}`, conv, family: 'claude', source: 'hot', epoch: 'e1', seq: 0, pos: { main: [last, `serial-${last}`], cursor: `${conv}:main:${last}:serial-${last}` }, files: { main: [last, `serial-${last}`] }, files_total: 1, files_more: false, transcript: {}, live: { status: 'idle', status_source: 'registry', unread: false, startup_gate: 'ready' } };
    }
    if (tail === '/events') {
      const before = url.searchParams.get('before_turn');
      const pool = before === null ? events : events.filter((e) => e.turn < Number(before));
      const take = before === null ? feed.cfg.first : feed.cfg.older;
      const page = pool.slice(Math.max(0, pool.length - take));
      const rest = pool.length - page.length;
      return { session_uuid: `uuid-${session}`, conv, file_key: 'main', events: page, next: `${conv}:main:${last}:serial-${last}`, next_before: rest > 0 ? page[0].turn : null, end: true, reset: null, indexing: null, size: last, chips: [] };
    }
    const offset = decodeURIComponent(tail).split(':')[2] ?? '0';
    feed.open += 1;
    await pause(feed.cfg.delay);
    feed.open -= 1;
    feed.log.push(offset);
    const text = bodyText(offset);
    return { session_uuid: `uuid-${session}`, body: text, truncated: false, bytes: text.length, withheld: null };
  }

  let pushed;
  Object.defineProperty(window, 'ListingPush', {
    configurable: true,
    get: () => pushed,
    set: (next) => {
      next.rows = (name) => (name === 'list' ? Object.entries(feed.names).map(([id, label]) => ({ label, session: { id } })) : null);
      pushed = next;
    },
  });

  let inner = null;
  async function wrapped(input, init) {
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    const hit = url.pathname.match(/\/sessions\/([^/]+)\/timeline(\/.*)?$/);
    if (hit && (!init || !init.method || init.method === 'GET')) return json(await answer(hit[1], hit[2] ?? '', url));
    if (/\/cplugs\/sessionchat\/sessions\/[^/]+\/rows$/.test(url.pathname) && (!init || !init.method)) return json({ rows: [] });
    return inner(input, init);
  }
  feed.start = (other, long) => {
    if (!inner) {
      inner = window.fetch.bind(window);
      window.fetch = wrapped;
    }
    const bind = (id) => {
      window.TerminalController._sessionId = () => id;
      window.dispatchEvent(new CustomEvent('cloude:primary-session-bound', { detail: { sessionId: id } }));
    };
    bind(other);
    return new Promise((resolve) => setTimeout(() => { bind(long); resolve(); }, 300));
  };

  const painted = (read) => new Promise((resolve) => requestAnimationFrame(() => setTimeout(() => resolve(read()), 0)));
  const view = () => {
    const log = document.querySelector('[data-sc-log]');
    if (!log) return null;
    const latest = [...document.querySelectorAll('button')].some((b) => (b.textContent || '').trim() === 'latest');
    return { top: log.scrollTop, height: log.scrollHeight, view: log.clientHeight, gap: log.scrollHeight - log.scrollTop - log.clientHeight, latest };
  };
  window.__chatView = () => painted(view);
  const line = () => {
    const log = document.querySelector('[data-sc-log]');
    const flow = log && (log.querySelector('.sc-flow') || log);
    if (!flow) return null;
    const edge = log.getBoundingClientRect().top;
    const items = [...flow.children].filter((el) => !el.hasAttribute('data-sc-hint'));
    const top = (el) => el.getBoundingClientRect().top - edge;
    let at = items.findIndex((el) => top(el) >= 0 && top(el) < log.clientHeight);
    if (at < 0) at = items.findIndex((el) => el.getBoundingClientRect().bottom - edge > 1);
    return at < 0 ? null : { key: items[at].getAttribute('data-sc-key') || `#${at}`, offset: items[at].getBoundingClientRect().top - edge };
  };
  window.__chatLine = () => painted(line);
  window.__chatLineNow = line;
})();
