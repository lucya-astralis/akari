/* AKARI: the desktop surface. Icons and widgets that can be moved with the
   mouse (each desktop keeps its own arrangement), the widgets themselves
   (clock, performance, a note), a picture as background, and the
   right-click menus of the surface. */
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const t = s => Akari.t(s);
  const GRID = 8, ICON_W = 88, ICON_H = 92;

  const area = () => $('#windows').getBoundingClientRect();
  const layout = () => Akari.prefs.layout || { icons: {}, widgets: {} };
  const saveLayout = l => Akari.set('layout', l);
  const snap = v => Math.round(v / GRID) * GRID;
  const clamp = (x, y, el) => {
    const a = area();
    return [Math.max(0, Math.min(a.width - el.offsetWidth, x)), Math.max(0, Math.min(a.height - el.offsetHeight, y))];
  };
  const place = (el, x, y) => { el.style.left = `${x}px`; el.style.top = `${y}px`; };

  /* ---------- icons, on a grid ----------
     Each icon owns a cell {c, r}; a dropped icon takes the nearest cell, and
     if another icon is there, the two swap. Without a saved cell, icons fill
     the columns from the right. "Am Raster ausrichten" off: free pixels. */
  const CELL_W = 96, CELL_H = 104, PAD = 12;
  const gridOn = () => Akari.prefs.grid !== false;
  const dims = () => {
    const a = area();
    return { cols: Math.max(1, Math.floor((a.width - PAD * 2) / CELL_W)), rows: Math.max(1, Math.floor((a.height - PAD * 2) / CELL_H)), a };
  };
  const cellXY = ({ c, r }) => [PAD + c * CELL_W + (CELL_W - ICON_W) / 2, PAD + r * CELL_H];
  const nearest = (x, y) => {
    const { cols, rows } = dims();
    return { c: Math.max(0, Math.min(cols - 1, Math.round((x - PAD) / CELL_W))), r: Math.max(0, Math.min(rows - 1, Math.round((y - PAD) / CELL_H))) };
  };
  const key = ({ c, r }) => `${c}:${r}`;
  // where every visible icon sits now: saved cells first, then the free ones from the right
  const cells = () => {
    const l = layout(), { cols, rows } = dims(), hidden = Akari.prefs.hiddenIcons || [];
    const out = {}, taken = new Set();
    const icons = $$('#icons .icon').filter(el => !hidden.includes(el.dataset.app));
    for (const el of icons) {
      const p = l.icons?.[el.dataset.app];
      if (p && typeof p.c === 'number') {
        const cell = { c: Math.min(cols - 1, p.c), r: Math.min(rows - 1, p.r) };
        if (!taken.has(key(cell))) { out[el.dataset.app] = cell; taken.add(key(cell)); }
      }
    }
    let c = cols - 1, r = 0;
    for (const el of icons) {
      if (out[el.dataset.app]) continue;
      while (taken.has(key({ c, r }))) { r++; if (r >= rows) { r = 0; c = Math.max(0, c - 1); } }
      out[el.dataset.app] = { c, r }; taken.add(key({ c, r }));
    }
    return out;
  };
  const placeIcons = () => {
    const l = layout(), a = area(), hidden = Akari.prefs.hiddenIcons || [];
    const grid = gridOn() ? cells() : null;
    $$('#icons .icon').forEach((el, i) => {
      el.hidden = hidden.includes(el.dataset.app);
      if (el.hidden) return;
      if (grid) return place(el, ...cellXY(grid[el.dataset.app]));
      const p = l.icons?.[el.dataset.app];
      const [x, y] = Array.isArray(p) ? clamp(p[0], p[1], el) : [a.width - ICON_W - 16, 16 + i * ICON_H];
      place(el, x, y);
    });
  };
  // the cell an icon will land in, shown while it is dragged
  const ghost = document.createElement('div');
  ghost.className = 'desk-cell';
  ghost.hidden = true;
  $('#icons').before(ghost);
  const showGhost = (x, y) => {
    if (!gridOn()) return;
    const cell = nearest(x, y), [gx, gy] = cellXY(cell);
    ghost.hidden = false;
    ghost.style.transform = `translate(${gx - (CELL_W - ICON_W) / 2}px, ${gy}px)`;
  };
  const dropIcon = (el, x, y) => {
    const l = structuredClone(layout());
    l.icons ||= {};
    if (!gridOn()) { l.icons[el.dataset.app] = [snap(x), snap(y)]; return saveLayout(l); }
    const now = cells(), mine = now[el.dataset.app], cell = nearest(x, y);
    const other = Object.keys(now).find(id => id !== el.dataset.app && key(now[id]) === key(cell));
    for (const [id, c] of Object.entries(now)) l.icons[id] = c;   // everyone keeps their place from now on
    l.icons[el.dataset.app] = cell;
    if (other && mine) l.icons[other] = mine;                       // the two swap
    saveLayout(l);
  };

  const wghost = document.createElement('div');
  wghost.className = 'desk-cell desk-cell--widget';
  wghost.hidden = true;
  $('#icons').before(wghost);
  const showWGhost = (el, x, y) => {
    const [gx, gy] = wXY(wNearest(x, y));
    wghost.hidden = false;
    wghost.style.width = `${el.offsetWidth}px`; wghost.style.height = `${el.offsetHeight}px`;
    wghost.style.transform = `translate(${gx}px, ${gy}px)`;
  };

  /* ---------- dragging: icons and widgets alike ---------- */
  let dragged = false;
  const draggable = (el, kind, key) => {
    el.addEventListener('pointerdown', e => {
      if (e.button !== 0 || e.target.closest('textarea, input, button:not(.icon)')) return;
      const r = el.getBoundingClientRect(), a = area();
      const dx = e.clientX - r.left, dy = e.clientY - r.top, sx = e.clientX, sy = e.clientY;
      let moving = false;
      const move = ev => {
        if (!moving && Math.hypot(ev.clientX - sx, ev.clientY - sy) < 5) return;
        if (!moving) { moving = true; el.classList.add('is-dragging'); el.setPointerCapture(e.pointerId); }
        const [x, y] = clamp(ev.clientX - a.left - dx, ev.clientY - a.top - dy, el);
        place(el, x, y);
        if (kind === 'icons') showGhost(x, y);
        if (kind === 'widgets') showWGhost(el, x, y);
      };
      const up = () => {
        removeEventListener('pointermove', move);
        removeEventListener('pointerup', up);
        if (!moving) return;
        el.classList.remove('is-dragging');
        ghost.hidden = true;
        dragged = true; setTimeout(() => { dragged = false; }, 0);
        const x = parseFloat(el.style.left), y = parseFloat(el.style.top);
        if (kind === 'icons') return dropIcon(el, x, y);
        wghost.hidden = true;
        const cells = wCells({ id: key, cell: wNearest(x, y) });
        place(el, ...wXY(cells[key]));
        saveWidgetCells(cells);
      };
      addEventListener('pointermove', move);
      addEventListener('pointerup', up);
    });
  };
  // a drag is not a click: the icon does not open
  document.addEventListener('click', e => { if (dragged && e.target.closest('.icon, .widget')) { e.stopPropagation(); e.preventDefault(); } }, true);

  const iconsReady = () => {
    $$('#icons .icon').forEach(el => { if (!el.dataset.drag) { el.dataset.drag = 1; draggable(el, 'icons', el.dataset.app); } });
    placeIcons();
  };
  Akari.on('launchers', iconsReady);

  /* ---------- widgets ---------- */
  // the weather's pictures, as line icons in the text colour
  const SUN = '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M4.6 4.6l1.4 1.4M18 18l1.4 1.4M2.5 12h2M19.5 12h2M4.6 19.4 6 18M18 6l1.4-1.4"/>';
  const MOON = '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>';
  const CLOUD = d => `<path d="M7 ${d}h10a4 4 0 0 0 .4-8 6 6 0 0 0-11.5 1.6A3.3 3.3 0 0 0 7 ${d}z"/>`;
  const WX = {
    clear: day => day ? SUN : MOON,
    partly: day => `<g transform="translate(-3 -3) scale(.62)">${day ? SUN : MOON}</g>${CLOUD(20)}`,
    cloudy: () => CLOUD(18),
    fog: () => `${CLOUD(14)}<path d="M4 18h16M6 21h12"/>`,
    rain: () => `${CLOUD(15)}<path d="M8 18l-1 3M12 18l-1 3M16 18l-1 3"/>`,
    snow: () => `${CLOUD(15)}<path d="M8 19h.01M12 21h.01M16 19h.01"/>`,
    storm: () => `${CLOUD(14)}<path d="m12 15-2 4h4l-2 4"/>`,
  };
  const weather = async el => {
    const b = $('[data-wx-place]', el);
    if (!b) return;
    if (Akari.prefs.weather === false) { b.hidden = true; return; }      // Einstellungen → Schreibtisch → Wetter
    const r = await Akari.api(`/api/weather?place=${encodeURIComponent(Akari.prefs.weatherPlace || '')}&unit=${Akari.prefs.weatherUnit === 'f' ? 'f' : 'c'}`, { quiet: true }).catch(() => null);
    if (Akari.prefs.weather === false) { b.hidden = true; return; }
    b.hidden = !r?.ok;
    if (!r?.ok) { el.wxAt = Date.now() - 14 * 60e3; return; }     // not reached: again in a minute, not in fifteen
    $('.w-wx__icon', b).innerHTML = (WX[r.kind] || WX.cloudy)(r.day);
    $('.w-wx__temp', b).textContent = `${r.temp}°`;
    $('.w-wx__place', b).textContent = r.place;
    b.dataset.place = r.place;
    b.setAttribute('aria-label', `${r.temp}°, ${r.place}. ${t('Ort ändern')}`);
  };
  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-wx-place]');
    if (!b) return;
    const place = await Akari.ask({ title: t('Wetter für welchen Ort?'), text: t('Ein Ort, wie auf einer Karte. Gefragt wird Open-Meteo, mit nichts als diesem Namen.'), label: t('Ort'), value: b.dataset.place || '', ok: t('Übernehmen') });
    if (!place) return;
    Akari.set('weatherPlace', place.slice(0, 80));
    const el = b.closest('.widget'); el.wxAt = 0; weather(el);
  });
  /* every widget in each of its sizes (SPAN below): small shows the one figure that matters,
     medium that figure with its detail beside it, large all there is to it. A widget a role
     brings (roles.py "widgets", `role` here) is in the gallery and on the desktop while the
     role is on the machine; taken away with it, it comes back with it. */
  const TICKS = [...Array(60)].map((_, i) => `<line x1="50" y1="4" x2="50" y2="${i % 15 ? i % 5 ? 6.5 : 9 : 11}" transform="rotate(${i * 6} 50 50)"${i % 5 ? ' class="is-min"' : ''}/>`).join('');
  const MON = (app, sub) => `<button class="w-mon__head" data-open-app="${app}"><b data-v="count">–</b><small data-v="sub">${t(sub)}</small></button>
    <div class="w-mon__dots" data-dots></div><div class="w-mon__list" data-list></div><small class="w-mon__foot" data-v="foot"></small>`;
  const SPARK = '<svg class="w-perf__spark" viewBox="0 0 100 30" preserveAspectRatio="none"><path data-area/><path data-line/></svg>';
  const WIDGETS = {
    clock: {
      title: 'Uhr', icon: 'i-clock', desc: 'Uhrzeit, Datum und das Wetter.', sizes: ['s', 'm', 'l'], def: 'm',
      // small: time over date and weather; medium: the time left, the weather right (weather.py, Open-Meteo;
      // a click picks the place); large: a clock face above both
      html: `<svg class="w-clock__face" viewBox="0 0 100 100" aria-hidden="true"><circle class="w-clock__dial" cx="50" cy="50" r="48"/>${TICKS}
          <line class="w-clock__h" x1="50" y1="54" x2="50" y2="27"/><line class="w-clock__m" x1="50" y1="55" x2="50" y2="13"/>
          <line class="w-clock__s" x1="50" y1="60" x2="50" y2="10"/><circle class="w-clock__pin" cx="50" cy="50" r="2.2"/></svg>
        <div class="w-clock__now"><time class="w-clock__time"></time><span class="w-clock__date"></span></div>
        <button class="w-wx" data-wx-place hidden><svg class="w-wx__icon" viewBox="0 0 24 24" aria-hidden="true"></svg><b class="w-wx__temp"></b><small class="w-wx__place" translate="no"></small></button>`,
      tick(el) {
        const d = new Date(), big = el.dataset.size === 'l';
        $('.w-clock__time', el).textContent = d.toLocaleTimeString(Akari.locale(), { hour: '2-digit', minute: '2-digit' });
        $('.w-clock__date', el).textContent = d.toLocaleDateString(Akari.locale(), big ? { weekday: 'long', day: 'numeric', month: 'long' } : { weekday: 'short', day: 'numeric', month: 'short' });
        if (big) {
          const sec = d.getSeconds(), min = d.getMinutes() + sec / 60, hr = d.getHours() % 12 + min / 60;
          $('.w-clock__h', el).setAttribute('transform', `rotate(${hr * 30} 50 50)`);
          $('.w-clock__m', el).setAttribute('transform', `rotate(${min * 6} 50 50)`);
          $('.w-clock__s', el).setAttribute('transform', `rotate(${sec * 6} 50 50)`);
        }
        if (!el.wxAt || Date.now() - el.wxAt > 15 * 60e3) { el.wxAt = Date.now(); weather(el); }
      },
    },
    perf: {
      title: 'Auslastung', icon: 'i-pulse', desc: 'Prozessor, Speicher und Netz, live.', sizes: ['s', 'm', 'l'], def: 's',
      // small: CPU and memory; medium: the CPU's curve beside memory and network; large: and swap, load, processes, uptime
      html: `<div class="w-perf__cpu"><div class="w-perf__row"><span>CPU</span><b data-v="cpu">–</b></div>${SPARK}</div>
        <div class="w-perf__mem"><div class="w-perf__row"><span>Speicher</span><b data-v="mem">–</b></div><div class="f-meter"><b data-m="mem"></b></div></div>
        <div class="w-perf__row w-perf__net"><span>↓ <b data-v="rx">–</b></span><span>↑ <b data-v="tx">–</b></span></div>
        <div class="w-perf__more">
          <div class="w-perf__row"><span>Swap</span><b data-v="swap">–</b></div>
          <div class="w-perf__row"><span>Last</span><b data-v="load">–</b></div>
          <div class="w-perf__row"><span>Prozesse</span><b data-v="procs">–</b></div>
          <div class="w-perf__row"><span>Läuft seit</span><b data-v="up">–</b></div>
        </div>`,
    },
    note: {
      title: 'Notiz', icon: 'i-note', desc: 'Ein Zettel für schnelle Notizen.', sizes: ['s', 'm', 'l'], def: 's',
      html: '<textarea class="w-note__text" spellcheck="false" placeholder="Notiz …" aria-label="Notiz" translate="no"></textarea>',
    },
    calendar: {
      title: 'Kalender', icon: 'i-clock', desc: 'Der Monat auf einen Blick.', sizes: ['s', 'm', 'l'], def: 's',
      // small: the month; medium: today, large, beside it; large: the month with its weeks
      html: `<div class="w-cal__today"><small data-c="dow"></small><b data-c="day"></b><small data-c="mon"></small></div>
        <div class="w-cal__month"><div class="w-cal__head"><b class="w-cal__title"></b><small class="w-cal__kw" data-c="kw"></small></div><div class="w-cal__grid"></div></div>`,
      tick(el) {
        const now = new Date(), y = now.getFullYear(), m = now.getMonth(), key = `${y}-${m}-${now.getDate()}-${el.dataset.size}`;
        if (el.dataset.day === key) return;
        el.dataset.day = key;
        const L = Akari.locale(), big = el.dataset.size === 'l';
        $('.w-cal__title', el).textContent = now.toLocaleDateString(L, { month: 'long', year: el.dataset.size === 'm' ? undefined : 'numeric' });
        $('[data-c="dow"]', el).textContent = now.toLocaleDateString(L, { weekday: 'long' });
        $('[data-c="day"]', el).textContent = now.getDate();
        $('[data-c="mon"]', el).textContent = now.toLocaleDateString(L, { month: 'long' });
        // ISO week: the Thursday of this week decides the year
        const week = d => { const x = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate())); x.setUTCDate(x.getUTCDate() + 3 - (x.getUTCDay() + 6) % 7);
          return Math.ceil(((x - Date.UTC(x.getUTCFullYear(), 0, 4)) / 864e5 + ((new Date(Date.UTC(x.getUTCFullYear(), 0, 4)).getUTCDay() + 6) % 7) + 1) / 7); };
        $('[data-c="kw"]', el).textContent = `${t('KW')} ${week(now)}`;
        const first = (new Date(y, m, 1).getDay() + 6) % 7, days = new Date(y, m + 1, 0).getDate(), prev = new Date(y, m, 0).getDate();
        const dows = [...Array(7)].map((_, i) => new Date(2024, 0, 1 + i).toLocaleDateString(L, { weekday: 'short' }).slice(0, 2));
        const cells = [];
        for (let i = first - 1; i >= 0; i--) cells.push({ d: prev - i, out: true });
        for (let d = 1; d <= days; d++) cells.push({ d, today: d === now.getDate() });
        for (let d = 1; cells.length % 7; d++) cells.push({ d, out: true });
        const rows = [];
        for (let i = 0; i < cells.length; i += 7) rows.push(cells.slice(i, i + 7));
        const kw = i => week(new Date(y, m, rows[i].find(x => !x.out).d));     // every row holds a day of this month
        $('.w-cal__grid', el).classList.toggle('has-kw', big);
        $('.w-cal__grid', el).innerHTML = (big ? '<span class="is-dow"></span>' : '') + dows.map(d => `<span class="is-dow">${d}</span>`).join('')
          + rows.map((r, i) => (big ? `<span class="is-kw">${kw(i)}</span>` : '') + r.map(c => `<span${c.today ? ' class="is-today"' : c.out ? ' class="is-out"' : ''}>${c.d}</span>`).join('')).join('');
      },
    },
    storage: {
      title: 'Speicherplatz', icon: 'i-drive', desc: 'Wie voll Home, Datenträger und Netzlaufwerke sind.', sizes: ['s', 'm', 'l'], def: 's',
      // small: the disk and the home; medium: with what is free; large: the network drives and shares below
      html: `<div class="w-sto__disk"><div class="w-perf__row"><span>Datenträger</span><b data-v="disk">–</b></div><div class="f-meter"><b data-m="disk"></b></div>
          <small class="w-sto__free" data-v="free"></small></div>
        <div class="w-perf__row w-sto__home"><span>Home</span><b data-v="home">–</b></div>
        <div class="w-sto__places" data-list></div>`,
    },
  };
  // the machine as a server: refreshed every ten seconds while they are on the desktop (pollMon)
  Object.assign(WIDGETS, {
    server: {
      title: 'Server', icon: 'i-cpu', desc: 'Zustand, Last, Laufzeit, Speicher, Platte, Updates und Dienste.', sizes: ['s', 'm', 'l'], def: 'l', server: true,
      // small: how it is, the load, how long it runs; medium: the figures in two columns; large: all, with the load's curve
      html: `<button class="w-mon__head w-srv__health" data-open-app="services"><b data-v="health">–</b><small data-v="host" translate="no"></small></button>
        <div class="w-perf__row w-srv__load"><span>${t('Last')}</span><b data-v="load">–</b></div>
        <div class="w-srv__spark">${SPARK}</div>
        <div class="w-perf__row w-srv__up"><span>${t('Läuft seit')}</span><b data-v="up">–</b></div>
        <div class="w-srv__res"><div class="w-perf__row"><span>${t('Speicher')}</span><b data-v="mem">–</b></div><div class="f-meter"><b data-m="mem"></b></div></div>
        <div class="w-srv__res"><div class="w-perf__row"><span>${t('Platte')}</span><b data-v="disk">–</b></div><div class="f-meter"><b data-m="disk"></b></div></div>
        <button class="w-mon__row w-srv__st" data-open-app="settings" data-args='{"page":"updates"}'><span>${t('Updates')}</span><b data-v="updates">–</b></button>
        <button class="w-mon__row w-srv__st" data-open-app="services"><span>${t('Dienste')}</span><b data-v="failed">–</b></button>`,
    },
    roles: {
      title: 'Rollen', icon: 'i-box', desc: 'Welche Rollen der Rechner hat, und ob ihre Dienste laufen.', sizes: ['s', 'm', 'l'], def: 'm', server: true,
      html: MON('roles', 'Rollen auf diesem Rechner'),
    },
    services: {
      title: 'Dienste', icon: 'i-list', desc: 'Fehlgeschlagene Dienste, oder dass alles läuft.', sizes: ['s', 'm', 'l'], def: 's', admin: true, server: true,
      html: MON('services', ''),
    },
    // brought by roles (roles.py "widgets")
    containers: {
      title: 'Container', icon: 'i-box', desc: 'Was in Docker läuft, mit Zustand.', sizes: ['s', 'm', 'l'], def: 'm', admin: true, role: 'container',
      html: MON('docker', 'Container laufen'),
    },
    shares: {
      title: 'Freigaben', icon: 'i-drive', desc: 'Die Freigaben im Netz, wer gerade verbunden ist und wie voll sie sind.', sizes: ['s', 'm', 'l'], def: 'm', admin: true, role: 'files',
      html: MON('shares', 'Verbindungen'),
    },
  });
  /* which roles are here (/api/roles), for the widgets they bring: asked at the start, every two
     minutes, and every few seconds while one is being added */
  let roleInfo = null, rolesT;
  const roleOf = id => (roleInfo?.roles || []).find(r => (r.widgets || []).includes(id)) || (roleInfo?.roles || []).find(r => r.id === WIDGETS[id]?.role);
  const roleHere = id => roleOf(id)?.state === 'installed';
  const loadRoles = async () => {
    clearTimeout(rolesT);
    if (!Akari.me?.admin) { roleInfo = { roles: [] }; return; }
    const r = await Akari.api('/api/roles', { quiet: true }).catch(() => null);
    if (r) setRoles(r);
    rolesT = setTimeout(loadRoles, (roleInfo?.roles || []).some(x => x.state === 'adding' || x.state === 'removing') ? 3000 : 120e3);
  };
  const setRoles = r => {
    const was = JSON.stringify((roleInfo?.roles || []).map(x => [x.id, x.state]));
    roleInfo = r;
    if (JSON.stringify(r.roles.map(x => [x.id, x.state])) !== was) { renderWidgets(); Akari.emit('desk:roles'); }
  };
  const allowed = id => { const w = WIDGETS[id]; return !!w && (!w.admin || Akari.me?.admin) && (!w.role || roleHere(id)); };
  // what the desktop starts with: for an account that manages, the server at a glance; for the others the clock and the load
  const DEFAULT_ON_ADMIN = ['server', 'roles', 'services', 'clock'];
  const DEFAULT_ON_USER = ['clock', 'perf'];
  /* widgets in fixed sizes on a grid of their own, as on macOS: small one cell, medium two wide,
     large two by two. Each owns a cell {c, r} for its top left corner; one that is dropped where
     another lies takes the place, and the other moves to the nearest free one. */
  const WCELL = 158, WGAP = 16, WPAD = 16;
  const SPAN = { s: [1, 1], m: [2, 1], l: [2, 2] };
  const sizeOf = id => { const w = WIDGETS[id], v = (Akari.prefs.widgetSizes || {})[id]; return w.sizes.includes(v) ? v : w.def; };
  const px = n => n * WCELL + (n - 1) * WGAP;
  const wDims = () => { const a = area(); return { cols: Math.max(2, Math.floor((a.width - WPAD * 2 + WGAP) / (WCELL + WGAP))), rows: Math.max(2, Math.floor((a.height - WPAD * 2 + WGAP) / (WCELL + WGAP))) }; };
  const wXY = ({ c, r }) => [WPAD + c * (WCELL + WGAP), WPAD + r * (WCELL + WGAP)];
  const wNearest = (x, y) => { const { cols, rows } = wDims(); return { c: Math.max(0, Math.min(cols - 1, Math.round((x - WPAD) / (WCELL + WGAP)))), r: Math.max(0, Math.min(rows - 1, Math.round((y - WPAD) / (WCELL + WGAP)))) }; };
  // where every widget sits: the one just dropped first, then saved places, then the nearest free cells
  const wCells = (first = null) => {
    const { cols, rows } = wDims(), l = layout().widgets || {}, taken = new Set(), out = {};
    const fits = (id, { c, r }) => {
      const [w, h] = SPAN[sizeOf(id)];
      if (c < 0 || r < 0 || c + w > cols || r + h > rows + 4) return false;     // below the screen is allowed a little: it scrolls nowhere, but it is not lost
      for (let i = 0; i < w; i++) for (let j = 0; j < h; j++) if (taken.has(`${c + i}:${r + j}`)) return false;
      return true;
    };
    const take = (id, { c, r }) => { const [w, h] = SPAN[sizeOf(id)]; for (let i = 0; i < w; i++) for (let j = 0; j < h; j++) taken.add(`${c + i}:${r + j}`); out[id] = { c, r }; };
    const near = (id, want) => {
      let best = null, bd = Infinity;
      for (let r = 0; r < rows + 4; r++) for (let c = 0; c < cols; c++) {
        if (!fits(id, { c, r })) continue;
        const d = Math.hypot(c - want.c, (r - want.r) * 1.2);
        if (d < bd) { bd = d; best = { c, r }; }
      }
      return best || { c: 0, r: rows };
    };
    const saved = id => { const p = l[id]; return p && typeof p.c === 'number' ? p : Array.isArray(p) ? wNearest(p[0], p[1]) : null; };   // before 0.22: pixels
    const on = enabled();
    const order = first ? [first.id, ...on.filter(id => id !== first.id)] : on;
    for (const id of order) {
      const want = first && id === first.id ? first.cell : saved(id) || { c: 0, r: 0 };
      take(id, fits(id, want) ? want : near(id, want));
    }
    return out;
  };
  const host = $('#widgets');
  const cpuHist = [];

  // which widgets are on this desktop (0.4 kept a list of the ones taken away instead)
  const enabled = () => Array.isArray(Akari.prefs.widgetsOn)
    ? Akari.prefs.widgetsOn.filter(allowed)
    : (Akari.me?.admin ? DEFAULT_ON_ADMIN : DEFAULT_ON_USER).filter(id => allowed(id) && !(Akari.prefs.widgetsOff || []).includes(id));
  const addWidget = id => {
    if (enabled().includes(id)) return;
    // a new widget goes under the lowest one in the left column, or top left
    const all = Array.isArray(Akari.prefs.widgetsOn) ? Akari.prefs.widgetsOn : enabled();
    Akari.set('widgetsOn', [...all.filter(x => x !== id), id]);      // wCells finds it the nearest free place
    if (Akari.prefs.widgets === false) Akari.set('widgets', true);
  };
  const setWidgetSize = (id, sz) => {
    Akari.set('widgetSizes', { ...(Akari.prefs.widgetSizes || {}), [id]: sz });
    saveWidgetCells(wCells({ id, cell: wCells()[id] || { c: 0, r: 0 } }));    // it keeps its corner, the others make room
  };
  const saveWidgetCells = cells => { const l = structuredClone(layout()); l.widgets = { ...cells }; saveLayout(l); };
  const removeWidget = id => {
    const el = $(`.widget[data-w="${id}"]`, host);
    const go = () => Akari.set('widgetsOn', (Array.isArray(Akari.prefs.widgetsOn) ? Akari.prefs.widgetsOn : enabled()).filter(x => x !== id));
    if (!el || Akari.prefs.motion) return go();
    el.classList.add('is-leaving');
    el.addEventListener('animationend', go, { once: true });
    setTimeout(go, 400);
  };

  const renderWidgets = () => {
    const show = Akari.prefs.widgets !== false, on = enabled();
    host.hidden = !show;
    $$('.widget', host).forEach(el => { if (!on.includes(el.dataset.w)) el.remove(); });
    for (const id of on) {
      const w = WIDGETS[id];
      let el = $(`.widget[data-w="${id}"]`, host);
      if (!el) {
        el = document.createElement('section');
        el.className = `widget widget--${id} f-glass f-glass--hi`;
        el.dataset.w = id;
        el.setAttribute('aria-label', t(w.title));

        el.innerHTML = `${w.html}<button class="widget__x" aria-label="${t('Widget entfernen')}" data-wx><svg><use href="#i-x"/></svg></button>`;
        host.append(el);
        draggable(el, 'widgets', id);
        if (id === 'note') {
          const ta = $('textarea', el);
          ta.value = Akari.prefs.note || '';
          let tmo; ta.addEventListener('input', () => { clearTimeout(tmo); tmo = setTimeout(() => Akari.set('note', ta.value.slice(0, 4000)), 500); });
        }
      }
      const sz = sizeOf(id), [cw, ch] = SPAN[sz];
      if (el.dataset.size !== sz) { delete el.dataset.at; delete el.dataset.pat; delete el.dataset.day; }     // a new size asks again for what it shows
      el.dataset.size = sz;
      el.style.width = `${px(cw)}px`; el.style.height = `${px(ch)}px`;
    }
    const cells = wCells();
    for (const id of on) {
      const el = $(`.widget[data-w="${id}"]`, host);
      if (el && !el.classList.contains('is-dragging')) place(el, ...wXY(cells[id]));
    }
    tickWidgets(); pollPerf(); pollMon();
  };
  host.addEventListener('click', e => {
    const x = e.target.closest('[data-wx]'); if (x) return removeWidget(x.closest('.widget').dataset.w);
    const o = e.target.closest('[data-open-app]');
    if (o) { let a = {}; try { a = JSON.parse(o.dataset.args || '{}'); } catch {} Akari.open(o.dataset.openApp, a); }
  });
  const tickWidgets = () => {
    if (host.hidden) return;
    for (const id of ['clock', 'calendar']) { const el = $(`.widget--${id}`, host); if (el) WIDGETS[id].tick(el); }
  };
  setInterval(tickWidgets, 1000);

  // a curve over a history, 0 … top, as the spark's line and the area under it
  const spark = (el, hist, top = 100) => {
    if (!el) return;
    const pts = hist.map((v, i) => [(i / 39 * 100).toFixed(1), (30 - Math.min(v, top) / top * 28 - 1).toFixed(1)]);
    const line = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x},${y}`).join('');
    $('[data-line]', el).setAttribute('d', line);
    $('[data-area]', el).setAttribute('d', pts.length ? `${line}L${pts.at(-1)[0]},30L0,30Z` : '');
  };
  const LIMIT = { s: 0, m: 5, l: 9 };      // large: under the number and above the line below, nine rows fit
  const lim = el => LIMIT[el.dataset.size] ?? 4;
  const dots = (el, classes) => { $('[data-dots]', el).innerHTML = classes.slice(0, 24).map(c => `<i class="dk__dot ${c}"></i>`).join(''); };
  const meter = (used, total) => `<div class="f-meter"><b style="--v:${pct(used, total)}"></b></div>`;

  let perfT;
  const pollPerf = async () => {
    clearTimeout(perfT);
    const el = $('.widget--perf', host), st = $('.widget--storage', host);
    if ((!el && !st) || host.hidden || document.hidden) { perfT = setTimeout(pollPerf, 4000); return; }
    try {
      const s = await Akari.api('/api/stats', { quiet: true });
      if (st) {
        $('[data-v="disk"]', st).textContent = pair(s.disk.used, s.disk.total);
        $('[data-m="disk"]', st).style.setProperty('--v', pct(s.disk.used, s.disk.total));
        $('[data-v="free"]', st).textContent = `${Akari.fmtBytes(s.disk.total - s.disk.used)} ${t('frei')}`;
        // the home's own size takes a walk through it: once a minute is enough
        if (!st.dataset.at || Date.now() - st.dataset.at > 60000) {
          st.dataset.at = Date.now();
          Akari.api('/api/system', { quiet: true }).then(sys => { $('[data-v="home"]', st).textContent = Akari.fmtBytes(sys.home_bytes); }).catch(() => {});
        }
        // large: the network drives and shares, each as full as it is
        if (st.dataset.size === 'l' && (!st.dataset.pat || Date.now() - st.dataset.pat > 60000)) {
          st.dataset.pat = Date.now();
          Akari.api('/api/fs/places?df=1', { quiet: true }).then(p => {
            const rows = (p.roots || []).slice(0, 4);
            $('[data-list]', st).innerHTML = rows.map(r => {
              const d = r.df, used = d ? d.total - d.free : 0;
              return `<div class="w-sto__place"><div class="w-perf__row"><span><i class="dk__dot ${r.on ? 'is-ok' : ''}"></i><span translate="no">${escHtml(r.name)}</span></span>
                <b>${d ? pair(used, d.total) : escHtml(t(r.on ? '–' : 'nicht verbunden'))}</b></div>${d ? meter(used, d.total) : ''}</div>`;
            }).join('') || `<p class="w-mon__none">${t('Keine Netzlaufwerke und Freigaben. In Einstellungen → Netzlaufwerke lassen sich welche verbinden.')}</p>`;
          }).catch(() => {});
        }
      }
      if (!el) { perfT = setTimeout(pollPerf, 5000); return; }
      cpuHist.push(s.cpu); if (cpuHist.length > 40) cpuHist.shift();
      $('[data-v="cpu"]', el).textContent = `${Math.round(s.cpu)} %`;
      spark($('.w-perf__spark', el), cpuHist);
      $('[data-v="mem"]', el).textContent = `${Math.round(s.mem.used / s.mem.total * 100)} %`;
      $('[data-m="mem"]', el).style.setProperty('--v', pct(s.mem.used, s.mem.total));
      $('[data-v="rx"]', el).textContent = `${Akari.fmtBytes(s.net.rx)}/s`;
      $('[data-v="tx"]', el).textContent = `${Akari.fmtBytes(s.net.tx)}/s`;
      if (el.dataset.size === 'l') {
        $('[data-v="swap"]', el).textContent = s.mem.swap_total ? `${Math.round(s.mem.swap_used / s.mem.swap_total * 100)} %` : t('keiner');
        $('[data-v="load"]', el).textContent = s.load ? s.load[0].toLocaleString(Akari.locale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '–';     // the last minute: three do not fit
        $('[data-v="procs"]', el).textContent = s.procs ?? '–';
        $('[data-v="up"]', el).textContent = s.uptime != null ? ago(s.uptime) : '–';
      }
    } catch {}
    perfT = setTimeout(pollPerf, 2000);
  };

  /* the server widgets: one round of questions for all of them */
  let monT;
  const loadHist = [];
  const ago = s => { const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
    return d ? `${d} ${t(d === 1 ? 'Tag' : 'Tage')}, ${h} h` : h ? `${h} h ${m} min` : `${m} min`; };
  const pct = (u, tot) => `${(u / tot * 100).toFixed(1)}%`;
  const pair = (used, total) => {
    const [n, unit] = Akari.fmtBytes(total).split(' ');
    const k = total / Number(String(n).replace(/[^\d,.]/g, '').replace(',', '.')) || 1;
    return `${(used / k).toLocaleString(Akari.locale(), { maximumFractionDigits: 1 })} / ${n} ${unit}`;
  };
  const item = (dot, name, note, attrs = '') => `<${attrs ? 'button' : 'div'} class="w-mon__item" ${attrs}><i class="dk__dot ${dot}"></i><span translate="no">${escHtml(name)}</span><small>${escHtml(note)}</small></${attrs ? 'button' : 'div'}>`;
  const none = text => `<p class="w-mon__none">${t(text)}</p>`;
  const pollMon = async () => {
    clearTimeout(monT);
    const sv = $('.widget--server', host), ct = $('.widget--containers', host), se = $('.widget--services', host), ro = $('.widget--roles', host), sh = $('.widget--shares', host);
    if ((!sv && !ct && !se && !ro && !sh) || host.hidden || document.hidden) { monT = setTimeout(pollMon, 10000); return; }
    const [sum, dk, list, rl, sl] = await Promise.all([
      sv ? Akari.api('/api/host/summary', { quiet: true }).catch(() => null) : null,
      ct ? Akari.api('/api/docker', { quiet: true }).catch(() => null) : null,
      se ? Akari.api('/api/services', { quiet: true }).catch(() => null) : null,
      ro ? Akari.api('/api/roles', { quiet: true }).catch(() => null) : null,
      sh ? Akari.api('/api/shares/live', { quiet: true }).catch(() => null) : null,
    ]);
    if (rl) setRoles(rl);
    if (ro && rl) {
      // the roles that are here, each with a dot for its services: all running, one failed, or on the way
      const here = rl.roles.filter(r => r.state === 'installed' || r.state === 'adding' || r.state === 'removing');
      const dot = r => r.state !== 'installed' ? 'is-warn' : (r.services || []).some(x => x.active === 'failed') ? 'is-err'
        : (r.services || []).every(x => x.active === 'active') ? 'is-ok' : 'is-warn';
      $('[data-v="count"]', ro).textContent = here.length;
      $('[data-v="sub"]', ro).textContent = t(here.length === 1 ? 'Rolle auf diesem Rechner' : 'Rollen auf diesem Rechner');
      dots(ro, here.map(dot));
      $('[data-list]', ro).innerHTML = here.slice(0, lim(ro)).map(r => item(dot(r), t(r.name),
        r.state === 'installed' ? (r.ports || []).slice(0, ro.dataset.size === 'l' ? 3 : 1).join(' ') : t(r.state === 'adding' ? 'wird hinzugefügt …' : 'wird entfernt …'))).join('')
        || none('Noch keine. Im Server-Manager lassen sich welche hinzufügen.');
      const units = here.flatMap(r => r.services || []), bad = units.filter(x => x.active === 'failed').length;
      $('[data-v="foot"]', ro).textContent = units.length ? `${units.length} ${t('Dienste')}, ${bad ? `${bad} ${t('fehlgeschlagen')}` : t('alle laufen')}` : '';
    }
    if (sv && sum) {
      const u = sum.updates, f = Array.isArray(sum.failed) ? sum.failed.length : sum.failed;
      const he = $('[data-v="health"]', sv);
      he.textContent = f ? `${f} ${t(f === 1 ? 'Dienst fehlgeschlagen' : 'Dienste fehlgeschlagen')}` : u ? `${u} ${t(u === 1 ? 'Update' : 'Updates')}` : t('Alles in Ordnung');
      he.className = f ? 'is-err' : u ? 'is-warn' : 'is-ok';
      $('[data-v="host"]', sv).textContent = Akari.system?.hostname || '';
      $('[data-v="load"]', sv).textContent = sum.load ? `${sum.load[0].toLocaleString(Akari.locale(), { maximumFractionDigits: 2 })} · ${sum.cores} ${t(sum.cores === 1 ? 'Kern' : 'Kerne')}` : '–';
      if (sum.load) { loadHist.push(sum.load[0] / (sum.cores || 1) * 100); if (loadHist.length > 40) loadHist.shift(); spark($('.w-perf__spark', sv), loadHist, Math.max(100, ...loadHist)); }
      $('[data-v="up"]', sv).textContent = sum.uptime != null ? ago(sum.uptime) : '–';
      if (sum.mem) { $('[data-v="mem"]', sv).textContent = pair(sum.mem.used, sum.mem.total); $('[data-m="mem"]', sv).style.setProperty('--v', pct(sum.mem.used, sum.mem.total)); }
      if (sum.disk) { $('[data-v="disk"]', sv).textContent = pair(sum.disk.used, sum.disk.total); $('[data-m="disk"]', sv).style.setProperty('--v', pct(sum.disk.used, sum.disk.total)); }
      const ue = $('[data-v="updates"]', sv); ue.textContent = u == null ? '–' : u ? `${u} ${t('verfügbar')}` : t('aktuell'); ue.className = u ? 'is-warn' : u === 0 ? 'is-ok' : '';
      const fe = $('[data-v="failed"]', sv); fe.textContent = f == null ? '–' : f ? `${f} ${t('fehlgeschlagen')}` : t('alle laufen'); fe.className = f ? 'is-err' : f === 0 ? 'is-ok' : '';
    }
    if (ct) {
      const rows = dk?.containers_list;
      if (!dk || !dk.running) {
        $('[data-v="count"]', ct).textContent = '–';
        dots(ct, []);
        $('[data-list]', ct).innerHTML = none(dk && !dk.installed ? 'Docker ist nicht eingerichtet.' : 'Docker antwortet nicht.');
        $('[data-v="foot"]', ct).textContent = '';
      } else {
        const state = c => c.state === 'running' ? 'is-ok' : c.state === 'restarting' || c.state === 'paused' ? 'is-warn' : c.state === 'dead' || /Exited \([1-9]/.test(c.status) ? 'is-err' : '';
        const order = [...rows].sort((a, b) => (b.state === 'running') - (a.state === 'running'));
        $('[data-v="count"]', ct).textContent = `${rows.filter(c => c.state === 'running').length} / ${rows.length}`;
        dots(ct, order.map(state));
        $('[data-list]', ct).innerHTML = order.slice(0, lim(ct)).map(c => item(state(c), c.name, c.status.replace(/ \(.*\)$/, ''))).join('') || none('Noch keine Container.');
        $('[data-v="foot"]', ct).textContent = `${dk.images} ${t(dk.images === 1 ? 'Image' : 'Images')}${dk.version ? ` · Docker ${dk.version}` : ''}`;
      }
    }
    if (se && list) {
      const failed = list.services.filter(x => x.active === 'failed'), running = list.services.filter(x => x.active === 'active' && x.sub === 'running').length;
      const st = $('[data-v="count"]', se);
      st.textContent = failed.length ? `${failed.length} ${t('fehlgeschlagen')}` : t('Alles in Ordnung');
      st.className = failed.length ? 'is-err' : 'is-ok';
      $('[data-v="sub"]', se).textContent = `${running} ${t('Dienste laufen')}`;
      dots(se, []);
      const runs = list.services.filter(x => x.active === 'active' && x.sub === 'running' && !/^(systemd-|getty@|user@|dbus|polkit|rtkit|serial-getty)/.test(x.name));
      const open = x => `data-open-app="services" data-args='${escHtml(JSON.stringify({ service: x.name }))}'`;
      $('[data-list]', se).innerHTML = [...failed, ...runs].slice(0, lim(se)).map(x => item(x.active === 'failed' ? 'is-err' : 'is-ok', x.name.replace(/\.service$/, ''),
        se.dataset.size === 'l' ? x.description || '' : '', open(x))).join('') || none('Kein Dienst läuft.');
      $('[data-v="foot"]', se).textContent = `${list.services.length} ${t('Dienste insgesamt')}`;
    }
    if (sh) {
      if (!sl || !sl.installed) {
        $('[data-v="count"]', sh).textContent = '–';
        dots(sh, []);
        $('[data-list]', sh).innerHTML = none(sl ? 'Der Dateiserver ist nicht eingerichtet.' : 'Der Dateiserver antwortet nicht.');
        $('[data-v="foot"]', sh).textContent = '';
      } else {
        const n = sl.sessions.length, k = sl.shares.length;
        $('[data-v="count"]', sh).textContent = n;
        $('[data-v="sub"]', sh).textContent = `${t(n === 1 ? 'Verbindung' : 'Verbindungen')} · ${k} ${t(k === 1 ? 'Freigabe' : 'Freigaben')}`;
        dots(sh, sl.shares.map(x => x.users ? 'is-ok' : ''));
        const big = sh.dataset.size === 'l';
        const shares = sl.shares.slice(0, big ? 5 : lim(sh)).map(x => item(x.users ? 'is-ok' : '', x.name,
          x.users ? `${x.users} ${t('verbunden')}` : x.df ? `${Akari.fmtBytes(x.df.free)} ${t('frei')}` : '–', `data-open-app="shares"`)).join('');
        const who = big && n ? `<b class="w-mon__sub">${t('Verbunden')}</b>` + sl.sessions.slice(0, 4).map(x => item('is-ok', !x.user || x.user === 'nobody' ? t('Gast') : x.user, x.machine)).join('') : '';
        $('[data-list]', sh).innerHTML = (shares || none('Noch keine Freigaben. In Einstellungen → Dateifreigabe lassen sich Ordner freigeben.')) + who;
        $('[data-v="foot"]', sh).textContent = sl.open_files ? `${sl.open_files} ${t(sl.open_files === 1 ? 'Datei offen' : 'Dateien offen')}` : t('Keine Dateien offen');
      }
    }
    monT = setTimeout(pollMon, 10000);
  };
  const escHtml = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  /* ---------- the background picture ---------- */
  // Akari's own, all drawn and all vector (design/wallpapers/charts.py, station.py): sharp at any size;
  // what matters sits in the middle, the ground goes on to every edge. id, name (English, in every
  // language, as names are), light or dark
  const WALLS = [
    ['sternenkarte', 'Star Chart', 'dark'], ['himmelsatlas', 'Sky Atlas', 'light'],
    ['astralis', 'Astralis', 'dark'], ['astralis-plan', 'Astralis Plan', 'light'],
  ];
  const wallUrl = w => w === 'own' ? `/api/wallpaper?v=${Akari.prefs.wallpaperV}` : `/assets/wallpapers/${w}.svg`;
  const wallpaper = () => {
    const w = Akari.wallSource(), image = Akari.wallImage(), desk = $('#desk');
    document.documentElement.toggleAttribute('data-wall-image', image);
    desk.style.setProperty('--wall', image ? `url("${wallUrl(w)}")` : 'none');
  };
  const setWall = w => Akari.set('wall', w);
  const pickWallpaper = () => {
    const inp = document.createElement('input');
    inp.type = 'file'; inp.accept = 'image/jpeg,image/png,image/webp,image/gif';
    inp.onchange = async () => {
      const f = inp.files[0]; if (!f) return;
      const fd = new FormData(); fd.append('file', f, f.name);
      try {
        const r = await Akari.api('/api/wallpaper', { method: 'POST', body: fd });
        Akari.set('wallpaperV', r.v);
        setWall('own');
      } catch {}
    };
    inp.click();
  };
  const dropWallpaper = async () => {
    await Akari.api('/api/wallpaper', { method: 'DELETE', quiet: true }).catch(() => {});
    Akari.set('wallpaperV', 0);
    if (Akari.wallSource() === 'own') setWall('nova');
  };

  /* ---------- right-click on the surface, icons, widgets ---------- */
  $('#desk').addEventListener('contextmenu', e => {
    if (e.target.closest('.win, .taskbar, .pop, #ctx, textarea, input')) return;
    const icon = e.target.closest('.icon'), wid = e.target.closest('.widget');
    if (icon) {
      const id = icon.dataset.app;
      return Akari.menu(e, Akari.appMenu(id, [
        { label: 'Öffnen', icon: 'i-chev', act: () => Akari.open(id) },
        { label: 'Neues Fenster', icon: 'i-plus', act: () => Akari.open(id, {}, { fresh: true }) },
        '-',
      ]));
    }
    if (wid) {
      const id = wid.dataset.w;
      const now = sizeOf(id), NAMES = { s: 'Klein', m: 'Mittel', l: 'Groß' };
      return Akari.menu(e, [
        ...WIDGETS[id].sizes.map(sz => ({ label: NAMES[sz], icon: sz === now ? 'i-chev' : 'i-min', disabled: sz === now, act: () => setWidgetSize(id, sz) })),
        '-',
        { label: 'Widgets …', icon: 'i-plus', act: () => Akari.open('widgets') },
        { label: 'Widget entfernen', icon: 'i-x', act: () => removeWidget(id) },
      ]);
    }
    Akari.menu(e, [
      { label: 'Neues Terminal', icon: 'i-term', hint: '⌃⇧T', act: () => Akari.open('terminal', {}, { fresh: true }) },
      { label: 'Neue Textdatei', icon: 'i-edit', act: () => Akari.open('editor', {}, { fresh: true }) },
      { label: 'Dateien', icon: 'i-drive', act: () => Akari.open('files') },
      '-',
      { label: 'Hintergrund ändern …', icon: 'i-image', act: pickWallpaper },
      Akari.prefs.wallpaperV && { label: 'Bild entfernen', icon: 'i-trash', act: dropWallpaper },
      '-',
      { label: 'Widgets …', icon: 'i-plus', act: () => Akari.open('widgets') },
      enabled().length && { label: Akari.prefs.widgets === false ? 'Widgets zeigen' : 'Widgets ausblenden', icon: 'i-pulse', act: () => Akari.set('widgets', Akari.prefs.widgets === false) },
      { label: 'Symbole wie am Anfang', icon: 'i-eye', disabled: !Array.isArray(Akari.prefs.deskIcons) && !Akari.prefs.hiddenIcons?.length,
        act: () => { Akari.set('hiddenIcons', []); Akari.set('deskIcons', null); } },
      '-',
      { label: Akari.prefs.grid === false ? 'Am Raster ausrichten' : 'Frei anordnen', icon: 'i-dock', act: () => Akari.set('grid', Akari.prefs.grid === false) },
      { label: 'Anordnung zurücksetzen', icon: 'i-refresh', act: () => { Akari.set('layout', { icons: {}, widgets: {} }); } },
      '-',
      { label: 'Einstellungen', icon: 'i-gear', act: () => Akari.open('settings') },
    ]);
  });

  Akari.register('widgets', {
    title: 'Widgets', icon: 'i-pulse', size: [660, 560], order: 96, dock: false, launch: false, center: true,
    create(win) {
      win.body.classList.add('wg');
      const card = (id, w) => {
        const on = enabled().includes(id), role = w.role ? roleOf(id) : null, away = role && role.state !== 'installed';
        const act = !away ? `<button class="f-btn f-btn--sm ${on ? '' : 'f-btn--primary'}" data-wg="${id}">${t(on ? 'Entfernen' : 'Hinzufügen')}</button>`
          : role.state === 'adding' ? `<span class="f-badge f-badge--warn">${t('wird hinzugefügt …')}</span>`
          : role.state === 'removing' ? `<span class="f-badge">${t('wird entfernt …')}</span>`
          : `<button class="f-btn f-btn--sm" data-wg-role="${escHtml(role.id)}">${t('Rolle hinzufügen')}</button>`;
        return `<div class="wg__card${on && !away ? ' is-on' : ''}${away ? ' is-away' : ''}"><span class="wg__icon"><svg><use href="#${w.icon || 'i-pulse'}"/></svg></span>
          <span class="wg__txt"><b>${escHtml(t(w.title))}</b><small>${escHtml(t(w.desc || ''))}</small>
            ${role ? `<small class="wg__role">${away ? t('Kommt mit der Rolle') : t('Von der Rolle')} ${escHtml(t(role.name))}</small>` : ''}
            <span class="wg__sizes">${w.sizes.map(sz => `<i class="wg__size wg__size--${sz}" title="${t({ s: 'Klein', m: 'Mittel', l: 'Groß' }[sz])}"></i>`).join('')}</span></span>
          ${act}</div>`;
      };
      const draw = () => {
        const all = Object.entries(WIDGETS).filter(([, w]) => !w.admin || Akari.me?.admin);
        const groups = [
          ['Allgemein', all.filter(([, w]) => !w.server && !w.role)],
          ['Server', all.filter(([, w]) => w.server)],
          ['Von Rollen', all.filter(([id, w]) => w.role && roleOf(id))],
        ].filter(([, list]) => list.length);
        win.body.innerHTML = `<header class="wg__head"><h2 class="f-h2">${t('Widgets')}</h2><p class="f-dim">${t('Auf den Schreibtisch, was du im Blick haben willst. Verschieben mit der Maus, die Größe im Kontextmenü, entfernen mit dem ×.')}</p></header>
          ${groups.map(([name, list]) => `<h3 class="wg__group">${t(name)}</h3><div class="wg__grid">${list.map(([id, w]) => card(id, w)).join('')}</div>`).join('')}
          <label class="f-check wg__all"><input type="checkbox" data-wg-show ${Akari.prefs.widgets !== false ? 'checked' : ''}>${t('Widgets auf dem Schreibtisch zeigen')}</label>`;
      };
      draw();
      win.body.addEventListener('click', async e => {
        const r = e.target.closest('[data-wg-role]');
        if (r) {
          const role = (roleInfo?.roles || []).find(x => x.id === r.dataset.wgRole);
          if (!role) return;
          const ok = await Akari.ask({ title: `${t(role.name)}: ${t('Rolle hinzufügen?')}`, text: `${t(role.summary || '')} ${t('apt installiert')}: ${(role.packages || []).join(', ')}.`, ok: t('Hinzufügen') });
          if (!ok) return;
          r.disabled = true;
          try { await Akari.api(`/api/roles/${role.id}`, { method: 'POST', json: { action: 'add' } }); } catch {}
          return loadRoles();
        }
        const b = e.target.closest('[data-wg]'); if (!b) return;
        enabled().includes(b.dataset.wg) ? removeWidget(b.dataset.wg) : addWidget(b.dataset.wg);
        setTimeout(draw, 450);
      });
      win.body.addEventListener('change', e => { if (e.target.matches('[data-wg-show]')) Akari.set('widgets', e.target.checked); });
      const off = () => { if (win.el.isConnected) draw(); };
      Akari.on('prefs', off);
      Akari.on('desk:roles', off);
      loadRoles();
      return {};
    },
  });

  Akari.desk = { pickWallpaper, dropWallpaper, setWall, WALLS, wallUrl, addWidget, removeWidget, enabledWidgets: enabled, WIDGETS };
  let wxSeen = '';
  Akari.on('prefs', () => {
    wallpaper(); placeIcons(); renderWidgets();
    const P = Akari.prefs, now = `${P.weather}|${P.weatherPlace || ''}|${P.weatherUnit || 'c'}`;
    if (now !== wxSeen) { wxSeen = now; const c = $('.widget--clock'); if (c) { c.wxAt = Date.now(); weather(c); } }
  });
  addEventListener('resize', () => { placeIcons(); renderWidgets(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) pollPerf(); });
  const start = () => { wallpaper(); iconsReady(); renderWidgets(); loadRoles(); };
  Akari.ready ? start() : Akari.on('ready', start);
})();
