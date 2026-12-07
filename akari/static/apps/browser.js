/* Browser: Akari's own web browser, Chromium underneath (akari/browser.py).

   Not a Linux app in a VNC window: Chromium runs on the server without a
   screen, and everything around the page is Akari: the tabs, the address
   bar, the new-tab page, the context menu, the menus of <select>, the
   page's alert/confirm/prompt, the file picker for uploads and the downloads.
   Only the page itself arrives, as pictures of the tab in front, drawn on a
   canvas; the pointer and the keys go back as Chromium's own input events.

   One browser per desktop, one window for it, with tabs. Closing the window
   ends Chromium; its tabs come back the next time. */
(() => {
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const MAC = /Mac|iPhone|iPad/.test(navigator.platform);
  // Chromium's modifier bits: Alt 1, Ctrl 2, Meta 4, Shift 8. On a Mac ⌘ is Ctrl for the page (it runs on Linux)
  const mods = e => (e.altKey ? 1 : 0) | ((e.ctrlKey || (MAC && e.metaKey)) ? 2 : 0) | (e.shiftKey ? 8 : 0);
  const BUTTONS = ['left', 'middle', 'right', 'back', 'forward'];

  Akari.register('browser', {
    title: 'Browser', icon: 'i-globe', art: 'web', size: [1180, 760], order: 39, dock: true, desk: true,
    keywords: ['web', 'internet', 'chromium', 'chrome', 'surfen', 'www'],
    create(win) {
      win.body.classList.add('br');
      win.body.innerHTML = `
        <div class="br__tabs" role="tablist" aria-label="Tabs">
          <div class="br__tablist" data-tabs translate="no"></div>
          <button class="br__newtab" data-new title="Neuer Tab" aria-label="Neuer Tab"><svg><use href="#i-plus"/></svg></button>
        </div>
        <div class="br__bar">
          <button class="br__btn" data-back title="Zurück" aria-label="Zurück" disabled><svg><use href="#i-back"/></svg></button>
          <button class="br__btn br__btn--fwd" data-fwd title="Vorwärts" aria-label="Vorwärts" disabled><svg><use href="#i-back"/></svg></button>
          <button class="br__btn" data-reload title="Neu laden" aria-label="Neu laden"><svg><use href="#i-refresh"/></svg></button>
          <form class="br__addr" data-form>
            <svg class="br__addr-icon"><use href="#i-search"/></svg>
            <input class="br__url" data-url type="text" spellcheck="false" autocomplete="off" autocapitalize="off"
                   placeholder="Suchen oder Adresse eingeben" aria-label="Adresse">
          </form>
          <button class="br__btn" data-menu title="Mehr" aria-label="Mehr"><svg><use href="#i-dots"/></svg></button>
        </div>
        <div class="br__progress" data-progress hidden></div>
        <div class="br__view" data-view>
          <canvas class="br__canvas" data-canvas></canvas>
          <textarea class="br__keys" data-keys aria-label="Seite" autocomplete="off" autocapitalize="off" spellcheck="false"></textarea>
          <div class="br__home" data-home hidden>
            <svg class="br__home-art"><use href="#app-web"/></svg>
            <form class="br__home-form" data-home-form>
              <svg><use href="#i-search"/></svg>
              <input class="br__home-input" data-home-input type="text" spellcheck="false" autocomplete="off"
                     placeholder="Suchen oder Adresse eingeben" aria-label="Suchen oder Adresse eingeben">
            </form>
          </div>
          <div class="br__crash" data-crash hidden>
            <p>Dieser Tab ist abgestürzt.</p>
            <button class="f-btn f-btn--sm f-btn--primary" data-crash-reload>Neu laden</button>
          </div>
          <div class="br__ask f-glass f-glass--hi" data-files hidden>
            <span data-files-say>Die Seite möchte eine Datei von dir.</span>
            <input type="file" hidden data-files-input>
            <button class="f-btn f-btn--sm f-btn--primary" data-files-pick>Datei wählen …</button>
            <button class="f-btn f-btn--sm f-btn--ghost" data-files-cancel>Abbrechen</button>
          </div>
          <div class="xapp__veil" data-veil>
            <svg class="xapp__icon"><use href="#i-globe"/></svg>
            <span class="f-status f-status--warn" data-say>Browser startet …</span>
            <button class="f-btn f-btn--sm" data-retry hidden>Noch einmal</button>
          </div>
        </div>`;
      const q = s => win.body.querySelector(s);
      const view = q('[data-view]'), canvas = q('[data-canvas]'), keys = q('[data-keys]');
      const url = q('[data-url]'), veil = q('[data-veil]');
      const g = canvas.getContext('2d', { alpha: false });
      let ws = null, closing = false, state = { tabs: [], active: null }, editing = false, retryIn = 500;
      let lastPointer = { clientX: 0, clientY: 0 }, dialogOpen = false;

      const say = (text, tone = 'warn', retry = null) => {
        const s = q('[data-say]');
        s.textContent = text; s.className = `f-status f-status--${tone}`;
        const r = q('[data-retry]');
        r.hidden = !retry; if (retry) r.textContent = retry;
        veil.hidden = false;
      };
      const send = m => { if (ws?.readyState === 1) ws.send(JSON.stringify(m)); };
      const active = () => state.tabs.find(t => t.id === state.active);
      // the address as people read it: "Köln", not "K%C3%B6ln" (what goes back is still a valid address)
      const shown = u => { try { return decodeURI(u || ''); } catch { return u || ''; } };
      const focusPage = () => { if (!dialogOpen) keys.focus({ preventScroll: true }); };

      /* ---------- the line to Chromium ---------- */
      let frame = null, drawing = false;
      const draw = async () => {
        if (drawing || !frame) return;
        drawing = true;
        const blob = frame; frame = null;
        try {
          const bmp = await createImageBitmap(blob);
          if (canvas.width !== bmp.width || canvas.height !== bmp.height) { canvas.width = bmp.width; canvas.height = bmp.height; }
          g.drawImage(bmp, 0, 0);
          bmp.close?.();
        } catch {}
        drawing = false;
        if (frame) draw();
      };

      const size = () => {
        const r = view.getBoundingClientRect();
        if (r.width < 20 || r.height < 20) return;
        send({ t: 'size', w: Math.round(r.width), h: Math.round(r.height), dpr: Math.min(devicePixelRatio || 1, 2) });
      };

      const connect = () => {
        if (closing) return;
        const proto = location.protocol === 'https:' ? 'wss' : 'ws';
        ws = new WebSocket(`${proto}://${location.host}/api/browser/ws?lang=${encodeURIComponent(Akari.locale())}`);
        ws.binaryType = 'blob';
        ws.onopen = () => { retryIn = 500; size(); };
        ws.onmessage = e => {
          if (typeof e.data !== 'string') { frame = e.data; draw(); return; }
          let m; try { m = JSON.parse(e.data); } catch { return; }
          on[m.t]?.(m);
        };
        ws.onclose = e => {
          ws = null;
          if (closing) return;
          if (e.code === 4000) { closing = true; win.close(); return; }          // Chromium ended
          if (e.code === 4001) { say('Der Browser ist in einem anderen Tab geöffnet.', 'warn', 'Hierher holen'); return; }
          if (e.code === 4500) { say(q('[data-say]').dataset.err || 'Der Browser ließ sich nicht starten.', 'err', 'Noch einmal'); return; }
          say('Verbindung zum Browser verloren … ', 'warn');
          setTimeout(() => { if (!closing && !ws) connect(); }, retryIn);
          retryIn = Math.min(retryIn * 2, 8000);
        };
      };
      q('[data-retry]').addEventListener('click', () => { q('[data-retry]').hidden = true; say('Verbinde …'); connect(); });

      /* ---------- what the browser tells ---------- */
      const tabsEl = q('[data-tabs]');
      const render = () => {
        const a = active();
        veil.hidden = true;
        // tabs: changed in place, so a click in progress and the scroll position survive
        const have = new Map([...tabsEl.children].map(el => [el.dataset.id, el]));
        state.tabs.forEach((t, i) => {
          let el = have.get(t.id);
          if (!el) {
            el = document.createElement('div');
            el.className = 'br__tab';
            el.dataset.id = t.id;
            el.setAttribute('role', 'tab');
            el.innerHTML = '<span class="br__tab-icon"></span><span class="br__tab-title"></span><button class="br__tab-x" aria-label="Tab schließen" title="Tab schließen"><svg><use href="#i-x"/></svg></button>';
          }
          have.delete(t.id);
          if (tabsEl.children[i] !== el) tabsEl.insertBefore(el, tabsEl.children[i] || null);
          el.classList.toggle('is-active', t.id === state.active);
          el.setAttribute('aria-selected', String(t.id === state.active));
          const title = t.url ? t.title : Akari.t(t.title);     // page titles stay as the page wrote them
          el.title = title;
          el.querySelector('.br__tab-title').textContent = title;
          const icon = t.loading ? '<span class="br__spin"></span>'
            : t.icon ? `<img src="${esc(t.icon)}" alt="" draggable="false">` : '<svg><use href="#i-globe"/></svg>';
          const ic = el.querySelector('.br__tab-icon');
          if (ic.dataset.k !== icon) { ic.dataset.k = icon; ic.innerHTML = icon; }
        });
        have.forEach(el => el.remove());
        tabsEl.querySelector('.is-active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });

        q('[data-back]').disabled = !a?.back;
        q('[data-fwd]').disabled = !a?.forward;
        const rel = q('[data-reload]');
        rel.querySelector('use').setAttribute('href', a?.loading ? '#i-x' : '#i-refresh');
        rel.title = a?.loading ? 'Laden abbrechen' : 'Neu laden';
        q('[data-progress]').hidden = !a?.loading;
        if (!editing) url.value = shown(a?.url);
        win.setTitle(a ? a.title : 'Browser');
        const blank = a && !a.url && !a.loading && !a.back;
        const home = q('[data-home]');
        if (blank && home.hidden) { q('[data-home-input]').value = ''; setTimeout(() => q('[data-home-input]').focus({ preventScroll: true }), 0); }
        home.hidden = !blank;
        q('[data-crash]').hidden = !a?.crashed;
      };

      const ask = async m => {
        dialogOpen = true;
        const from = m.origin ? `${m.origin} sagt` : 'Die Seite sagt';
        let res;
        if (m.type === 'alert') { await Akari.ask({ title: from, text: m.message, ok: 'OK' }); res = { accept: true }; }
        else if (m.type === 'confirm') res = { accept: await Akari.ask({ title: from, text: m.message, ok: 'OK' }) };
        else if (m.type === 'prompt') {
          const v = await Akari.ask({ title: from, text: m.message, label: 'Antwort', value: m.value, ok: 'OK' });
          res = v === null ? { accept: false } : { accept: true, text: v };
        } else res = { accept: await Akari.ask({ title: 'Diese Seite verlassen?', text: 'Was du eingegeben hast, geht vielleicht verloren.', ok: 'Verlassen', danger: true }) };
        dialogOpen = false;
        send({ t: 'dialog', ...res });
        focusPage();
      };

      let probeWait = null;
      const on = {
        state: m => { state = m; render(); },
        ended: () => { closing = true; win.close(); },
        error: m => { q('[data-say]').dataset.err = m.text; },
        notice: m => Facet.toast(m.text, { tone: 'warn' }),
        cursor: m => { canvas.style.cursor = m.cursor; },
        copied: m => Akari.clip.set(m.text),
        dialog: ask,
        'dialog-closed': () => {},
        probe: m => { probeWait?.(m); probeWait = null; },
        select: m => {
          const groups = new Set(m.options.map(o => o.group).filter(Boolean)).size > 0;
          let group = null;
          const items = [];
          m.options.forEach(o => {
            if (groups && o.group !== group) { group = o.group; if (items.length) items.push('-'); }
            items.push({ label: o.label || ' ', icon: o.selected ? 'i-chev' : 'br-none', disabled: o.disabled, act: () => { send({ t: 'select', i: o.i }); focusPage(); } });
          });
          Akari.menu({ preventDefault() {}, target: canvas, clientX: lastPointer.clientX, clientY: lastPointer.clientY }, items);
          const ctx = document.getElementById('ctx');
          ctx.classList.add('br-select');
          ctx.querySelector('button:has(use[href="#i-chev"])')?.focus({ preventScroll: true });
          const off = () => { if (ctx.hidden) { ctx.classList.remove('br-select'); send({ t: 'select', i: -1 }); clearInterval(watch); } };
          const watch = setInterval(off, 200);
        },
        files: m => {
          const bar = q('[data-files]');
          q('[data-files-input]').multiple = !!m.multiple;
          q('[data-files-say]').textContent = m.multiple ? 'Die Seite möchte Dateien von dir.' : 'Die Seite möchte eine Datei von dir.';
          bar.hidden = false;
          q('[data-files-pick]').focus({ preventScroll: true });
        },
        download: m => {
          if (m.state === 'begin') Facet.toast(`Lädt herunter: ${m.name}`, { tone: 'ok' });
          else if (m.state === 'done') Akari.notify(`Heruntergeladen nach Downloads: ${m.name}`);
          else Akari.notify(`Download fehlgeschlagen: ${m.name}`, { tone: 'err' });
        },
      };

      /* ---------- uploads: the page's <input type=file> picks on this computer ---------- */
      const filesDone = ids => { q('[data-files]').hidden = true; send({ t: 'files', ids }); focusPage(); };
      q('[data-files-pick]').addEventListener('click', () => q('[data-files-input]').click());
      q('[data-files-cancel]').addEventListener('click', () => filesDone([]));
      q('[data-files-input]').addEventListener('change', async e => {
        const files = [...e.target.files];
        e.target.value = '';
        if (!files.length) return;
        const sayEl = q('[data-files-say]');
        const ids = [];
        for (const [i, f] of files.entries()) {
          sayEl.textContent = files.length > 1 ? `Lädt ${i + 1} von ${files.length}: ${f.name} …` : `Lädt ${f.name} …`;
          const fd = new FormData();
          fd.append('file', f, f.name);
          try { ids.push((await Akari.api('/api/browser/upload', { method: 'POST', body: fd })).id); } catch {}
        }
        filesDone(ids);
      });

      /* ---------- the bar ---------- */
      const go = text => { editing = false; send({ t: 'go', text }); focusPage(); };
      q('[data-form]').addEventListener('submit', e => { e.preventDefault(); go(url.value); });
      q('[data-home-form]').addEventListener('submit', e => { e.preventDefault(); const v = q('[data-home-input]').value; if (v.trim()) go(v); });
      url.addEventListener('focus', () => { editing = true; requestAnimationFrame(() => url.select()); });
      url.addEventListener('blur', () => { editing = false; url.value = shown(active()?.url); });
      url.addEventListener('keydown', e => { if (e.key === 'Escape') { url.value = shown(active()?.url); url.blur(); focusPage(); } });
      q('[data-back]').addEventListener('click', () => { send({ t: 'back' }); focusPage(); });
      q('[data-fwd]').addEventListener('click', () => { send({ t: 'forward' }); focusPage(); });
      q('[data-reload]').addEventListener('click', e => { send(active()?.loading ? { t: 'stop' } : { t: 'reload', hard: e.shiftKey }); focusPage(); });
      q('[data-crash-reload]').addEventListener('click', () => send({ t: 'reload' }));
      const newTab = (text, background = false) => send({ t: 'new', text, background });
      q('[data-new]').addEventListener('click', () => newTab());
      q('[data-menu]').addEventListener('click', e => {
        const r = e.currentTarget.getBoundingClientRect();
        Akari.menu({ preventDefault() {}, target: e.currentTarget, clientX: r.right - 220, clientY: r.bottom + 4 }, [
          { label: 'Neuer Tab', icon: 'i-plus', hint: MAC ? '⌘T' : 'Strg+T', act: () => newTab() },
          { label: 'Neu laden ohne Cache', icon: 'i-refresh', act: () => send({ t: 'reload', hard: true }) },
          { label: 'Adresse kopieren', icon: 'i-link', disabled: !active()?.url, act: () => Akari.clip.set(active().url) },
          '-',
          { label: 'Downloads öffnen', icon: 'i-down', act: () => Akari.open('files', { path: 'Downloads' }) },
          { label: 'Tab schließen', icon: 'i-x', hint: MAC ? '⌘W' : 'Strg+W', act: () => state.active && send({ t: 'close', id: state.active }) },
        ]);
      });
      tabsEl.addEventListener('click', e => {
        const tab = e.target.closest('.br__tab');
        if (!tab) return;
        if (e.target.closest('.br__tab-x')) send({ t: 'close', id: tab.dataset.id });
        else { send({ t: 'activate', id: tab.dataset.id }); focusPage(); }
      });
      tabsEl.addEventListener('auxclick', e => { const tab = e.target.closest('.br__tab'); if (tab && e.button === 1) { e.preventDefault(); send({ t: 'close', id: tab.dataset.id }); } });
      tabsEl.addEventListener('dblclick', e => { if (e.target === tabsEl) newTab(); });
      tabsEl.addEventListener('contextmenu', e => {
        const tab = e.target.closest('.br__tab');
        if (!tab) return;
        const t = state.tabs.find(x => x.id === tab.dataset.id);
        Akari.menu(e, [
          { label: 'Neu laden', icon: 'i-refresh', act: () => { send({ t: 'activate', id: t.id }); send({ t: 'reload' }); } },
          { label: 'Duplizieren', icon: 'i-copy', disabled: !t?.url, act: () => newTab(t.url) },
          { label: 'Adresse kopieren', icon: 'i-link', disabled: !t?.url, act: () => Akari.clip.set(t.url) },
          '-',
          { label: 'Andere Tabs schließen', icon: 'i-x', disabled: state.tabs.length < 2, act: () => state.tabs.filter(x => x.id !== t.id).forEach(x => send({ t: 'close', id: x.id })) },
          { label: 'Tab schließen', icon: 'i-x', act: () => send({ t: 'close', id: t.id }) },
        ]);
      });
      // a tab dragged to another place in the row
      let drag = null;
      tabsEl.addEventListener('pointerdown', e => {
        const tab = e.target.closest('.br__tab');
        if (!tab || e.button !== 0 || e.target.closest('.br__tab-x')) return;
        drag = { id: tab.dataset.id, x: e.clientX, moved: false };
      });
      addEventListener('pointermove', e => {
        if (!drag) return;
        if (!drag.moved && Math.abs(e.clientX - drag.x) < 6) return;
        drag.moved = true;
        const over = document.elementFromPoint(e.clientX, e.clientY)?.closest('.br__tab');
        if (!over || over.dataset.id === drag.id || !tabsEl.contains(over)) return;
        const to = [...tabsEl.children].indexOf(over);
        const i = state.tabs.findIndex(t => t.id === drag.id);
        if (i < 0 || to === i) return;
        const [t] = state.tabs.splice(i, 1);
        state.tabs.splice(to, 0, t);
        render();
        send({ t: 'move', id: drag.id, to });
      });
      addEventListener('pointerup', () => { drag = null; });

      /* ---------- the pointer on the page ---------- */
      const at = e => { const r = canvas.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
      let clicks = { n: 0, t: 0, x: 0, y: 0 }, pending = null, buttons = 0;
      const mouse = (type, e, extra = {}) => send({ t: 'mouse', type, ...at(e), mods: mods(e), buttons, ...extra });
      canvas.addEventListener('pointerdown', e => {
        lastPointer = { clientX: e.clientX, clientY: e.clientY };
        canvas.setPointerCapture(e.pointerId);
        const now = performance.now();
        clicks.n = (now - clicks.t < 450 && Math.hypot(e.clientX - clicks.x, e.clientY - clicks.y) < 6) ? clicks.n % 3 + 1 : 1;
        clicks = { n: clicks.n, t: now, x: e.clientX, y: e.clientY };
        buttons = e.buttons;
        mouse('down', e, { button: BUTTONS[e.button] || 'left', clicks: clicks.n });
        focusPage();
        e.preventDefault();
      });
      canvas.addEventListener('pointerup', e => {
        buttons = e.buttons;
        mouse('up', e, { button: BUTTONS[e.button] || 'left', clicks: clicks.n });
      });
      canvas.addEventListener('pointermove', e => {
        lastPointer = { clientX: e.clientX, clientY: e.clientY };
        if (pending) { pending = e; return; }
        pending = e;
        requestAnimationFrame(() => { const p = pending; pending = null; buttons = p.buttons; mouse('move', p, { button: p.buttons & 1 ? 'left' : p.buttons & 2 ? 'right' : p.buttons & 4 ? 'middle' : 'none' }); });
      });
      canvas.addEventListener('pointerleave', () => { canvas.style.cursor = ''; });
      canvas.addEventListener('wheel', e => {
        e.preventDefault();
        const k = e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? view.clientHeight : 1;
        mouse('wheel', e, { dx: e.deltaX * k, dy: e.deltaY * k });
      }, { passive: false });
      // the context menu: Akari's, with what is under the pointer
      canvas.addEventListener('contextmenu', async e => {
        e.preventDefault();
        const ev = { preventDefault() {}, target: canvas, clientX: e.clientX, clientY: e.clientY };
        const info = await new Promise(res => { probeWait = res; send({ t: 'probe', ...at(e) }); setTimeout(() => res(null), 800); });
        const a = active(), items = [];
        if (info?.link) items.push(
          { label: 'Link in neuem Tab öffnen', icon: 'i-plus', act: () => newTab(info.link, true) },
          { label: 'Link-Adresse kopieren', icon: 'i-link', act: () => Akari.clip.set(info.link) }, '-');
        if (info?.img) items.push(
          { label: 'Bild in neuem Tab öffnen', icon: 'i-image', act: () => newTab(info.img, true) },
          { label: 'Bildadresse kopieren', icon: 'i-link', act: () => Akari.clip.set(info.img) }, '-');
        if (info?.selection) {
          const short = info.selection.trim().replace(/\s+/g, ' ');
          items.push({ label: 'Kopieren', icon: 'i-copy', act: () => Akari.clip.set(info.selection) },
            { label: `Nach „${short.length > 24 ? short.slice(0, 24) + '…' : short}“ suchen`, icon: 'i-search', act: () => newTab(short) });
        }
        if (info?.editable) items.push({ label: 'Einfügen', icon: 'i-paste', act: paste });
        if (items.length && items[items.length - 1] !== '-') items.push('-');
        items.push(
          { label: 'Zurück', icon: 'i-back', disabled: !a?.back, act: () => send({ t: 'back' }) },
          { label: 'Neu laden', icon: 'i-refresh', act: () => send({ t: 'reload' }) });
        Akari.menu(ev, items);
      });

      /* ---------- the keys ----------
         A transparent text field holds the focus: keys go to the page as
         Chromium key events; what an input method or a dead key composes
         (é, ñ, かな) arrives as text when it is done. Akari keeps the
         browser's own shortcuts for the bar: new tab, close tab, the address,
         reload; copy and paste go through Akari's clipboard. */
      const paste = async () => { const text = await Akari.clip.read(); if (text) send({ t: 'text', text }); focusPage(); };
      const key = (type, e) => send({ t: 'key', type, key: e.key, code: e.code, keyCode: e.keyCode, mods: mods(e), location: e.location, repeat: e.repeat });
      keys.addEventListener('keydown', e => {
        if (e.isComposing || e.keyCode === 229 || e.key === 'Dead') return;
        if (MAC && e.key === 'Meta') { e.preventDefault(); return; }
        const mod = MAC ? e.metaKey : e.ctrlKey;
        const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
        const own = (fn) => { e.preventDefault(); e.stopPropagation(); fn(); };
        if (mod && !e.altKey) {
          if (k === 'l') return own(() => url.focus());
          if (k === 't') return own(() => newTab());
          if (k === 'w') return own(() => state.active && send({ t: 'close', id: state.active }));
          if (k === 'r') return own(() => send({ t: 'reload', hard: e.shiftKey }));
          if (k === 'v' && !e.shiftKey) return own(paste);
          if (k === 'c' || k === 'x') { send({ t: 'copy', cut: k === 'x' }); if (k === 'c') { e.preventDefault(); key('down', e); } else e.preventDefault(); return; }
          if (MAC && k === '[') return own(() => send({ t: 'back' }));
          if (MAC && k === ']') return own(() => send({ t: 'forward' }));
          if (/^[1-9]$/.test(k)) return own(() => { const t = k === '9' ? state.tabs.at(-1) : state.tabs[+k - 1]; if (t) send({ t: 'activate', id: t.id }); });
        }
        if (e.ctrlKey && e.key === 'Tab') return own(() => {
          const i = state.tabs.findIndex(t => t.id === state.active), n = state.tabs.length;
          if (n > 1) send({ t: 'activate', id: state.tabs[(i + (e.shiftKey ? -1 : 1) + n) % n].id });
        });
        if (e.altKey && !mod && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) return own(() => send({ t: e.key === 'ArrowLeft' ? 'back' : 'forward' }));
        if (e.key === 'F5') return own(() => send({ t: 'reload', hard: mod }));
        e.preventDefault();
        e.stopPropagation();
        key('down', e);
      });
      keys.addEventListener('keyup', e => {
        if (e.isComposing || e.keyCode === 229 || e.key === 'Dead' || (MAC && e.key === 'Meta')) return;
        e.preventDefault();
        key('up', e);
      });
      keys.addEventListener('compositionend', e => { if (e.data) send({ t: 'text', text: e.data }); keys.value = ''; });   // emptied at once: an input event after it finds nothing to send twice
      // text that came without key events (dictation, an emoji picker, a phone's keyboard): keys
      // that came as keydown were stopped there and never reach the field
      keys.addEventListener('input', e => {
        if (e.isComposing) return;
        if (keys.value) send({ t: 'text', text: keys.value });
        keys.value = '';
      });
      keys.addEventListener('paste', e => e.preventDefault());

      /* ---------- the window ---------- */
      const ro = new ResizeObserver(() => { clearTimeout(ro.t); ro.t = setTimeout(size, 60); });
      ro.observe(view);
      matchMedia(`(resolution: ${devicePixelRatio}dppx)`).addEventListener?.('change', size);
      setTimeout(connect, 0);

      return {
        focus: () => { if (!q('[data-home]').hidden) q('[data-home-input]').focus({ preventScroll: true }); else focusPage(); },
        close: async () => {
          closing = true;
          ro.disconnect();
          // still connecting: the browser may be starting for this window; end it once the line is up
          if (ws?.readyState === 0) await new Promise(res => { ws.addEventListener('open', res, { once: true }); ws.addEventListener('close', res, { once: true }); setTimeout(res, 5000); });
          ws?.close();
          Akari.api('/api/browser', { method: 'DELETE', quiet: true }).catch(() => {});
          return true;
        },
      };
    },
  });

  // the browser ran before a reload of the page: its window comes back
  const ready = Akari.ready ? Promise.resolve() : new Promise(res => Akari.on('ready', res));
  ready.then(async () => {
    try {
      const st = await Akari.api('/api/browser', { quiet: true });
      if (!st.installed) Akari.unregister('browser');
      else if (st.running) Akari.open('browser');
    } catch {}
  });
})();
