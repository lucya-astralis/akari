/* Terminal: xterm.js on a real shell in the workspace (/api/term). Colours
   come from Facet's tokens, so it follows the theme and the accent.

   A window holds tabs, a tab up to four panes side by side or one above the
   other, each pane its own shell. Shortcuts are Ctrl+Shift+… everywhere (a
   browser keeps ⌘T and ⌘W for itself), on a Mac also ⌘F, ⌘D and ⌘K:
     T new tab · W close pane · D split right, with Alt down · F search
     PageUp/PageDown switch tabs; Alt+1…9 a tab; Ctrl/⌘ with + − 0 font size */
(() => {
  // ANSI colours that hold contrast on both grounds
  const ANSI = {
    dark: ['#2b2b34', '#ff6b72', '#3ecf8e', '#f2b53a', '#7aa2ff', '#c792ea', '#5fd7e6', '#c6c8d7',
           '#5b5b66', '#ff8f94', '#6ee0aa', '#f7cd70', '#9db9ff', '#dab2f2', '#8ae6f0', '#f2f2f4'],
    light: ['#121216', '#c4303d', '#13805a', '#9a5b00', '#2f56d0', '#8a3fb8', '#0f7c8c', '#5b5b66',
            '#73737f', '#d6454f', '#18966b', '#b06b00', '#4a6fe0', '#a052cc', '#1293a6', '#2b2b34'],
  };
  const NAMES = ['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white',
                 'brightBlack', 'brightRed', 'brightGreen', 'brightYellow', 'brightBlue', 'brightMagenta', 'brightCyan', 'brightWhite'];

  const isDark = () => {
    const bg = Akari.color('--surface').match(/\d+/g)?.map(Number) || [0, 0, 0];
    return (bg[0] + bg[1] + bg[2]) / 3 < 128;
  };
  const theme = () => {
    const t = {
      background: Akari.color('--surface'), foreground: Akari.color('--text'),
      cursor: Akari.color('--acc'), cursorAccent: Akari.color('--surface'),
      selectionBackground: Akari.color('--acc-line'),
    };
    (isDark() ? ANSI.dark : ANSI.light).forEach((c, i) => t[NAMES[i]] = c);
    return t;
  };

  const MAC = navigator.platform.includes('Mac');
  const KEY = (mac, other) => MAC ? mac : other;
  const MAX_PANES = 4;
  const FONT = '"MesloLGS NF", "Akari Symbols", "JetBrains Mono", ui-monospace, monospace';
  const prefs = () => { try { return JSON.parse(localStorage.getItem('akari-term')) || {}; } catch { return {}; } };
  const savePrefs = p => { try { localStorage.setItem('akari-term', JSON.stringify({ ...prefs(), ...p })); } catch {} };
  const clampSize = n => Math.max(8, Math.min(28, Math.round(n)));

  // a path for the shell: quoted, a home path as ~/…
  const quote = s => /^[\w@%+=:,./-]+$/.test(s) ? s : `'${String(s).replace(/'/g, "'\\''")}'`;
  const shellPath = p => p.startsWith('/') ? quote(p) : p ? `~/${quote(p)}` : '~';
  const join = (dir, name) => dir.startsWith('/') ? `${dir.replace(/\/$/, '')}/${name}` : dir ? `${dir}/${name}` : name;

  const el = (tag, cls, attrs = {}) => Object.assign(document.createElement(tag), { className: cls }, attrs);
  const icon = name => `<svg class="f-ico" aria-hidden="true"><use href="#${name}"/></svg>`;

  Akari.register('terminal', {
    title: 'Terminal', icon: 'i-term', art: 'terminal', multi: true, size: [780, 480], order: 20, desk: true,
    create(win, args = {}) {
      if (!window.Terminal) { win.body.textContent = 'xterm.js fehlt im Image.'; return {}; }
      win.body.classList.add('win__body--term');
      const root = el('div', 'term');
      const bar = el('div', 'term__bar', { role: 'tablist' });
      const tabsEl = el('div', 'term__tabs');
      const add = el('button', 'term__add', { type: 'button', title: `Neuer Tab (${KEY('⌃⇧T', 'Ctrl+Shift+T')})`, innerHTML: icon('i-plus') });
      add.setAttribute('aria-label', 'Neuer Tab');
      bar.append(tabsEl, add);
      const find = el('form', 'term__find');
      find.hidden = true;
      find.innerHTML = `
        <input class="term__find-q" type="search" placeholder="Suchen" aria-label="Im Terminal suchen" spellcheck="false" autocomplete="off">
        <button class="term__find-btn" type="button" data-case aria-pressed="false" title="Groß/klein beachten" translate="no">Aa</button>
        <button class="term__find-btn term__find-btn--up" type="button" data-prev title="Vorheriger Treffer (⇧↵)">${icon('i-chev-down')}</button>
        <button class="term__find-btn" type="button" data-next title="Nächster Treffer (↵)">${icon('i-chev-down')}</button>
        <button class="term__find-btn" type="button" data-close title="Schließen (Esc)">${icon('i-x')}</button>`;
      const stage = el('div', 'term__stage');
      root.append(bar, find, stage);
      win.body.append(root);

      const enc = new TextEncoder();
      const proto = location.protocol === 'https:' ? 'wss' : 'ws';
      let size = clampSize(prefs().size || 13);
      const tabs = [];
      let cur = null;          // the tab in front
      let closingAll = false;
      const live = () => tabs.flatMap(t => t.panes).filter(p => !p.gone);
      const isFront = () => win.el.classList.contains('is-front') && !document.hidden;

      /* ---------- tabs ---------- */
      const tabTitle = tab => tab.active?.title || args.title || 'Terminal';
      const renderTab = tab => {
        // the shell's title without user@host: (the window's title has it)
        tab.label.textContent = tabTitle(tab).replace(/^[\w.-]+@[\w.-]+:\s*/, '');
        tab.btn.title = tabTitle(tab);
        tab.btn.classList.toggle('is-active', tab === cur);
        tab.btn.setAttribute('aria-selected', tab === cur);
        tab.btn.classList.toggle('is-busy', tab !== cur && tab.activity);
        tab.btn.classList.toggle('is-bell', tab !== cur && tab.bell);
      };
      const renderBar = () => {
        bar.hidden = tabs.length < 2;
        tabs.forEach(renderTab);
        const title = cur ? tabTitle(cur) : 'Terminal';
        win.setTitle(args.title || (title === 'Terminal' ? 'Terminal' : `Terminal · ${title}`));
        requestAnimationFrame(fitTab);
      };
      const fitTab = () => cur?.panes.forEach(p => { try { p.fit.fit(); } catch {} });

      const newTab = (opts = {}) => {
        const tab = { panes: [], dir: 'row', active: null, activity: false, bell: false };
        tab.el = el('div', 'term__panes');
        tab.btn = el('div', 'term__tab', { role: 'tab', tabIndex: -1 });
        tab.label = el('span', 'term__tab-name');
        const x = el('button', 'term__tab-x', { type: 'button', title: 'Tab schließen', innerHTML: icon('i-x') });
        x.setAttribute('aria-label', 'Tab schließen');
        tab.btn.append(el('span', 'term__tab-dot'), tab.label, x);
        tab.btn.addEventListener('pointerdown', e => { if (e.button === 0 && !e.target.closest('.term__tab-x')) showTab(tab); });
        tab.btn.addEventListener('auxclick', e => { if (e.button === 1) closeTab(tab); });
        x.addEventListener('click', () => closeTab(tab));
        tabs.splice(cur ? tabs.indexOf(cur) + 1 : tabs.length, 0, tab);
        tabsEl.replaceChildren(...tabs.map(t => t.btn));
        stage.append(tab.el);
        addPane(tab, opts);
        showTab(tab);
        return tab;
      };
      const showTab = tab => {
        if (!tab) return;
        cur = tab;
        tab.activity = tab.bell = false;
        tabs.forEach(t => { t.el.hidden = t !== tab; });
        renderBar();
        tab.btn.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        requestAnimationFrame(() => tab.active?.term.focus());
      };
      const stepTab = d => { if (tabs.length > 1) showTab(tabs[(tabs.indexOf(cur) + d + tabs.length) % tabs.length]); };
      const closeTab = async tab => {
        const panes = tab.panes.filter(p => !p.gone);
        const busy = (await Promise.all(panes.map(p => p.info()))).filter(i => i.busy);
        if (busy.length && !await confirmBusy(busy, 'Tab schließen?')) return;
        panes.forEach(p => drop(p));
      };
      const confirmBusy = (busy, title) => Akari.ask({
        title,
        text: `${Akari.t('Hier läuft noch')}: ${[...new Set(busy.map(i => i.cmd).filter(Boolean))].join(', ') || Akari.t('ein Programm')}`,
        ok: 'Beenden', danger: true,
      });

      /* ---------- panes ---------- */
      const addPane = (tab, { cwd, run, after } = {}) => {
        const p = { tab, title: '', cwd: cwd ?? '', gone: false, waiting: [] };
        p.el = el('div', 'term__pane');
        const host = el('div', 'term__host');
        p.el.append(host);
        const i = after ? tab.panes.indexOf(after) + 1 : tab.panes.length;
        tab.panes.splice(i, 0, p);
        tab.el.insertBefore(p.el, tab.panes[i + 1]?.el || null);
        tab.el.classList.toggle('term__panes--col', tab.dir === 'column');

        const term = p.term = new Terminal({
          fontFamily: FONT, fontSize: size, lineHeight: 1.1, customGlyphs: true,
          cursorBlink: true, cursorStyle: 'bar', scrollback: 5000, theme: theme(), allowTransparency: false,
          macOptionIsMeta: true, allowProposedApi: true,
        });
        p.fit = new FitAddon.FitAddon();
        term.loadAddon(p.fit);
        if (window.SearchAddon) { p.search = new SearchAddon.SearchAddon(); term.loadAddon(p.search); }
        if (window.Unicode11Addon) { try { term.loadAddon(new Unicode11Addon.Unicode11Addon()); term.unicode.activeVersion = '11'; } catch {} }
        // links open in a browser tab, on a click with ⌘/Ctrl held (a plain click selects, as before)
        if (window.WebLinksAddon) {
          term.loadAddon(new WebLinksAddon.WebLinksAddon((e, uri) => {
            if (e.metaKey || e.ctrlKey) window.open(uri, '_blank', 'noopener');
          }));
        }
        term.open(host);
        // the canvas renderer draws block and box characters edge to edge (fastfetch's logo, TUIs)
        if (window.CanvasAddon) { try { term.loadAddon(new CanvasAddon.CanvasAddon()); } catch {} }
        try { p.fit.fit(); } catch {}

        // run: a terminal program from its .desktop file (htop, vim); cwd: home-relative or absolute
        const q = new URLSearchParams({ cols: term.cols, rows: term.rows, accent: window.AkariAccent?.hex() || '' });
        if (run) q.set('run', run);
        if (cwd !== undefined && cwd !== null) q.set('cwd', cwd);
        const ws = p.ws = new WebSocket(`${proto}://${location.host}/api/term?${q}`);
        ws.binaryType = 'arraybuffer';
        ws.onmessage = e => {
          if (typeof e.data === 'string') {
            let m = null;
            try { m = JSON.parse(e.data); } catch {}
            if (m?.t === 'info') { if (m.cwd !== undefined) p.cwd = m.cwd; p.waiting.splice(0).forEach(r => r(m)); }
            return;
          }
          term.write(new Uint8Array(e.data));
          if (tab !== cur && !tab.activity) { tab.activity = true; renderTab(tab); }
        };
        ws.onclose = () => {
          if (p.gone) return;
          p.ended = true;
          term.write('\r\n\x1b[2m[Sitzung beendet]\x1b[0m\r\n');
          setTimeout(() => drop(p), 700);
        };
        // what runs in it now and where it is: asked from the session, the answer comes on the socket
        p.info = () => new Promise(res => {
          if (p.gone || ws.readyState !== 1) return res({ cwd: p.cwd, busy: false, cmd: '' });
          p.waiting.push(res);
          ws.send(JSON.stringify({ t: 'info' }));
          setTimeout(() => res({ cwd: p.cwd, busy: false, cmd: '' }), 1000);
        });
        term.onData(d => { if (ws.readyState === 1) ws.send(enc.encode(d)); });
        term.onBinary(d => { if (ws.readyState === 1) ws.send(Uint8Array.from(d, c => c.charCodeAt(0) & 255)); });
        term.onResize(({ cols, rows }) => { if (ws.readyState === 1) ws.send(JSON.stringify({ t: 'r', c: cols, r: rows })); });
        term.onTitleChange(t => { p.title = t; if (tab.active === p) renderBar(); });
        term.onBell(() => {
          if (tab !== cur) { tab.bell = true; renderTab(tab); }
          if ((!isFront() || tab !== cur) && Date.now() - (p.rang || 0) > 5000) {
            p.rang = Date.now();
            Akari.notify(`${Akari.t('Terminal')}: ${tabTitle(tab)}`, { tone: 'warn' });
          }
        });
        term.textarea?.addEventListener('focus', () => setActive(p));
        p.el.addEventListener('pointerdown', () => setActive(p));
        term.attachCustomKeyEventHandler(e => keys(e, p));
        host.addEventListener('contextmenu', e => menu(e, p));
        dropTarget(p, host);
        tab.active ||= p;
        setActive(p);
        requestAnimationFrame(() => tab.panes.forEach(x => { try { x.fit.fit(); } catch {} }));
        return p;
      };
      const setActive = p => {
        const tab = p.tab;
        tab.active = p;
        tab.panes.forEach(x => x.el.classList.toggle('is-active', x === p && tab.panes.length > 1));
        if (tab === cur) renderBar();
      };
      // a pane goes: its shell ended or it was closed; the last pane takes the tab, the last tab the window
      const drop = p => {
        if (p.gone) return;
        p.gone = true;
        p.waiting.splice(0).forEach(r => r({ cwd: p.cwd, busy: false, cmd: '' }));
        if (p.ws.readyState <= 1) p.ws.close();
        const tab = p.tab, i = tab.panes.indexOf(p);
        tab.panes.splice(i, 1);
        p.el.remove();
        setTimeout(() => { try { p.term.dispose(); } catch {} }, 400);   // xterm 5.3: the canvas addon throws while it is torn down
        if (closingAll) return;
        if (tab.panes.length) {
          if (tab.active === p) tab.active = null;
          setActive(tab.panes[Math.max(0, i - 1)]);
          if (tab.panes.length === 1) tab.dir = 'row';
          tab.el.classList.toggle('term__panes--col', tab.dir === 'column');
          if (tab === cur) { renderBar(); tab.active.term.focus(); }
          return;
        }
        const t = tabs.indexOf(tab);
        tabs.splice(t, 1);
        tab.el.remove();
        tab.btn.remove();
        if (!tabs.length) { closingAll = true; win.close(); return; }
        if (tab === cur) showTab(tabs[Math.max(0, t - 1)]); else renderBar();
      };
      const closePane = async p => {
        if (p.ended) return drop(p);
        const i = await p.info();
        const what = p.tab.panes.length > 1 ? 'Bereich schließen?' : tabs.length > 1 ? 'Tab schließen?' : 'Terminal schließen?';
        if (i.busy && !await confirmBusy([i], what)) return p.term.focus();
        drop(p);
      };
      const split = async (dir, from = cur?.active) => {
        if (!from) return;
        const tab = from.tab;
        if (tab.panes.length >= MAX_PANES) return Facet.toast(Akari.t('Mehr als vier Bereiche passen nicht in einen Tab.'), { tone: 'warn' });
        if (tab.panes.length > 1 && tab.dir !== dir) return Facet.toast(Akari.t('Ein Tab teilt sich nur in eine Richtung.'), { tone: 'warn' });
        tab.dir = dir;
        const { cwd } = await from.info();
        addPane(tab, { cwd, after: from }).term.focus();
      };
      const tabHere = async (from = cur?.active) => {
        const cwd = from ? (await from.info()).cwd : args.cwd;
        newTab({ cwd });
      };

      /* ---------- font size ---------- */
      const zoom = d => {
        size = d === 0 ? 13 : clampSize(size + d);
        savePrefs({ size });
        live().forEach(p => { p.term.options.fontSize = size; });
        fitTab();
      };

      /* ---------- search ---------- */
      const fq = find.querySelector('.term__find-q'), fcase = find.querySelector('[data-case]');
      const search = (back, incremental = false) => {
        const p = cur?.active, q = fq.value;
        if (!p?.search) return;
        if (!q) { p.search.clearDecorations?.(); p.term.clearSelection(); find.classList.remove('is-none'); return; }
        const o = { caseSensitive: fcase.getAttribute('aria-pressed') === 'true', incremental };
        const hit = back ? p.search.findPrevious(q, o) : p.search.findNext(q, o);
        find.classList.toggle('is-none', !hit);
      };
      const openFind = () => {
        find.hidden = false;
        const sel = cur?.active?.term.getSelection();
        if (sel && !sel.includes('\n')) fq.value = sel;
        fq.focus();
        fq.select();
        requestAnimationFrame(fitTab);
      };
      const closeFind = () => {
        find.hidden = true;
        find.classList.remove('is-none');
        cur?.panes.forEach(p => p.search?.clearDecorations?.());
        requestAnimationFrame(fitTab);
        cur?.active?.term.focus();
      };
      find.addEventListener('submit', e => e.preventDefault());
      fq.addEventListener('input', () => search(false, true));
      fq.addEventListener('keydown', e => {
        if (e.key === 'Enter') { e.preventDefault(); search(e.shiftKey); }
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeFind(); }
      });
      fcase.addEventListener('click', () => { fcase.setAttribute('aria-pressed', fcase.getAttribute('aria-pressed') !== 'true'); search(false, true); fq.focus(); });
      find.querySelector('[data-prev]').addEventListener('click', () => search(true));
      find.querySelector('[data-next]').addEventListener('click', () => search(false));
      find.querySelector('[data-close]').addEventListener('click', closeFind);

      /* ---------- copy and paste ----------
         ⌘C/⌘V on a Mac work as in any text field; elsewhere Ctrl+Shift+C/V
         (Ctrl+C stays the interrupt it is in a shell). A copy goes to Akari's
         clipboard, so the Linux apps get it too. */
      const copy = p => {
        const sel = p.term.getSelection();
        if (!sel) return false;
        Akari.clip.set(sel);
        return true;
      };
      const paste = async p => {
        const text = await Akari.clip.read();
        if (text) p.term.paste(text);
        p.term.focus();
      };

      /* ---------- keys ---------- */
      const keys = (e, p) => {
        if (e.type !== 'keydown') return true;
        // letters by their place (a German layout has them where a US one does), the rest by what it types
        const k = e.code?.startsWith('Key') ? e.code.slice(3).toLowerCase() : e.key.length === 1 ? e.key.toLowerCase() : e.key;
        const act = f => { e.preventDefault(); e.stopPropagation(); f(); return false; };
        const mod = (e.ctrlKey && !e.metaKey) || (MAC && e.metaKey && !e.ctrlKey);
        // font size: Ctrl or ⌘ with + − 0, Shift or not (+ needs Shift on a US layout)
        if (mod && !e.altKey) {
          if (['+', '=', '*'].includes(k) || e.code === 'NumpadAdd') return act(() => zoom(1));
          if (k === '-' || e.code === 'NumpadSubtract') return act(() => zoom(-1));
          if ((k === '0' && !e.shiftKey) || e.code === 'Numpad0') return act(() => zoom(0));
        }
        if (e.ctrlKey && e.shiftKey && !e.metaKey) {
          if (e.altKey) return k === 'd' ? act(() => split('column', p)) : true;
          switch (k) {
            case 'c': return act(() => copy(p));
            case 'v': return act(() => paste(p));
            case 't': return act(() => tabHere(p));
            case 'w': return act(() => closePane(p));
            case 'd': return act(() => split('row', p));
            case 'f': return act(openFind);
            case 'PageUp': return act(() => stepTab(-1));
            case 'PageDown': return act(() => stepTab(1));
          }
        }
        if (MAC && e.metaKey && !e.ctrlKey && !e.altKey) {
          switch (k) {
            case 'f': return act(openFind);
            case 'd': return act(() => split(e.shiftKey ? 'column' : 'row', p));
            case 'k': return act(() => p.term.clear());
          }
        }
        // Alt+1…9: that tab (9: the last)
        const n = /^Digit[1-9]$/.test(e.code) ? +e.code.slice(5) : 0;
        if (n && e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && tabs.length > 1) {
          return act(() => showTab(n === 9 ? tabs[tabs.length - 1] : tabs[n - 1]));
        }
        return true;
      };

      /* ---------- context menu ---------- */
      const menu = (e, p) => {
        const has = p.term.hasSelection(), many = p.tab.panes.length;
        Akari.menu(e, [
          { label: 'Kopieren', icon: 'i-copy', hint: KEY('⌘C', '⌃⇧C'), disabled: !has, act: () => { copy(p); p.term.focus(); } },
          { label: 'Einfügen', icon: 'i-paste', hint: KEY('⌘V', '⌃⇧V'), act: () => paste(p) },
          { label: 'Alles auswählen', icon: 'i-max', act: () => { p.term.selectAll(); p.term.focus(); } },
          { label: 'Suchen …', icon: 'i-search', hint: KEY('⌘F', '⌃⇧F'), act: openFind },
          { label: 'Leeren', icon: 'i-x', hint: KEY('⌘K', ''), act: () => { p.term.clear(); p.term.focus(); } },
          '-',
          { label: 'Neuer Tab', icon: 'i-plus', hint: '⌃⇧T', act: () => tabHere(p) },
          { label: 'Rechts teilen', icon: 'i-split-v', hint: KEY('⌘D', '⌃⇧D'), disabled: many >= MAX_PANES || (many > 1 && p.tab.dir !== 'row'), act: () => split('row', p) },
          { label: 'Unten teilen', icon: 'i-split-h', hint: KEY('⌘⇧D', '⌃⌥⇧D'), disabled: many >= MAX_PANES || (many > 1 && p.tab.dir !== 'column'), act: () => split('column', p) },
          { label: 'In Dateien öffnen', icon: 'i-folder', act: async () => Akari.open('files', { path: (await p.info()).cwd }, { fresh: true }) },
          '-',
          { label: 'Schrift größer', icon: 'i-plus', hint: KEY('⌘+', '⌃+'), act: () => zoom(1) },
          { label: 'Schrift kleiner', icon: 'i-min', hint: KEY('⌘−', '⌃−'), act: () => zoom(-1) },
          { label: 'Originalgröße', icon: 'i-restore', hint: KEY('⌘0', '⌃0'), disabled: size === 13, act: () => zoom(0) },
          '-',
          { label: many > 1 ? 'Bereich schließen' : tabs.length > 1 ? 'Tab schließen' : 'Fenster schließen', icon: 'i-x', hint: '⌃⇧W', act: () => closePane(p) },
        ]);
      };

      /* ---------- drop: files from Dateien become their paths; from the computer, they are uploaded here first ---------- */
      const dropTarget = (p, host) => {
        const wants = e => [...e.dataTransfer.types].some(t => t === 'application/x-akari-files' || t === 'Files');
        host.addEventListener('dragover', e => {
          if (!wants(e)) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = 'copy';
          p.el.classList.add('is-drop');
        });
        host.addEventListener('dragleave', e => { if (!host.contains(e.relatedTarget)) p.el.classList.remove('is-drop'); });
        host.addEventListener('drop', async e => {
          p.el.classList.remove('is-drop');
          if (!wants(e)) return;
          e.preventDefault();
          setActive(p);
          const ours = e.dataTransfer.getData('application/x-akari-files');
          if (ours) {
            let paths = [];
            try { paths = JSON.parse(ours); } catch {}
            if (paths.length) p.term.paste(paths.map(shellPath).join(' ') + ' ');
            return p.term.focus();
          }
          const files = [...e.dataTransfer.files];
          if (!files.length) return;
          const { cwd } = await p.info();
          const fd = new FormData();
          files.forEach(f => fd.append('files', f, f.name));
          Facet.toast(`${Akari.t('Lade hoch')}: ${files.length === 1 ? files[0].name : `${files.length} ${Akari.t('Dateien')}`} …`);
          try {
            const r = await fetch(`/api/fs/upload?path=${encodeURIComponent(cwd)}`, { method: 'POST', body: fd });
            const data = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(data.detail || r.statusText);
            if (data.saved?.length) p.term.paste(data.saved.map(n => shellPath(join(cwd, n))).join(' ') + ' ');
          } catch (err) {
            Facet.toast(`${Akari.t('Hochladen ging nicht')}: ${Akari.t(err.message)}`, { tone: 'err' });
          }
          p.term.focus();
        });
      };

      add.addEventListener('click', () => tabHere());
      bar.addEventListener('wheel', e => { if (e.deltaY) { tabsEl.scrollLeft += e.deltaY; e.preventDefault(); } }, { passive: false });

      const onTheme = () => { const th = theme(); live().forEach(p => { p.term.options.theme = th; }); };
      Akari.on('theme', onTheme);

      newTab({ cwd: args.cwd, run: args.run });

      // p10k's icons need MesloLGS NF: once it is there, measure the cells again
      Promise.all([...['400', '700'].map(w => document.fonts?.load(`${w} 13px "MesloLGS NF"`)),
                   document.fonts?.load('13px "Akari Symbols"', '\u{F0000}')]).catch(() => {}).then(() => {
        live().forEach(p => { p.term.options.fontFamily = FONT; });
        fitTab();
      });

      return {
        focus: () => cur?.active?.term.focus(),
        resize: fitTab,
        // opened again from Dateien or a .desktop file while this window is in front: a new tab
        args: a => { if (a && (a.cwd !== undefined || a.run)) newTab({ cwd: a.cwd, run: a.run }); },
        close: async () => {
          if (!closingAll) {
            const busy = (await Promise.all(live().map(p => p.info()))).filter(i => i.busy);
            if (busy.length && !await confirmBusy(busy, 'Terminal schließen?')) return false;
          }
          closingAll = true;
          live().forEach(drop);
        },
      };
    },
  });
})();
