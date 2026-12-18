// Rivington Robot: events list, social calendar and weekly roundup.
// Data: data/events.json and data/roundup.json, rebuilt every Sunday by
// .github/workflows/weekly-refresh.yml. Past events are hidden in the browser,
// so a missed week never shows something that already happened.
(function () {
  const DAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  function safeUrl(u) { return /^https?:\/\//i.test(u || '') ? u : null; }
  function getJson(path) {
    return fetch(path, { cache: 'no-cache' }).then(r => { if (!r.ok) throw new Error(path + ' ' + r.status); return r.json(); });
  }

  // Times are stored with their New York offset, so Date parses them correctly.
  function nyParts(d) {
    const f = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', hour12: true });
    const o = {}; f.formatToParts(d).forEach(p => { o[p.type] = p.value; });
    return o;
  }
  function timeLabel(d) {
    const p = nyParts(d);
    if (p.hour === '12' && p.minute === '00' && p.dayPeriod === 'AM') return 'All day';
    return p.hour + (p.minute === '00' ? '' : ':' + p.minute) + p.dayPeriod.toLowerCase();
  }
  function dayKey(d) { const p = nyParts(d); return p.weekday + ' ' + p.month + ' ' + p.day; }

  function upcoming(data) {
    const now = Date.now() - 3 * 3600 * 1000;
    return (data.events || []).map(e => Object.assign({}, e, { s: new Date(e.start), e2: e.end ? new Date(e.end) : null }))
      .filter(e => !isNaN(e.s) && (e.e2 || e.s).getTime() > now)
      .sort((a, b) => a.s - b.s);
  }

  function stamp(d) { return d.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, ''); }
  function endOf(e) { return e.e2 || new Date(e.s.getTime() + 2 * 3600 * 1000); }
  function googleUrl(e) {
    const q = new URLSearchParams({ action: 'TEMPLATE', text: e.name, dates: stamp(e.s) + '/' + stamp(endOf(e)),
      location: [e.venue, e.address].filter(Boolean).join(', '), details: safeUrl(e.url) || '' });
    return 'https://calendar.google.com/calendar/render?' + q.toString();
  }
  function icsHref(e) {
    const t = s => String(s || '').replace(/[\\,;]/g, m => '\\' + m).replace(/\n/g, ' ');
    const body = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Rivington Robot//EN', 'BEGIN:VEVENT',
      'UID:' + stamp(e.s) + '-' + encodeURIComponent(e.name).slice(0, 40) + '@rivington-robot',
      'DTSTAMP:' + stamp(new Date()), 'DTSTART:' + stamp(e.s), 'DTEND:' + stamp(endOf(e)),
      'SUMMARY:' + t(e.name), 'LOCATION:' + t([e.venue, e.address].filter(Boolean).join(', ')),
      'URL:' + t(safeUrl(e.url) || ''), 'END:VEVENT', 'END:VCALENDAR'].join('\r\n');
    return 'data:text/calendar;charset=utf-8,' + encodeURIComponent(body);
  }

  function eventRow(e, withButtons) {
    const p = nyParts(e.s);
    const meta = [timeLabel(e.s), e.venue, e.near].filter(Boolean).map(esc).join(' · ');
    const url = safeUrl(e.url);
    let html = '<div class="event"><div class="event-date"><div class="day">' + esc(p.day) + '</div><span class="mon">' + esc(p.weekday.toUpperCase()) + '</span></div>' +
      '<div class="event-body"><div class="event-name">' + (url ? '<a href="' + esc(url) + '" target="_blank" rel="noopener">' + esc(e.name) + '</a>' : esc(e.name)) + '</div>' +
      '<div class="event-meta">' + meta + '</div>';
    if (withButtons) {
      html += '<div class="event-add"><a href="' + esc(googleUrl(e)) + '" target="_blank" rel="noopener">Google Calendar</a>' +
        '<a href="' + esc(icsHref(e)) + '" download="event.ics">Apple / other</a></div>';
    }
    return html + '</div></div>';
  }

  function emptyNote(el, text) { el.innerHTML = '<p class="event-empty">' + esc(text) + '</p>'; }

  // Home page: the next few events.
  function initList(opts) {
    const el = document.getElementById(opts.listId);
    const note = opts.noteId && document.getElementById(opts.noteId);
    if (!el) return;
    getJson('data/events.json').then(d => {
      const ev = upcoming(d).slice(0, opts.limit || 6);
      if (!ev.length) return emptyNote(el, 'Nothing listed for the next few days yet. New events land every Sunday.');
      el.innerHTML = ev.map(e => eventRow(e, false)).join('');
      if (note) note.textContent = 'Updated every Sunday from local venues and NYC Parks.';
    }).catch(() => emptyNote(el, "Couldn't load events just now."));
  }

  // Home page: a one-week calendar grouped by day, with ticket links baked in
  // and "Add to calendar" buttons on every event. Shows a card per day so
  // empty days still show up and the layout reads like a week at a glance.
  // Builds a row of event-kind filter chips. Returns a controller with:
  //   get()        → Set of selected kind labels (empty means no filter)
  //   onChange(fn) → register a handler fired when the selection changes
  // Every kind present in the incoming event list becomes a chip, default ON.
  // The hidden <input> state for "matches" lets us special-case the "all on"
  // state cheaply — then there's no filter and everything passes.
  function buildKindChips(el, events) {
    const kinds = Array.from(new Set(events.map(eventKindLabel).filter(Boolean))).sort();
    const selected = new Set(kinds);
    const listeners = [];
    function render() {
      el.innerHTML = '<div class="kind-chips">' +
        '<button type="button" class="kind-chip kind-all' + (selected.size === kinds.length ? ' on' : '') + '" data-all>All</button>' +
        kinds.map(k =>
          '<button type="button" class="kind-chip' + (selected.has(k) ? ' on' : '') + '" data-k="' + esc(k) + '">' + esc(k) + '</button>'
        ).join('') +
        '</div>';
      el.querySelectorAll('.kind-chip').forEach(c => {
        c.addEventListener('click', () => {
          if (c.hasAttribute('data-all')) {
            if (selected.size === kinds.length) { selected.clear(); }
            else { kinds.forEach(k => selected.add(k)); }
          } else {
            const k = c.dataset.k;
            if (selected.has(k)) selected.delete(k); else selected.add(k);
          }
          render();
          listeners.forEach(fn => fn());
        });
      });
    }
    render();
    return {
      get: () => selected,
      filter: evs => {
        if (selected.size === kinds.length || selected.size === 0) return evs;
        return evs.filter(e => selected.has(eventKindLabel(e)));
      },
      onChange: fn => listeners.push(fn)
    };
  }

  // Reach toggle: Walking only vs Include subway. Events with a near field
  // that contains "subway" count as subway-reach; everything else is walking.
  // Returns { filter(evs), onChange(fn) } with the same shape as buildKindChips.
  function buildReachChips(el) {
    let subway = false;  // default: walking only
    const listeners = [];
    function render() {
      el.innerHTML = '<div class="reach-chips">' +
        '<button type="button" class="reach-chip' + (!subway ? ' on' : '') + '" data-r="walk">Walking only</button>' +
        '<button type="button" class="reach-chip' + (subway ? ' on' : '') + '" data-r="sub">+ subway</button>' +
        '</div>';
      el.querySelectorAll('.reach-chip').forEach(c => {
        c.addEventListener('click', () => {
          const newState = c.dataset.r === 'sub';
          if (newState !== subway) {
            subway = newState;
            render();
            listeners.forEach(fn => fn());
          }
        });
      });
    }
    render();
    return {
      filter: evs => subway ? evs : evs.filter(e => !/subway/i.test(String(e.near || ''))),
      onChange: fn => listeners.push(fn)
    };
  }

  // Home page "today & tomorrow": a pair of compact date-cards side by side.
  // Opts: listId, days (default 2), perDay (default 3), chipsId (optional)
  function initWeek(opts) {
    const el = document.getElementById(opts.listId);
    if (!el) return;
    const days = opts.days || 2;
    const perDay = opts.perDay || 3;
    const chipsEl = opts.chipsId && document.getElementById(opts.chipsId);
    const reachEl = opts.reachId && document.getElementById(opts.reachId);
    getJson('data/events.json').then(d => {
      const allEv = upcoming(d);
      const today = new Date();
      const todayKey = dayKey(today);

      const kinds = chipsEl ? buildKindChips(chipsEl, allEv) : null;
      const reach = reachEl ? buildReachChips(reachEl) : null;
      function render() {
        let ev = kinds ? kinds.filter(allEv) : allEv;
        if (reach) ev = reach.filter(ev);
        const buckets = [];
        for (let i = 0; i < days; i++) {
          const dt = new Date(today.getTime() + i * 86400000);
          const k = dayKey(dt);
          const parts = nyParts(dt);
          buckets.push({ key: k, dayNum: parts.day, weekday: parts.weekday, month: parts.month, events: [] });
        }
        ev.forEach(e => {
          const k = dayKey(e.s);
          const b = buckets.find(x => x.key === k);
          if (b) b.events.push(e);
        });
        if (!buckets.some(b => b.events.length)) {
          el.innerHTML = '<p class="event-empty">Nothing matches that filter. Tap "All" to see everything.</p>';
          return;
        }
        el.innerHTML = '<div class="mini-cal">' + buckets.map((b, i) => {
        const isToday = b.key === todayKey;
        const label = isToday ? 'TODAY' : (i === 1 ? 'TOMORROW' : b.weekday.toUpperCase());
        const shown = b.events.slice(0, perDay);
        const extra = b.events.length - shown.length;
        const cls = ['mini-day'];
        if (isToday) cls.push('today');
        if (!b.events.length) cls.push('empty');
        const list = shown.length
          ? '<ul class="mini-list">' + shown.map(e => {
              const url = safeUrl(e.url);
              const name = url
                ? '<a href="' + esc(url) + '" target="_blank" rel="noopener">' + esc(e.name) + '</a>'
                : esc(e.name);
              const kind = eventKindLabel(e);
              return '<li><span class="mini-time">' + esc(timeLabel(e.s)) + '</span>' +
                '<span class="mini-name">' + name +
                (kind ? '<span class="mini-kind">' + esc(kind) + '</span>' : '') +
                '</span></li>';
            }).join('') + '</ul>'
          : '<div class="mini-none">Nothing listed</div>';
        const more = extra > 0
          ? '<a class="mini-more" href="calendar.html">+ ' + extra + ' more →</a>'
          : (shown.length ? '<a class="mini-more" href="calendar.html">full week →</a>' : '');
        return '<div class="' + cls.join(' ') + '">' +
          '<div class="mini-head">' +
            '<span class="mini-tag">' + esc(label) + '</span>' +
            '<span class="mini-date">' + esc(b.weekday) + ' ' + esc(b.month) + ' ' + esc(b.dayNum) + '</span>' +
          '</div>' + list + more + '</div>';
        }).join('') + '</div>';
      }
      render();
      if (kinds) kinds.onChange(render);
      if (reach) reach.onChange(render);
    }).catch(() => emptyNote(el, "Couldn't load events just now."));
  }

  function weekEventRow(e) {
    const url = safeUrl(e.url);
    const t = timeLabel(e.s);
    const meta = [e.venue, e.near].filter(Boolean).map(esc).join(' · ');
    const title = url
      ? '<a href="' + esc(url) + '" target="_blank" rel="noopener" class="wk-name">' + esc(e.name) + '</a>'
      : '<span class="wk-name">' + esc(e.name) + '</span>';
    const links = [];
    if (url) links.push('<a href="' + esc(url) + '" target="_blank" rel="noopener" class="wk-tix">Tickets &amp; info →</a>');
    links.push('<a href="' + esc(googleUrl(e)) + '" target="_blank" rel="noopener" class="wk-cal">+ Google Cal</a>');
    links.push('<a href="' + esc(icsHref(e)) + '" download="event.ics" class="wk-cal">+ Apple</a>');
    return '<div class="wk-ev"><div class="wk-time">' + esc(t) + '</div>' +
      '<div class="wk-body">' + title +
      (meta ? '<div class="wk-meta">' + meta + '</div>' : '') +
      '<div class="wk-links">' + links.join('') + '</div>' +
      '</div></div>';
  }

  // Calendar page: everything coming up, grouped by day, with Add to calendar.
  function initCalendar(opts) {
    const el = document.getElementById(opts.listId);
    if (!el) return;
    getJson('data/events.json').then(d => {
      const ev = upcoming(d);
      if (!ev.length) return emptyNote(el, 'Nothing listed yet. New events land every Sunday.');
      let html = '', last = '';
      ev.forEach(e => {
        const k = dayKey(e.s);
        if (k !== last) { html += '<h3 class="cal-day">' + esc(k) + '</h3>'; last = k; }
        html += eventRow(e, true);
      });
      el.innerHTML = '<div class="event-list">' + html + '</div>';
    }).catch(() => emptyNote(el, "Couldn't load events just now."));
  }

  // Roundup page: the latest Sunday edition — new openings, closings,
  // hyperlocal news, and the week's events in the same planner grid used
  // on the Calendar page.
  function initRoundup(opts) {
    const el = document.getElementById(opts.bodyId);
    if (!el) return;
    // The Herald reads the daily news file; the weekly roundup's own copy of
    // the news is only a fallback if the daily file is missing or empty.
    Promise.all([
      getJson('data/roundup.json'),
      getJson('data/news.json').catch(() => null)
    ]).then(([r, nj]) => {
      if (nj && nj.news && nj.news.length) { r.news = nj.news; r.newsBuilt = nj.built; }
      const d = new Date(r.edition + 'T12:00:00');
      const parts = [];
      const weekly = ['<h2 class="roundup-weekly-title">The Weekly Roundup</h2><p class="roundup-date">Sunday edition · ' + esc(MONTHS[d.getMonth()]) + ' ' + d.getDate() + ' · updates every Sunday</p>'];
      const place = p => '<li><b>' + esc(p.n) + '</b>' + (p.k ? ' · ' + esc(String(p.k).replace(/_/g, ' ')) : '') + (p.a ? ' · ' + esc(p.a) : '') + (p.m ? ' · ' + p.m + ' min walk' : '') + '</li>';
      weekly.push('<h3 class="cal-day">New on the map</h3>' + (r.new && r.new.length ? '<ul class="roundup-list">' + r.new.map(place).join('') + '</ul>' + (r.new_count > r.new.length ? '<p class="event-empty">and ' + (r.new_count - r.new.length) + ' more</p>' : '') : '<p class="event-empty">Nothing new this week.</p>'));
      if (r.gone && r.gone.length) weekly.push('<h3 class="cal-day">No longer listed</h3><ul class="roundup-list">' + r.gone.map(place).join('') + '</ul>');

      // Hyperlocal news as a vintage newspaper front page.
      if (r.news && r.news.length) {
        const ed = new Date((r.newsBuilt || r.edition) + 'T12:00:00');
        const dateStr = DAYS[ed.getDay()] + ', ' + MONTHS[ed.getMonth()].toUpperCase() + ' ' + ed.getDate() + ', ' + ed.getFullYear();
        const [lead, ...rest] = r.news;

        function story(n, big) {
          const u = safeUrl(n.url);
          const kicker = n.source ? '<div class="herald-kicker">' + esc(n.source) + '</div>' : '';
          const headline = u
            ? '<a href="' + esc(u) + '" target="_blank" rel="noopener">' + esc(n.title) + '</a>'
            : esc(n.title);
          const byline = '<div class="herald-byline">By ' + esc(n.source || 'Staff') + (n.date ? ' — ' + esc(n.date) : '') + '</div>';
          const blurb = n.blurb ? '<p class="herald-blurb">' + esc(n.blurb) + '</p>' : '';
          const more = u ? '<a class="herald-more" href="' + esc(u) + '" target="_blank" rel="noopener">Continue reading →</a>' : '';
          return '<article class="herald-story' + (big ? ' herald-lead' : '') + '">' +
            kicker +
            '<h2 class="herald-headline">' + headline + '</h2>' +
            byline + blurb + more +
            '</article>';
        }

        parts.push(
          '<section class="herald">' +
          '<div class="herald-masthead">' +
            '<div class="herald-rule-top"></div>' +
            '<div class="herald-meta-top"><span>EST. 2026</span><span>DAILY EDITION</span><span>PRICE: FREE</span></div>' +
            '<h1 class="herald-title">The Rivington Herald</h1>' +
            '<div class="herald-strap">"All the news from your 10-minute walk"</div>' +
            '<div class="herald-rule-mid"></div>' +
            '<div class="herald-meta-bot"><span>' + esc(dateStr) + '</span><span>8 RIVINGTON ST, N.Y.</span><span>VOL. I &middot; NO. 1</span></div>' +
            '<div class="herald-rule-bot"></div>' +
          '</div>' +
          '<div class="herald-body">' +
            story(lead, true) +
            '<div class="herald-columns">' +
              rest.map(n => story(n, false)).join('') +
            '</div>' +
          '</div>' +
          '</section>'
        );
      }

      parts.push(weekly.join(''));
      // Weekly events live on the Calendar page now — just link there.
      parts.push('<a class="roundup-cal-link" href="calendar.html">' +
        '<div class="rc-eyebrow">THIS WEEK’S EVENTS</div>' +
        '<div class="rc-title">Open the weekly calendar →</div>' +
        '<div class="rc-sub">Every concert, comedy show, drag night, talk and pop-up within walking distance over the next seven days.</div>' +
        '</a>');

      el.innerHTML = parts.join('');
    }).catch(() => { /* no edition yet: the page keeps its "first edition" note */ });
  }

  // Calendar page: a horizontal 7-column weekly-plan grid. Looks like a
  // printable weekly planner — title on top, 7 day columns with events as
  // little sticky notes stacked inside each column. Takes an optional
  // chipsId to render category filter chips above it.
  function initPlanner(opts) {
    const host = document.getElementById(opts.listId);
    if (!host) return;
    const days = opts.days || 7;
    const perDay = opts.perDay || 50;
    const chipsEl = opts.chipsId && document.getElementById(opts.chipsId);
    const reachEl = opts.reachId && document.getElementById(opts.reachId);
    getJson('data/events.json').then(d => {
      const allEv = upcoming(d);
      const today = new Date();
      const todayKey = dayKey(today);

      const kinds = chipsEl ? buildKindChips(chipsEl, allEv) : null;
      const reach = reachEl ? buildReachChips(reachEl) : null;

      function render() {
        let ev = kinds ? kinds.filter(allEv) : allEv;
        if (reach) ev = reach.filter(ev);
        const buckets = [];
        for (let i = 0; i < days; i++) {
          const dt = new Date(today.getTime() + i * 86400000);
          const k = dayKey(dt);
          const parts = nyParts(dt);
          buckets.push({
            key: k, slug: 'd' + i,
            dayNum: parts.day, weekday: parts.weekday, month: parts.month,
            isToday: k === todayKey, events: []
          });
        }
        ev.forEach(e => {
          const k = dayKey(e.s);
          const b = buckets.find(x => x.key === k);
          if (b) b.events.push(e);
        });
        const cols = buckets.map(b => {
          const cls = ['plan-col'];
          if (b.isToday) cls.push('today');
          const head = '<div class="plan-col-head">' +
            '<div class="plan-col-dow">' + esc(b.weekday.toLowerCase()) + '</div>' +
            '<div class="plan-col-date">' + esc(b.month) + ' ' + esc(b.dayNum) + '</div>' +
            (b.isToday ? '<div class="plan-col-today-tag">TODAY</div>' : '') +
            '</div>';
          const evs = b.events.slice(0, perDay).map(e => planEvent(e)).join('')
            || '<div class="plan-col-empty">—</div>';
          return '<div class="' + cls.join(' ') + '">' + head +
            '<div class="plan-col-events">' + evs + '</div></div>';
        }).join('');

        host.innerHTML = '<div class="weekly-plan">' +
          '<h2 class="weekly-plan-title">weekly plan</h2>' +
          '<div class="weekly-plan-wrap"><div class="weekly-plan-grid">' + cols + '</div></div>' +
          '</div>';
      }
      render();
      if (kinds) kinds.onChange(render);
      if (reach) reach.onChange(render);
    }).catch(() => emptyNote(host, "Couldn't load events just now."));
  }

  // Category/kind label normalized for display. "DJ / Parties" → "DJ set",
  // "Theatre & Performing Arts" → "Theatre", empty → ''.
  function eventKindLabel(e) {
    const c = String(e.category || '').trim();
    if (!c) return '';
    const map = {
      'DJ / Parties': 'DJ set',
      'Music': 'Concert',
      'Comedy': 'Comedy',
      'Drag': 'Drag show',
      'Burlesque': 'Burlesque',
      'Theatre & Performing Arts': 'Theatre',
      'Performing Arts': 'Performance',
      'Readings & Talks': 'Talk',
      'LGBTQ+': 'LGBTQ+',
      'Other/Fun/Deals': 'Event'
    };
    return map[c] || c;
  }

  // One-line event row that expands to show kind, venue and the + Google / +
  // Apple / Tix buttons. Uses the native <details>/<summary> disclosure so
  // it works everywhere with no JS; the arrow is hidden by CSS.
  function planEvent(e) {
    const url = safeUrl(e.url);
    const t = timeLabel(e.s);
    const kind = eventKindLabel(e);
    const links = [];
    if (url) links.push('<a class="plan-ev-tix" href="' + esc(url) + '" target="_blank" rel="noopener">Tickets &amp; info</a>');
    links.push('<a href="' + esc(googleUrl(e)) + '" target="_blank" rel="noopener">+ Google</a>');
    links.push('<a href="' + esc(icsHref(e)) + '" download="event.ics">+ Apple</a>');
    return '<details class="plan-ev">' +
      '<summary class="plan-ev-summary">' +
        '<span class="plan-ev-time">' + esc(t) + '</span>' +
        '<span class="plan-ev-name">' + esc(e.name) + '</span>' +
      '</summary>' +
      '<div class="plan-ev-extra">' +
        (kind ? '<div class="plan-ev-kind-row"><span class="plan-ev-kind">' + esc(kind) + '</span></div>' : '') +
        (e.venue ? '<div class="plan-ev-venue">' + esc(e.venue) + '</div>' : '') +
        '<div class="plan-ev-links">' + links.join('') + '</div>' +
      '</div>' +
      '</details>';
  }

  window.RobotEvents = { initList, initWeek, initCalendar, initPlanner, initRoundup };
})();
