/* Einstellungen: the desktop's own preferences, plus what the workspace says
   about itself. Account and lifecycle belong to Lucent, not here. */
(() => {
  const $ = (s, el) => el.querySelector(s);
  const $$ = (s, el) => [...el.querySelectorAll(s)];

  const duration = s => {
    const d = Math.floor(s / 86400), h = Math.floor(s / 3600) % 24, m = Math.floor(s / 60) % 60;
    if (d) return `${d} ${d === 1 ? 'Tag' : 'Tagen'}, ${h} h`;
    if (h) return `${h} h ${m} min`;
    return `${m} min`;
  };

  Akari.register('settings', {
    title: 'Einstellungen', icon: 'i-gear', art: 'settings', size: [880, 600], order: 90, desk: true,
    create(win, args) {
      const el = document.getElementById('tpl-settings').content.firstElementChild.cloneNode(true);
      win.body.append(el);
      win.body.classList.add('win__body--settings');
      const narrow = matchMedia('(max-width: 639px)');

      /* pages: Persönlich, Netzwerk & Freigaben, System, Verbunden; the account is the card on top */
      // a group's heading goes when none of its pages show (the search, or pages only for admins)
      const groups = () => {
        let head = null, any = false;
        const done = () => { if (head) head.hidden = !any; };
        $$('[data-nav] > *', el).forEach(n => {
          if (n.hasAttribute('data-group')) { done(); head = n; any = false; } else if (!n.hidden) any = true;
        });
        done();
      };
      // pages that are views of their own (apps/drives.js, apps/shares.js): made once, loaded anew each visit
      const views = {};
      const view = name => {
        if (views[name]) return views[name].reload();
        const box = $(`[data-view="${name}"]`, el), make = window.AkariViews?.[name];
        if (box && make) views[name] = make(box);
      };
      const go = page => {
        $$('[data-nav] .f-nav__item, .set__me', el).forEach(a => {
          const on = a.dataset.page === page;
          a.classList.toggle('is-on', on);
          on ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current');
        });
        $$('.page', el).forEach(p => p.hidden = p.dataset.page !== page);
        el.classList.add('is-page');
        $('[data-main]', el).scrollTop = 0;
        if (page === 'workspace') { Akari.loadSystem(); loadHost(); }
        if (page === 'netzwerk') loadNet();
        if (page === 'firewall') loadFw();
        if (page === 'zeit') loadTime();
        if (page === 'konten') loadAccounts();
        if (page === 'schreibtisch') loadDesks();
        if (page === 'ssh') loadSsh();
        if (page === 'software') loadSoftware();
        if (page === 'updates') { loadUpdates(); loadAuto(); }
        if (page === 'tastatur') loadKeyboard();
        if (page === 'konto') fillMe();
        if (page === 'lucent') loadLucent();
        if (page === 'netzlaufwerke') view('drives');
        if (page === 'freigaben') view('shares');
        if (page === 'vpn') view('vpn');
        requestAnimationFrame(() => Facet.layout());
      };
      el.addEventListener('click', e => {
        const n = e.target.closest('[data-page]:not(section)');
        if (n) { e.preventDefault(); go(n.dataset.page); }
        if (e.target.closest('[data-back]')) el.classList.remove('is-page');
      });
      const search = $('[data-search]', el);
      search.addEventListener('input', () => {
        const q = search.value.trim().toLowerCase();
        let any = false;
        $$('[data-nav] .f-nav__item', el).forEach(a => {
          const hit = (!a.hasAttribute('data-admin') || Akari.me?.admin) && (!q || (a.textContent + ' ' + a.dataset.keys).toLowerCase().includes(q));
          a.hidden = !hit; any ||= hit;
        });
        $('[data-none]', el).hidden = any;
        groups();
      });
      search.addEventListener('keydown', e => {
        if (e.key === 'Enter') { const a = $$('[data-nav] .f-nav__item', el).find(x => !x.hidden); if (a) go(a.dataset.page); }
      });

      /* controls ↔ prefs */
      const sync = () => {
        const P = Akari.prefs;
        $$('[data-pref]', el).forEach(i => { i.checked = !!P[i.dataset.pref]; });
        const th = $(`input[name="theme"][value="${P.theme || 'system'}"]`, el); if (th) th.checked = true;
        const dk = $(`input[name="dock"][value="${P.dock}"]`, el); if (dk) dk.checked = true;
        const nv = $(`input[name="nova"][value="${Akari.novaSide()}"]`, el); if (nv) nv.checked = true;
        const nl = $(`input[name="novaLogo"][value="${P.novaLogo || 'none'}"]`, el); if (nl) nl.checked = true;
        const ba = $(`input[name="barAlign"][value="${['left', 'right', 'split'].includes(P.barAlign) ? P.barAlign : 'center'}"]`, el); if (ba) ba.checked = true;
        const bp = $(`input[name="bar"][value="${P.bar === 'top' ? 'top' : 'bottom'}"]`, el); if (bp) bp.checked = true;
        const lg = $(`input[name="lang"][value="${Akari.locale().startsWith('en') ? 'en' : 'de'}"]`, el); if (lg) lg.checked = true;
        $('[data-wall-drop]', el).hidden = !P.wallpaperV;
        const wg = $('[data-pref="widgets"]', el); if (wg) wg.checked = P.widgets !== false;
        const cu = $('[data-pref="cursors"]', el); if (cu) cu.checked = P.cursors !== false;
        // magnification: on unless switched off; strength and reach only while on
        const mg = $('[data-pref="magnify"]', el); if (mg) mg.checked = P.magnify === true;
        $$('[data-mag-opt]', el).forEach(o => { o.hidden = P.magnify !== true; });
        const amount = Math.round((P.magnifyAmount ?? .45) * 100), reach = +(P.magnifyRange || 2.4);
        const ra = $('[data-mag="amount"]', el), rr = $('[data-mag="range"]', el);
        if (ra && document.activeElement !== ra) { ra.value = amount; ra.style.setProperty('--v', `${(amount - 10) / 90 * 100}%`); }
        if (rr && document.activeElement !== rr) { rr.value = reach; rr.style.setProperty('--v', `${(reach - 1) / 3 * 100}%`); }
        $('[data-mag-out="amount"]', el).textContent = `${Akari.t('bis')} ${100 + amount} %`;
        $('[data-mag-out="range"]', el).textContent = `${reach.toLocaleString(Akari.locale(), { maximumFractionDigits: 1 })} ${Akari.t('Symbole zu jeder Seite')}`;
        // with a picture as background, Nova's options mean nothing: they go
        $$('[data-nova-opt]', el).forEach(o => { o.hidden = Akari.wallSource() !== 'nova'; });
        $('[data-nova-grp]', el).hidden = Akari.wallSource() !== 'nova';
        const src = Akari.wallSource(), D = Akari.desk;
        if (D) $('[data-walls]', el).innerHTML = [
          `<button class="wall wall--nova" role="radio" data-wall="nova" aria-checked="${src === 'nova'}"><span class="wall__pic"></span><span class="wall__name">Nova</span></button>`,
          ...D.WALLS.map(([id, name]) => `<button class="wall" role="radio" data-wall="${id}" aria-checked="${src === id}"><img class="wall__pic" src="${D.wallUrl(id)}" alt="" loading="lazy" decoding="async"><span class="wall__name" translate="no">${esc(name)}</span></button>`),
          P.wallpaperV ? `<button class="wall" role="radio" data-wall="own" aria-checked="${src === 'own'}"><img class="wall__pic" src="${D.wallUrl('own')}" alt=""><span class="wall__name">${esc(Akari.t('Eigenes Bild'))}</span></button>`
            : `<button class="wall wall--add" data-wall-pick><span class="wall__pic"><svg><use href="#i-plus"/></svg></span><span class="wall__name">${esc(Akari.t('Eigenes Bild'))}</span></button>`,
        ].join('');
        // the weather in the clock
        const wx = $('[data-pref-on="weather"]', el); if (wx) wx.checked = P.weather !== false;
        $$('[data-wx-opt]', el).forEach(o => { o.hidden = P.weather === false; });
        const wp = $('[data-wx-place-in]', el); if (wp && document.activeElement !== wp) wp.value = P.weatherPlace || '';
        const wu = $(`input[name="weatherUnit"][value="${P.weatherUnit === 'f' ? 'f' : 'c'}"]`, el); if (wu) wu.checked = true;
        // each widget, on or off
        const W = Akari.desk?.WIDGETS || {}, on = Akari.desk?.enabledWidgets() || [];
        $('[data-widget-list]', el).innerHTML = Object.entries(W).filter(([, w]) => !w.admin || Akari.me?.admin).map(([id, w]) => `
          <div class="opt"><span class="opt__txt"><b>${esc(Akari.t(w.title))}</b></span>
            <label class="f-switch"><input type="checkbox" data-widget="${id}"${on.includes(id) ? ' checked' : ''}><i></i><span class="sr">${esc(Akari.t(w.title))}</span></label></div>`).join('');
        $$('[data-swatches] button', el).forEach(b => b.setAttribute('aria-checked', b.dataset.tint === P.tint));
        const hue = $('[data-hue]', el), hin = $('[data-hue-in]', el);
        hue.hidden = P.tint !== 'custom';
        if (document.activeElement !== hin) hin.value = +P.tintH || 0;
        $('[data-tint-name]', el).textContent = $(`[data-swatches] button[data-tint="${P.tint}"]`, el)?.dataset.label || 'Facet · Violett';
        requestAnimationFrame(() => Facet.layout());
      };
      el.addEventListener('change', e => {
        const i = e.target;
        if (i.name === 'theme') return Facet.setTheme(i.value, i.nextElementSibling);
        if (i.name === 'dock') return Akari.set('dock', i.value);
        if (i.name === 'bar') return Akari.set('bar', i.value);
        if (i.name === 'barAlign') return Akari.set('barAlign', i.value);
        if (i.name === 'nova') return Akari.set('nova', i.value);
        if (i.name === 'novaLogo') return Akari.set('novaLogo', i.value);
        if (i.name === 'lang') return window.AkariI18n?.set(i.value);
        if (i.dataset.widget) return i.checked ? Akari.desk?.addWidget(i.dataset.widget) : Akari.desk?.removeWidget(i.dataset.widget);
        if (i.name === 'weatherUnit') return Akari.set('weatherUnit', i.value);
        if (i.matches('[data-wx-place-in]')) return Akari.set('weatherPlace', i.value.trim().slice(0, 80));
        if (i.dataset.prefOn) return Akari.set(i.dataset.prefOn, i.checked);       // on unless switched off
        if (i.dataset.pref) Akari.set(i.dataset.pref, i.checked);
      });
      // Eigene: a hue to pick; it shows while dragging and is kept when let go
      $('[data-hue-in]', el).addEventListener('input', e => { document.documentElement.style.setProperty('--akari-h', e.target.value); dispatchEvent(new Event('akari:hue')); });
      $('[data-hue-in]', el).addEventListener('change', e => Akari.set('tintH', +e.target.value));
      const sw = $('[data-swatches]', el);
      sw.addEventListener('click', e => {
        const b = e.target.closest('button'); if (!b) return;
        Akari.set('tint', b.dataset.tint);
      });
      sw.addEventListener('keydown', e => {
        if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
        const bs = $$('button', sw), i = bs.indexOf(document.activeElement);
        const n = bs[(i + (e.key === 'ArrowRight' ? 1 : -1) + bs.length) % bs.length];
        n.focus(); n.click(); e.preventDefault();
      });

      /* who is signed in */
      const showMe = me => {
        if (!me) return;
        $$('[data-avatar]', el).forEach(a => Akari.avatar(a, me));
        $('[data-avatar-drop]', el).hidden = !me.avatar;
        $$('[data-name]', el).forEach(n => n.textContent = me.fullname);
        $$('[data-fullname]', el).forEach(n => n.textContent = me.fullname);
        $('[data-acct-note]', el).textContent = `${me.name} · UID ${me.uid}${me.admin ? ` · ${Akari.t('darf Konten verwalten')}` : ''}`;
        $$('[data-nav] [data-admin]', el).forEach(n => { n.hidden = !me.admin; });
        groups();
        const n = $('[data-sys="user"]', el); if (n) n.textContent = `${me.fullname} (${me.name}, UID ${me.uid})`;
      };
      const formName = $('[data-form="name"]', el), formPw = $('[data-form="password"]', el);
      const nameDirty = () => {
        const changed = formName.elements.fullname.value.trim() !== (Akari.me?.fullname || '');
        $('button', formName).disabled = !changed || !formName.elements.fullname.value.trim();
        $('[data-state]', formName).textContent = changed ? 'Nicht gesichert' : '';
      };
      const fillMe = () => { if (Akari.me) { formName.elements.fullname.value = Akari.me.fullname; nameDirty(); } };
      formName.addEventListener('input', nameDirty);
      formName.addEventListener('submit', async e => {
        e.preventDefault();
        try {
          await Akari.api('/api/accounts/me', { method: 'PATCH', json: { fullname: formName.elements.fullname.value } });
          await Akari.loadSession(); nameDirty(); Akari.notify('Name gesichert.');
        } catch {}
      });
      formPw.addEventListener('submit', async e => {
        e.preventDefault();
        const f = formPw.elements, rep = $('[data-repeat]', formPw);
        const same = f.new.value === f.new2.value;
        rep.classList.toggle('is-error', !same); $('small', rep).hidden = same;
        if (!same) return;
        try {
          await Akari.api('/api/accounts/me', { method: 'PATCH', json: { old_password: f.old.value, password: f.new.value } });
          formPw.reset(); Akari.notify('Passwort geändert.');
        } catch {}
      });

      /* all accounts (admins) */
      const esc = v => String(v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
      const toUser = v => v.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/ß/g, 'ss')
        .split(/\s+/)[0].replace(/[^a-z0-9_-]/g, '').replace(/^[^a-z]+/, '').slice(0, 32);
      const list = $('[data-accounts]', el);
      let known = [];
      const loadAccounts = async () => {
        if (!Akari.me?.admin) return;
        let r; try { r = await Akari.api('/api/accounts'); } catch { return; }
        known = r.accounts;
        $('[data-listed]', el).checked = r.listed;
        list.innerHTML = known.map(a => `
          <div class="acct-row" data-acct="${esc(a.name)}">
            <span class="f-avatar" data-face="${esc(a.name)}">${esc(a.initial)}</span>
            <span class="opt__txt"><b>${esc(a.fullname)}</b><small>${esc(a.name)} · UID ${a.uid}</small>
              <span class="acct-row__tags">${a.admin ? '<span class="f-badge f-badge--acc">Verwaltet</span>' : ''}${a.active ? '<span class="f-badge f-badge--ok">Angemeldet</span>' : ''}${a.name === Akari.me.name ? '<span class="f-badge">Du</span>' : ''}</span></span>
            <span class="acct-row__act">${a.name === Akari.me.name ? '' : `
              <button class="f-btn f-btn--ghost f-btn--sm" data-acct-act="admin">${a.admin ? 'Nicht mehr verwalten' : 'Verwalten lassen'}</button>
              <button class="f-btn f-btn--ghost f-btn--sm" data-acct-act="password">Passwort</button>
              <button class="f-btn f-btn--danger f-btn--sm f-btn--icon" data-acct-act="remove" aria-label="Konto entfernen"><svg><use href="#i-trash"/></svg></button>`}</span>
          </div>`).join('');
        known.forEach(a => Akari.avatar(list.querySelector(`[data-face="${a.name}"]`), a));
      };
      $('[data-listed]', el).addEventListener('change', async e => {
        try { await Akari.api('/api/accounts/listed', { method: 'PUT', json: { on: e.target.checked } }); } catch {}
        loadAccounts();
      });
      list.addEventListener('click', async e => {
        const b = e.target.closest('[data-acct-act]'); if (!b) return;
        const a = known.find(x => x.name === b.closest('[data-acct]').dataset.acct);
        const path = `/api/accounts/${encodeURIComponent(a.name)}`;
        if (b.dataset.acctAct === 'admin') await Akari.api(path, { method: 'PATCH', json: { admin: !a.admin } }).catch(() => {});
        if (b.dataset.acctAct === 'password') {
          const pw = await Akari.ask({ title: `Neues Passwort für ${a.fullname}`, label: 'Passwort, mindestens 8 Zeichen', value: '', ok: 'Setzen', type: 'password' });
          if (!pw) return;
          try { await Akari.api(path, { method: 'PATCH', json: { password: pw } }); Akari.notify(`Passwort für ${a.name} gesetzt.`); } catch {}
        }
        if (b.dataset.acctAct === 'remove') {
          const ok = await Akari.ask({ title: `${a.fullname} entfernen?`, text: `Das Konto ${a.name}, sein Home und alles darin sind danach weg. Ist es gerade angemeldet, wird es abgemeldet.`, ok: 'Entfernen', danger: true });
          if (!ok) return;
          try { await Akari.api(path, { method: 'DELETE' }); Akari.notify(`${a.name} ist entfernt.`); } catch {}
        }
        loadAccounts();
      });
      const formNew = $('[data-form="new"]', el);
      let userTyped = false;
      formNew.elements.user.addEventListener('input', () => { userTyped = true; });
      formNew.elements.fullname.addEventListener('input', () => { if (!userTyped) formNew.elements.user.value = toUser(formNew.elements.fullname.value); });
      formNew.addEventListener('submit', async e => {
        e.preventDefault();
        const f = formNew.elements, state = $('[data-state]', formNew);
        state.textContent = 'Lege Konto und Home an …';
        try {
          await Akari.api('/api/accounts', { method: 'POST', json: { name: f.user.value, fullname: f.fullname.value, password: f.password.value, admin: f.admin.checked } });
          Akari.notify(`${f.user.value} ist angelegt.`);
          formNew.reset(); userTyped = false; state.textContent = '';
          loadAccounts();
        } catch (err) { state.textContent = err.message; }
      });

      /* desktops of this account */
      const deskBox = $('[data-desks]', el);
      let desks = [];
      const loadDesks = async () => {
        let r; try { r = await Akari.api('/api/desktops'); } catch { return; }
        desks = r.desktops;
        const here = Akari.me?.desktop?.id;
        deskBox.innerHTML = desks.map(d => `
          <div class="acct-row" data-desk="${esc(d.id)}">
            <span class="f-tile"><svg><use href="#i-window"/></svg></span>
            <span class="opt__txt"><b>${esc(d.name)}</b><small>${d.apps.length ? `${esc(d.apps.join(', '))} läuft` : 'Keine App läuft'}</small>
              ${d.id === here ? '<span class="acct-row__tags"><span class="f-badge f-badge--acc">Dieser Desktop</span></span>' : ''}</span>
            <span class="acct-row__act">
              <button class="f-btn f-btn--ghost f-btn--sm" data-desk-act="rename">Umbenennen</button>
              ${d.id === here ? '' : '<button class="f-btn f-btn--danger f-btn--sm f-btn--icon" data-desk-act="remove" aria-label="Desktop entfernen"><svg><use href="#i-trash"/></svg></button>'}
            </span>
          </div>`).join('');
      };
      deskBox.addEventListener('click', async e => {
        const b = e.target.closest('[data-desk-act]'); if (!b) return;
        const d = desks.find(x => x.id === b.closest('[data-desk]').dataset.desk);
        if (b.dataset.deskAct === 'rename') {
          const name = await Akari.ask({ title: 'Desktop umbenennen', label: 'Name', value: d.name, ok: 'Umbenennen' });
          if (!name) return;
          await Akari.api(`/api/desktops/${d.id}`, { method: 'PATCH', json: { name } }).catch(() => {});
          if (d.id === Akari.me?.desktop?.id) {
            await Akari.api('/api/session/desktop', { method: 'POST', json: { id: d.id } }).catch(() => {});
            Akari.loadSession();
          }
        }
        if (b.dataset.deskAct === 'remove') {
          const ok = await Akari.ask({ title: `„${d.name}“ entfernen?`, text: 'Seine Apps werden beendet, sein Browser mit Tabs und Verlauf und sein Aussehen gelöscht. Die Dateien im Home bleiben.', ok: 'Entfernen', danger: true });
          if (!ok) return;
          await Akari.api(`/api/desktops/${d.id}`, { method: 'DELETE' }).catch(() => {});
        }
        loadDesks();
      });

      /* magnification: live while the slider moves, with a look at the dock */
      el.addEventListener('input', e => {
        const r = e.target.closest('[data-mag]'); if (!r) return;
        const v = +r.value;
        r.style.setProperty('--v', `${r.dataset.mag === 'amount' ? (v - 10) / 90 * 100 : (v - 1) / 3 * 100}%`);
        Akari.set(r.dataset.mag === 'amount' ? 'magnifyAmount' : 'magnifyRange', r.dataset.mag === 'amount' ? v / 100 : v);
        Akari.previewMagnify?.();
      });

      /* the account picture */
      el.addEventListener('click', async e => {
        if (e.target.closest('[data-avatar-pick]')) {
          const inp = document.createElement('input');
          inp.type = 'file'; inp.accept = 'image/jpeg,image/png,image/webp,image/gif';
          inp.onchange = async () => {
            const f = inp.files[0]; if (!f) return;
            const fd = new FormData(); fd.append('file', f, f.name);
            try { await Akari.api('/api/accounts/me/avatar', { method: 'POST', body: fd }); await Akari.loadSession(); Akari.notify(Akari.t('Bild gesichert.')); } catch {}
          };
          inp.click();
        }
        if (e.target.closest('[data-avatar-drop]')) {
          try { await Akari.api('/api/accounts/me/avatar', { method: 'DELETE' }); await Akari.loadSession(); } catch {}
        }
      });

      /* background picture, arrangement */
      el.addEventListener('click', e => {
        if (e.target.closest('[data-wall-pick]')) Akari.desk?.pickWallpaper();
        const wt = e.target.closest('[data-wall]'); if (wt) Akari.desk?.setWall(wt.dataset.wall);
        if (e.target.closest('[data-wall-drop]')) Akari.desk?.dropWallpaper();
        if (e.target.closest('[data-reset-layout]')) { Akari.set('layout', { icons: {}, widgets: {} }); Akari.set('hiddenIcons', []); Akari.set('widgetsOff', []); }
      });

      /* software: sudo and apt, as on any Debian */
      const loadSoftware = async () => {
        let r; try { r = await Akari.api('/api/software'); } catch { return; }
        const badge = $('[data-sw-badge]', el);
        badge.className = `f-badge ${r.sudo && r.admin ? 'f-badge--ok' : ''}`;
        badge.textContent = Akari.t(r.sudo && r.admin ? 'Verfügbar' : 'Aus');
        $('[data-sw-state]', el).textContent = Akari.t(!r.sudo ? 'sudo ist nicht installiert.'
          : r.admin ? 'Du darfst sudo nutzen, mit deinem Passwort.' : 'Nur Konten, die verwalten, dürfen sudo nutzen.');
        $('[data-sw-howto]', el).hidden = !(r.sudo && r.admin);
        $('[data-sw-count]', el).textContent = r.packages ? Akari.t('{n} Pakete installiert.').replace('{n}', r.packages.toLocaleString()) : '';
      };

      /* updates: apt in a unit of its own; while it runs, look again every two seconds */
      let upTimer = null, wasRunning = null;
      const loadUpdates = async () => {
        clearTimeout(upTimer);
        let r; try { r = await Akari.api('/api/host/updates', { quiet: true }); } catch { return; }
        const n = r.packages.length, when = r.checked ? new Date(r.checked * 1000).toLocaleString(Akari.locale(), { dateStyle: 'medium', timeStyle: 'short' }) : null;
        $('[data-up-title]', el).textContent = r.running === 'install' ? Akari.t('Updates werden installiert …') : r.running === 'check' ? Akari.t('Suche nach Updates …')
          : n ? Akari.t(n === 1 ? '1 Update' : '{n} Updates').replace('{n}', n) : Akari.t('Alles aktuell');
        const failed = r.last && !r.last.ok && !r.running;
        $('[data-up-state]', el).textContent = failed ? Akari.t(r.last.job === 'install' ? 'Das Installieren ist fehlgeschlagen. Das Protokoll steht unten.' : 'Die Suche ist fehlgeschlagen. Das Protokoll steht unten.')
          : r.running ? Akari.t('apt arbeitet. Du kannst das Fenster schließen, es läuft weiter.')
          : when ? `${Akari.t('Zuletzt gesucht')}: ${when}` : Akari.t('Noch nicht gesucht.');
        $('[data-up-admin]', el).hidden = !r.admin;
        $$('[data-up-job]', el).forEach(b => { b.disabled = !!r.running; });
        $('[data-up-job="install"]', el).hidden = !n;
        const list = $('[data-up-list]', el);
        list.hidden = !n || !!r.running;
        list.innerHTML = r.packages.slice(0, 200).map(p => `<div class="up__pkg"><b>${esc(p.name)}</b><small>${esc(p.from)} → ${esc(p.to)}</small></div>`).join('');
        const log = $('[data-up-log]', el);
        log.hidden = !(r.running || failed) || !r.log.length;
        log.textContent = r.log.join('\n');
        if (r.running && el.isConnected && !$('.page[data-page="updates"]', el).hidden) upTimer = setTimeout(loadUpdates, 2000);
        if (!r.running && wasRunning === 'auto') loadAuto();       // unattended-upgrades was just installed
        wasRunning = r.running;
      };
      el.addEventListener('click', async e => {
        const b = e.target.closest('[data-up-job]'); if (!b) return;
        if (b.dataset.upJob === 'install') {
          const ok = await Akari.ask({ title: 'Updates installieren?', text: 'apt bringt alle Pakete auf den neuen Stand. Wird Akari selbst aktualisiert, startet es neu, und du meldest dich danach wieder an.', ok: 'Installieren' });
          if (!ok) return;
        }
        try { await Akari.api('/api/host/updates', { method: 'POST', json: { job: b.dataset.upJob } }); } catch {}
        loadUpdates();
      });

      /* automatic updates (unattended-upgrades, host.py): on or off, for accounts that manage */
      const loadAuto = async () => {
        let r; try { r = await Akari.api('/api/host/autoupdates', { quiet: true }); } catch { return; }
        const box = $('[data-auto]', el);
        box.checked = r.on;
        box.disabled = !r.admin || !r.installed;
        $('[data-auto-install]', el).hidden = !(r.admin && !r.installed);
        $('[data-auto-switch]', el).hidden = r.admin && !r.installed;
        $('[data-auto-state]', el).textContent = Akari.t(!r.installed
          ? 'Dafür fehlt unattended-upgrades. Einrichten installiert es aus Debian.'
          : r.on ? 'Jeden Tag: Sicherheitsupdates, Debians Updates und Akari selbst. Wann neu gestartet wird, entscheidest du.'
          : 'Aus: Updates kommen nur, wenn du oben auf Suchen und Installieren gehst.');
      };
      el.addEventListener('change', async e => {
        if (!e.target.matches('[data-auto]')) return;
        try { await Akari.api('/api/host/autoupdates', { method: 'PUT', json: { on: e.target.checked } }); } catch {}
        loadAuto();
      });
      el.addEventListener('click', async e => {
        if (!e.target.closest('[data-auto-install]')) return;
        try { await Akari.api('/api/host/updates', { method: 'POST', json: { job: 'auto' } }); } catch {}
        loadUpdates();
      });

      /* the keyboard of the machine (host.py: localectl) */
      const loadKeyboard = async () => {
        let r; try { r = await Akari.api('/api/host/keyboard', { quiet: true }); } catch { return; }
        const sel = $('[data-kb]', el);
        sel.innerHTML = r.layouts.map(l => `<option value="${esc(l.id)}"${l.id === r.layout ? ' selected' : ''}>${esc(Akari.t(l.name))}</option>`).join('')
          + (r.layout && !r.layouts.some(l => l.id === r.layout) ? `<option value="${esc(r.layout)}" selected>${esc(r.layout)}</option>` : '');
        sel.disabled = !r.admin;
        $('[data-kb-state]', el).textContent = Akari.t(r.admin ? 'Gilt sofort an der Konsole, wenn dort niemand angemeldet ist, sonst ab der nächsten Anmeldung.' : 'Ändern dürfen Konten, die verwalten.');
      };
      el.addEventListener('change', async e => {
        if (!e.target.matches('[data-kb]')) return;
        try { await Akari.api('/api/host/keyboard', { method: 'PUT', json: { layout: e.target.value } }); } catch {}
        loadKeyboard();
      });

      /* the machine: name, processor, disks, power */
      const loadHost = async () => {
        let h; try { h = await Akari.api('/api/host', { quiet: true }); } catch { return; }
        $('[data-host="name"]', el).textContent = h.hostname;
        $('[data-host="cpu"]', el).textContent = `${h.cpu.model} · ${h.cpu.cores} ${Akari.t(h.cpu.cores === 1 ? 'Kern' : 'Kerne')} · ${h.cpu.arch}`;
        $('[data-host="virt"]', el).textContent = h.virt ? `${Akari.t('Virtuelle Maschine')} (${h.virt})` : Akari.t('Eigener Rechner');
        $$('[data-host-admin]', el).forEach(x => { x.hidden = !h.admin; });
        $('[data-host-disks]', el).innerHTML = h.disks.map(d => `
          <div class="opt opt--stack"><span class="opt__txt"><b>${esc(d.mount)}</b><small>${esc(d.device)} · ${esc(d.fs)} · ${esc(Akari.fmtBytes(d.free))} ${esc(Akari.t('frei von'))} ${esc(Akari.fmtBytes(d.total))}</small></span>
            <div class="f-meter disk__meter"><b style="--v:${Math.max(1, Math.round(d.used / d.total * 100))}%"></b></div></div>`).join('');
      };
      el.addEventListener('click', async e => {
        if (e.target.closest('[data-host-rename]')) {
          const name = await Akari.ask({ title: 'Gerätename', text: 'So heißt der Rechner im Netz und im Terminal. Kleinbuchstaben, Ziffern und -.', label: 'Name', value: $('[data-host="name"]', el).textContent, ok: 'Ändern' });
          if (!name) return;
          try { await Akari.api('/api/host/hostname', { method: 'PUT', json: { hostname: name } }); Akari.notify(Akari.t('Der Gerätename ist geändert. Neue Terminals zeigen ihn.')); } catch {}
          return loadHost();
        }
        const p = e.target.closest('[data-power]'); if (!p) return;
        const off = p.dataset.power === 'poweroff';
        const ok = await Akari.ask(off
          ? { title: 'Ausschalten?', text: 'Alle Sitzungen aller Konten enden, nicht Gesichertes geht verloren. Wieder an geht es nur am Gerät.', ok: 'Ausschalten', danger: true }
          : { title: 'Neu starten?', text: 'Alle Sitzungen aller Konten enden, nicht Gesichertes geht verloren. Danach meldest du dich neu an.', ok: 'Neu starten', danger: true });
        if (!ok) return;
        try { await Akari.api('/api/host/power', { method: 'POST', json: { action: p.dataset.power } }); Akari.notify(Akari.t(off ? 'Akari OS schaltet aus.' : 'Akari OS startet neu.')); } catch {}
      });

      /* network: each port as it is, and how it sets itself up (netcfg.py). A change waits to be
         kept: a banner counts down, and without "Behalten" the machine goes back by itself. */
      let net = null, netEdit = null, netTick = null;
      const BY = { akari: 'von Akari eingerichtet', ifupdown: 'von ifupdown (Installer)', networkd: 'von systemd-networkd', '?': '' };
      const drawPending = () => {
        const box = $('[data-net-pending]', el), p = net?.pending;
        clearInterval(netTick);
        if (!p) { box.innerHTML = ''; return; }
        const until = Date.now() + p.left * 1000;
        const s = p.setting || {}, ip = s.mode === 'static' ? s.address.split('/')[0] : '';
        box.innerHTML = `<div class="grp net__wait"><div class="opt"><span class="opt__txt"><b>${esc(Akari.t('Neue Einstellung für'))} <span translate="no">${esc(p.port)}</span>: ${esc(Akari.t('behalten?'))}</b>
            <small>${esc(Akari.t('Sonst geht es von selbst zurück in'))} <b data-net-left>${p.left}</b> s.${ip && ip !== location.hostname ? ` ${esc(Akari.t('Antwortet diese Seite nicht mehr, dann unter der neuen Adresse öffnen und dort behalten:'))} <a href="https://${esc(ip)}/" target="_blank" translate="no">https://${esc(ip)}/</a>` : ''}</small></span>
            <span class="net__acts"><button class="f-btn f-btn--sm" data-net-revert>${esc(Akari.t('Zurück'))}</button><button class="f-btn f-btn--sm f-btn--primary" data-net-keep>${esc(Akari.t('Behalten'))}</button></span></div></div>`;
        netTick = setInterval(() => {
          const left = Math.max(0, Math.round((until - Date.now()) / 1000)), n = $('[data-net-left]', el);
          if (n) n.textContent = left;
          if (!left) { clearInterval(netTick); setTimeout(loadNet, 3000); }
        }, 1000);
      };
      const drawForm = () => {
        const box = $('[data-net-form]', el);
        if (!netEdit) { box.innerHTML = ''; return; }
        const port = net.ports.find(x => x.name === netEdit.port) || {}, s = netEdit;
        box.innerHTML = `<span class="f-label grp__label">${esc(Akari.t('Einrichten'))}: <span translate="no">${esc(s.port)}</span></span>
          <div class="grp grp--form">
            <div class="f-seg" role="radiogroup">${[['dhcp', 'Automatisch (DHCP)'], ['static', 'Feste Adresse']].map(([v, l]) =>
              `<input type="radio" name="net-mode" id="net-${v}" value="${v}" ${s.mode === v ? 'checked' : ''}><label for="net-${v}">${esc(Akari.t(l))}</label>`).join('')}<span class="f-seg__thumb"></span></div>
            <label class="f-field" data-net-static ${s.mode === 'dhcp' ? 'hidden' : ''}><span>${esc(Akari.t('Adresse mit Präfix'))}</span><input class="f-input" name="address" value="${esc(s.address || port.addresses?.[0] || '')}" placeholder="192.168.1.10/24" translate="no"></label>
            <label class="f-field" data-net-static ${s.mode === 'dhcp' ? 'hidden' : ''}><span>${esc(Akari.t('Router (Gateway)'))}</span><input class="f-input" name="gateway" value="${esc(s.gateway || net.gateway || '')}" placeholder="192.168.1.1" translate="no"></label>
            <label class="f-field"><span>DNS</span><input class="f-input" name="dns" value="${esc((s.dns || []).join(', '))}" placeholder="${esc(Akari.t('leer: vom Router'))}" translate="no">
              <small>${esc(Akari.t('Mehrere mit Komma, zum Beispiel 1.1.1.1, 9.9.9.9.'))}</small></label>
            <div class="sh__foot"><button class="f-btn" data-net-cancel>${esc(Akari.t('Abbrechen'))}</button><button class="f-btn f-btn--primary" data-net-apply>${esc(Akari.t('Übernehmen'))}</button></div>
          </div>`;
        Facet.layout?.();
      };
      const loadNet = async () => {
        let n; try { n = await Akari.api('/api/host/network', { quiet: true }); } catch { return; }
        net = n;
        const up = n.interfaces.some(i => i.up && i.addresses.length);
        $('[data-net-url]', el).textContent = n.url || Akari.t('Keine Adresse');
        const b = $('[data-net-badge]', el); b.className = `f-badge ${up ? 'f-badge--ok' : ''}`; b.textContent = Akari.t(up ? 'verbunden' : 'getrennt');
        $('[data-net-gw]', el).textContent = n.gateway || Akari.t('Keiner');
        $('[data-net-dns]', el).textContent = n.dns.join(', ') || Akari.t('Keiner');
        $('[data-net-ifs]', el).innerHTML = (n.ports || []).map(i => `
          <div class="opt"><span class="opt__txt"><b translate="no">${esc(i.name)}</b><small>${esc(i.addresses.join(' · ') || Akari.t('Keine Adresse'))}${i.mac ? ` · ${esc(i.mac)}` : ''}${BY[i.by] ? ` · ${esc(Akari.t(BY[i.by]))}` : ''}</small></span>
            <span class="net__acts"><span class="f-badge ${i.up ? 'f-badge--ok' : ''}">${esc(Akari.t(i.setting ? (i.setting.mode === 'dhcp' ? 'DHCP' : 'fest') : i.dhcp ? 'DHCP' : i.up ? 'an' : 'aus'))}</span>
            ${n.admin ? `<button class="f-btn f-btn--sm" data-net-edit="${esc(i.name)}" ${n.pending ? 'disabled' : ''}>${esc(Akari.t('Einrichten'))}</button>` : ''}</span></div>`).join('')
          || `<div class="opt"><span class="opt__txt"><small>${esc(Akari.t('Keine Anschlüsse'))}</small></span></div>`;
        drawPending();
        drawForm();
      };
      el.addEventListener('change', e => {
        if (e.target.name !== 'net-mode' || !netEdit) return;
        netEdit.mode = e.target.value;
        el.querySelectorAll('[data-net-static]').forEach(f => { f.hidden = netEdit.mode === 'dhcp'; });
      });
      el.addEventListener('click', async e => {
        const b = e.target.closest('[data-net-edit], [data-net-cancel], [data-net-apply], [data-net-keep], [data-net-revert]'); if (!b) return;
        if (b.dataset.netEdit) {
          const port = net.ports.find(x => x.name === b.dataset.netEdit);
          netEdit = { port: port.name, ...(port.setting || { mode: port.dhcp ? 'dhcp' : 'static', address: port.addresses[0] || '', gateway: net.gateway || '', dns: [] }) };
          return drawForm();
        }
        if ('netCancel' in b.dataset) { netEdit = null; return drawForm(); }
        if ('netKeep' in b.dataset || 'netRevert' in b.dataset) {
          b.disabled = true;
          try { await Akari.api(`/api/host/network/${'netKeep' in b.dataset ? 'keep' : 'revert'}`, { method: 'POST' }); } catch {}
          return setTimeout(loadNet, 'netRevert' in b.dataset ? 2500 : 300);
        }
        if ('netApply' in b.dataset) {
          const f = $('[data-net-form]', el), v = n => $(`[name="${n}"]`, f)?.value.trim() || '';
          const body = { mode: netEdit.mode, address: v('address'), gateway: v('gateway'), dns: v('dns').split(/[\s,]+/).filter(Boolean) };
          b.disabled = true;
          try { await Akari.api(`/api/host/network/${encodeURIComponent(netEdit.port)}`, { method: 'PUT', json: body }); netEdit = null; } catch { b.disabled = false; return; }
          setTimeout(loadNet, 1500);
        }
      });

      /* the plan (plan.py): this machine as one file, and another file made true here */
      let planText = '', planNew = null;
      const planBox = () => $('[data-plan]', el);
      const showPlanText = async () => {
        try { planText = (await Akari.api('/api/plan')).text; } catch { return; }
        planBox().innerHTML = `<pre class="up__log plan__text" translate="no">${esc(planText)}</pre>`;
      };
      const downloadPlan = async () => {
        try { planText = (await Akari.api('/api/plan')).text; } catch { return; }
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([planText], { type: 'application/toml' }));
        a.download = `${Akari.system?.hostname || 'akari'}.toml`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      };
      const MARK = { add: '+', remove: '−', change: '~' };
      const showSteps = steps => {
        const needs = steps.flatMap(s => s.needs).filter(n => n.startsWith('password:')).map(n => n.slice(9));
        planBox().innerHTML = steps.length ? `<span class="f-label grp__label">${esc(Akari.t('Was sich ändern würde'))} · ${steps.length}</span>
          <div class="grp">${steps.map(s => `<div class="opt"><span class="opt__txt"><b><span class="plan__mark plan__mark--${s.kind}">${MARK[s.kind]}</span> ${esc(Akari.t(s.what))}</b>
            ${s.waits ? `<small>${esc(Akari.t('wartet danach darauf, behalten zu werden'))}</small>` : ''}</span></div>`).join('')}</div>
          ${needs.length ? `<div class="grp grp--form">${needs.map(n => `<label class="f-field"><span>${esc(Akari.t('Passwort für das neue Konto'))} <b translate="no">${esc(n)}</b></span><input class="f-input" type="password" data-plan-pw="${esc(n)}" autocomplete="new-password"></label>`).join('')}</div>` : ''}
          <div class="sh__foot"><button class="f-btn" data-plan-cancel>${esc(Akari.t('Abbrechen'))}</button><button class="f-btn f-btn--primary" data-plan-apply>${esc(Akari.t('Anwenden'))}</button></div>`
          : `<div class="grp"><div class="opt"><span class="opt__txt"><b>${esc(Akari.t('Nichts zu tun: der Rechner ist schon so.'))}</b></span></div></div>`;
      };
      const pickPlan = () => {
        const inp = document.createElement('input');
        inp.type = 'file'; inp.accept = '.toml,text/plain';
        inp.onchange = async () => {
          const f = inp.files[0]; if (!f) return;
          planNew = await f.text();
          try { showSteps((await Akari.api('/api/plan/diff', { method: 'POST', json: { text: planNew } })).steps); } catch { planNew = null; }
        };
        inp.click();
      };
      const applyPlan = async b => {
        const passwords = {};
        el.querySelectorAll('[data-plan-pw]').forEach(i => { passwords[i.dataset.planPw] = i.value; });
        b.disabled = true; b.textContent = Akari.t('läuft …');
        let r; try { r = await Akari.api('/api/plan/apply', { method: 'POST', json: { text: planNew, passwords } }); } catch { b.disabled = false; return; }
        planNew = null;
        const waits = Object.entries(r.pending).filter(([, v]) => v).map(([k]) => k);
        planBox().innerHTML = `<div class="grp">${r.done.map(w => `<div class="opt"><span class="opt__txt"><b>✓ ${esc(Akari.t(w))}</b></span></div>`).join('')}
          ${r.failed.map(f => `<div class="opt"><span class="opt__txt"><b class="is-err">✗ ${esc(Akari.t(f.what))}</b><small>${esc(Akari.t(f.error))}</small></span></div>`).join('')}</div>
          ${waits.length ? `<div class="grp net__wait"><div class="opt"><span class="opt__txt"><b>${esc(Akari.t('Firewall und Netzwerk: behalten?'))}</b><small>${esc(Akari.t('Sonst geht es in 90 Sekunden von selbst zurück.'))}</small></span>
            <span class="net__acts"><button class="f-btn f-btn--sm f-btn--primary" data-plan-keep="${waits.join(',')}">${esc(Akari.t('Behalten'))}</button></span></div></div>` : ''}`;
      };
      el.addEventListener('click', async e => {
        const b = e.target.closest('[data-plan-show], [data-plan-get], [data-plan-put], [data-plan-cancel], [data-plan-apply], [data-plan-keep]'); if (!b) return;
        if ('planShow' in b.dataset) return showPlanText();
        if ('planGet' in b.dataset) return downloadPlan();
        if ('planPut' in b.dataset) return pickPlan();
        if ('planCancel' in b.dataset) { planNew = null; planBox().innerHTML = ''; return; }
        if ('planApply' in b.dataset) return applyPlan(b);
        if (b.dataset.planKeep) {
          for (const w of b.dataset.planKeep.split(',')) await Akari.api(w === 'firewall' ? '/api/firewall/keep' : '/api/host/network/keep', { method: 'POST' }).catch(() => {});
          b.closest('.net__wait').remove();
        }
      });

      /* firewall (firewall.py): what may come in; a change waits to be kept, as the network's does */
      let fw = null, fwTick = null;
      const loadFw = async () => {
        try { fw = await Akari.api('/api/firewall', { quiet: true }); } catch { return; }
        for (const k of ['on', 'ping', 'ssh']) { const i = $(`[data-fw="${k}"]`, el); i.checked = fw[k]; i.disabled = !!fw.pending; }
        $('[data-fw-state]', el).textContent = Akari.t(fw.on ? 'An: nur Offenes kommt herein.' : 'Aus: alles darf herein, wie Debian es ausliefert.');
        const from = f => ({ any: Akari.t('überall'), lan: Akari.t('nur lokales Netz') }[f] || f);
        $('[data-fw-open]', el).innerHTML = fw.open.map(r => `
          <div class="opt"><span class="opt__txt"><b translate="no">${esc(r.port)}</b><small>${esc(Akari.t(r.comment || ''))} · ${esc(from(r.from))}</small></span>
            ${r.role ? `<span class="f-badge">${esc(Akari.t(r.role === 'ssh' ? 'SSH' : 'Rolle'))}</span>` : `<button class="f-btn f-btn--sm f-btn--ghost" data-fw-drop="${esc(r.port)}" ${fw.pending ? 'disabled' : ''}>${esc(Akari.t('Schließen'))}</button>`}</div>`).join('')
          || `<div class="opt"><span class="opt__txt"><small>${esc(Akari.t('Nichts offen.'))}</small></span></div>`;
        $('[data-fw-docker]', el).hidden = !(fw.on && fw.docker);
        // the ports containers publish (firewall.py's forward chain): each from everywhere, the LAN, the reverse proxy, or closed
        const cfrom = f => ({ any: Akari.t('überall'), lan: Akari.t('nur lokales Netz'), proxy: Akari.t('nur Reverse Proxy'), closed: Akari.t('gesperrt') }[f] || f);
        const cd = $('[data-fw-cdefault]', el); cd.value = fw.containers.default; cd.disabled = !!fw.pending;
        const opts = cur => ['lan', 'proxy', 'closed', 'any'].map(v => `<option value="${v}" ${v === cur ? 'selected' : ''}>${esc(cfrom(v))}</option>`).join('')
          + (['lan', 'proxy', 'closed', 'any'].includes(cur) ? '' : `<option value="${esc(cur)}" selected>${esc(cur)}</option>`);
        $('[data-fw-cports]', el).innerHTML = fw.container_ports.map(p => `
          <div class="opt"><span class="opt__txt"><b translate="no">${esc(p.port)}</b><small translate="no">${esc(p.container)}${p.stack ? ` · ${esc(p.stack)}` : ''}${p.own ? '' : ` · ${esc(Akari.t('wie neue'))}`}</small></span>
            <select class="f-input f-select fw__from" data-fw-cport="${esc(p.port)}" ${fw.pending ? 'disabled' : ''}>
              <option value="" ${p.own ? '' : 'selected'}>${esc(Akari.t('wie neue'))}</option>${opts(p.own ? p.from : '')}</select></div>`).join('')
          || `<div class="opt"><span class="opt__txt"><small>${esc(Akari.t('Kein Container veröffentlicht einen Port nach außen.'))}</small></span></div>`;
        if (fw.containers.default === 'proxy' || fw.container_ports.some(p => p.from === 'proxy')) {
          if (!fw.proxies.length) $('[data-fw-cports]', el).insertAdjacentHTML('beforeend', `<div class="opt"><span class="opt__txt"><small class="f-status--err">${esc(Akari.t('Kein Reverse Proxy eingetragen (Docker → Adressen): „nur Reverse Proxy“ sperrt damit alles.'))}</small></span></div>`);
        }
        const box = $('[data-fw-pending]', el), p = fw.pending;
        clearInterval(fwTick);
        if (!p) { box.innerHTML = ''; return; }
        const until = Date.now() + p.left * 1000;
        box.innerHTML = `<div class="grp net__wait"><div class="opt"><span class="opt__txt"><b>${esc(Akari.t('Neue Firewall-Regeln: behalten?'))}</b>
            <small>${esc(Akari.t('Sonst geht es von selbst zurück in'))} <b data-fw-left>${p.left}</b> s.</small></span>
            <span class="net__acts"><button class="f-btn f-btn--sm" data-fw-decide="revert">${esc(Akari.t('Zurück'))}</button><button class="f-btn f-btn--sm f-btn--primary" data-fw-decide="keep">${esc(Akari.t('Behalten'))}</button></span></div></div>`;
        fwTick = setInterval(() => {
          const left = Math.max(0, Math.round((until - Date.now()) / 1000)), n = $('[data-fw-left]', el);
          if (n) n.textContent = left;
          if (!left) { clearInterval(fwTick); setTimeout(loadFw, 3000); }
        }, 1000);
      };
      const fwChange = async body => {
        try { await Akari.api('/api/firewall', { method: 'PUT', json: body }); } catch {}
        loadFw();
      };
      el.addEventListener('change', e => {
        if (fw && e.target.matches('[data-fw-cdefault], [data-fw-cport]')) {
          const c = { default: fw.containers.default, ports: { ...fw.containers.ports } };
          if (e.target.matches('[data-fw-cdefault]')) c.default = e.target.value;
          else if (e.target.value) c.ports[e.target.dataset.fwCport] = e.target.value;
          else delete c.ports[e.target.dataset.fwCport];
          return fwChange({ containers: c });
        }
        const k = e.target.dataset.fw; if (!k || !fw) return;
        fwChange({ [k]: e.target.checked });
      });
      el.addEventListener('click', async e => {
        const b = e.target.closest('[data-fw-add], [data-fw-drop], [data-fw-decide]'); if (!b || !fw) return;
        const own = fw.rules;
        if ('fwAdd' in b.dataset) {
          const port = $('[data-fw-port]', el).value.trim(); if (!port) return;
          await fwChange({ rules: [...own, { port, from: $('[data-fw-from]', el).value, comment: $('[data-fw-note]', el).value.trim() }] });
          $('[data-fw-port]', el).value = ''; $('[data-fw-note]', el).value = '';
        } else if (b.dataset.fwDrop) {
          await fwChange({ rules: own.filter(r => r.port !== b.dataset.fwDrop) });
        } else {
          b.disabled = true;
          try { await Akari.api(`/api/firewall/${b.dataset.fwDecide}`, { method: 'POST' }); } catch {}
          loadFw();
        }
      });

      /* date and time: the system's clock, its zone, network time */
      let zones = null, tzTick = null, tz = null;
      const showClock = () => {
        if (!tz) return;
        const now = new Date(), o = { timeZone: tz.timezone };
        $('[data-tz-now]', el).textContent = now.toLocaleTimeString(Akari.locale(), o);
        $('[data-tz-date]', el).textContent = now.toLocaleDateString(Akari.locale(), { ...o, weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
      };
      const loadTime = async () => {
        let t; try { t = await Akari.api('/api/host/time', { quiet: true }); } catch { return; }
        tz = t;
        $('[data-tz-name]', el).textContent = t.timezone;
        const ntp = $('[data-ntp]', el); ntp.checked = t.ntp; ntp.disabled = !t.admin || !t.can_ntp;
        $('[data-ntp-state]', el).textContent = Akari.t(!t.can_ntp ? 'Auf diesem System nicht verfügbar.' : !t.ntp ? 'Aus: die Uhr läuft für sich.' : t.synced ? 'An und abgeglichen.' : 'An, gleicht gerade ab.');
        $('[data-ntp-admin]', el).hidden = !t.can_ntp;
        $('[data-tz-nonadmin]', el).hidden = t.admin;
        const pick = $('[data-tz-pick]', el);
        pick.hidden = !t.admin;
        if (t.admin && !zones) {
          try { zones = (await Akari.api('/api/host/timezones', { quiet: true })).zones; } catch { zones = []; }
          pick.innerHTML = zones.map(z => `<option>${esc(z)}</option>`).join('');
        }
        pick.value = t.timezone;
        showClock();
        clearInterval(tzTick);
        tzTick = setInterval(() => { if (!el.isConnected) return clearInterval(tzTick); showClock(); }, 1000);
      };
      el.addEventListener('change', async e => {
        if (e.target.matches('[data-tz-pick]')) {
          try { await Akari.api('/api/host/time', { method: 'PUT', json: { timezone: e.target.value } }); } catch {}
          loadTime();
        }
        if (e.target.matches('[data-ntp]')) {
          try { await Akari.api('/api/host/time', { method: 'PUT', json: { ntp: e.target.checked } }); } catch {}
          loadTime();
        }
      });

      /* lucent: pairing (admins) and linking the own account */
      const luForm = $('[data-form="lucent"]', el);
      let lu = null;
      const loadLucent = async () => {
        try { lu = await Akari.api('/api/lucent'); } catch { return; }
        const p = lu.paired;
        $('[data-lu-paired]', el).hidden = !p;
        $('[data-lu-admin]', el).hidden = !lu.admin;
        luForm.hidden = !!p || !lu.admin;
        $('[data-lu-nonadmin]', el).hidden = !!p || lu.admin;
        $('[data-lu-me]', el).hidden = $('[data-lu-me-label]', el).hidden = !p;
        if (p) {
          const since = new Date(p.since * 1000).toLocaleDateString(window.AkariI18n?.locale() || 'de-DE', { day: 'numeric', month: 'long', year: 'numeric' });
          $('[data-lu-state]', el).textContent = `${p.issuer}, seit ${since}. Akari ist dort als ${p.ui_url} eingetragen.`;
          $('[data-lu-me-state]', el).textContent = lu.me.linked
            ? `Verknüpft mit ${lu.me.email || 'deinem Lucent-Konto'}. Am Anmeldebildschirm: „Mit Lucent anmelden“.`
            : 'Einmal verknüpfen, dann meldest du dich mit deinem Lucent-Konto an. Lucent fragt dich dafür nach der Anmeldung.';
          $('[data-lu-link]', el).textContent = Akari.t(lu.me.linked ? 'Lösen' : 'Verknüpfen');
        }
        if (!luForm.elements.ui_url.value) luForm.elements.ui_url.value = location.origin;
        requestAnimationFrame(() => Facet.layout());
      };
      luForm.addEventListener('submit', async e => {
        e.preventDefault();
        const st = $('[data-state]', luForm), f = luForm.elements;
        st.textContent = Akari.t('Kopple …');
        try {
          await Akari.api('/api/lucent/pair', { method: 'POST', json: { lucent_url: f.lucent_url.value, code: f.code.value, ui_url: f.ui_url.value, base_url: f.base_url.value || null } });
          st.textContent = ''; f.code.value = '';
          Akari.notify('Mit Lucent gekoppelt.');
          loadLucent();
        } catch (err) { st.textContent = err.message; }
      });
      $('[data-lu-leave]', el).addEventListener('click', async () => {
        const ok = await Akari.ask({ title: 'Von Lucent entkoppeln?', text: 'Lucent sieht Akari danach nicht mehr, und niemand meldet sich mehr mit Lucent an. Verknüpfte Konten bleiben verknüpft, für ein neues Koppeln.', ok: 'Entkoppeln', danger: true });
        if (!ok) return;
        await Akari.api('/api/lucent', { method: 'DELETE' }).catch(() => {});
        loadLucent();
      });
      $('[data-lu-link]', el).addEventListener('click', async () => {
        if (!lu?.me.linked) { location.href = '/auth/lucent?link=1'; return; }
        await Akari.api('/api/lucent/link', { method: 'DELETE' }).catch(() => {});
        Akari.notify('Von Lucent gelöst.');
        loadLucent();
      });

      /* ssh */
      const sshOn = $('[data-ssh-on]', el), sshPw = $('[data-ssh-pw]', el), keyBox = $('[data-ssh-keys]', el);
      const loadSsh = async () => {
        let r, k;
        try { [r, k] = await Promise.all([Akari.api('/api/ssh'), Akari.api('/api/ssh/keys')]); } catch { return; }
        sshOn.checked = r.enabled;
        $('[data-ssh-admin]', el).hidden = !r.admin;
        $('[data-ssh-state]', el).textContent = r.running ? 'Läuft. Anmelden geht mit Schlüssel' + (r.me.password ? ' oder Passwort.' : '.')
          : r.enabled ? 'Eingeschaltet, startet aber nicht. Mehr mit: journalctl -u ssh'
          : r.admin ? 'Aus. Einschalten gilt für alle Konten.' : 'Aus. Ein Konto, das verwaltet, kann es einschalten.';
        $('[data-ssh-connect]', el).hidden = !r.running;
        const [host, port] = (r.public || `${location.hostname}:${r.port}`).split(':');
        $('[data-ssh-cmd]', el).textContent = port === '22' ? `ssh ${r.me.name}@${host}` : `ssh -p ${port} ${r.me.name}@${host}`;
        $('[data-ssh-fp]', el).textContent = r.fingerprints.length ? `Beim ersten Mal fragt ssh nach dem Fingerabdruck. Er muss so lauten: ${r.fingerprints.join(' · ')}` : '';
        sshPw.checked = r.me.password;
        keyBox.innerHTML = k.keys.length ? k.keys.map(key => `
          <div class="acct-row">
            <span class="f-tile"><svg><use href="#i-term"/></svg></span>
            <span class="opt__txt"><b>${esc(key.comment || key.type)}</b><small class="ssh-fp">${esc(key.type)} · ${esc(key.fingerprint)}</small></span>
            <span class="acct-row__act"><button class="f-btn f-btn--danger f-btn--sm f-btn--icon" data-key="${esc(key.fingerprint)}" aria-label="Schlüssel entfernen"><svg><use href="#i-trash"/></svg></button></span>
          </div>`).join('') : '<div class="opt"><span class="opt__txt"><small>Noch kein Schlüssel. Ohne Schlüssel (und ohne Passwort) kommt niemand per SSH in dieses Konto.</small></span></div>';
      };
      sshOn.addEventListener('change', async () => {
        try { await Akari.api('/api/ssh', { method: 'PUT', json: { enabled: sshOn.checked } }); Akari.notify(sshOn.checked ? 'SSH ist an.' : 'SSH ist aus.'); } catch {}
        loadSsh();
      });
      sshPw.addEventListener('change', async () => {
        let password = null;
        if (sshPw.checked) {
          password = await Akari.ask({ title: 'Passwort über SSH erlauben', text: 'Gib zur Bestätigung dein Passwort ein.', label: 'Passwort', value: '', ok: 'Erlauben', type: 'password' });
          if (!password) { sshPw.checked = false; return; }
        }
        try { await Akari.api('/api/ssh/password', { method: 'POST', json: { allow: sshPw.checked, password } }); } catch {}
        loadSsh();
      });
      keyBox.addEventListener('click', async e => {
        const b = e.target.closest('[data-key]'); if (!b) return;
        const ok = await Akari.ask({ title: 'Schlüssel entfernen?', text: 'Wer nur diesen Schlüssel hat, kommt danach nicht mehr per SSH herein.', ok: 'Entfernen', danger: true });
        if (!ok) return;
        await Akari.api(`/api/ssh/keys/${encodeURIComponent(b.dataset.key)}`, { method: 'DELETE' }).catch(() => {});
        loadSsh();
      });
      const formKey = $('[data-form="sshkey"]', el);
      formKey.addEventListener('submit', async e => {
        e.preventDefault();
        const state = $('[data-state]', formKey);
        try {
          await Akari.api('/api/ssh/keys', { method: 'POST', json: { key: formKey.elements.key.value } });
          formKey.reset(); state.textContent = ''; Akari.notify('Schlüssel hinzugefügt.');
          loadSsh();
        } catch (err) { state.textContent = err.message; }
      });

      /* what the workspace says */
      const show = s => {
        if (!s) return;
        const set = (k, v) => { const n = $(`[data-sys="${k}"]`, el); if (n) n.textContent = v; };
        set('about-line', `Version ${s.version} · Rechner ${s.hostname}`);
        set('osname', s.os_name || s.os);
        set('version', s.version);
        // each package has its own version: only what changed goes up in a release
        set('packages', Object.entries(s.packages || {}).map(([n, v]) => `${n} ${v}`).join(' · '));
        set('os', s.base ? `${s.os} · ${s.base}` : s.os);
        set('kernel', `Kernel ${s.kernel}, vom Rechner darunter`);
        set('home', `${Akari.fmtBytes(s.home_bytes)} in ${s.home}`);
        set('disk', `${Akari.fmtBytes(s.disk.used)} von ${Akari.fmtBytes(s.disk.total)} belegt`);
        if (s.memory?.total) set('memory', `${Akari.fmtBytes(s.memory.total - s.memory.available)} von ${Akari.fmtBytes(s.memory.total)} belegt`);
        set('uptime', duration(s.uptime));
        set('processes', s.processes.toLocaleString(window.AkariI18n?.locale() || 'de-DE'));
        set('apps', s.apps.map(a => a.title).join(', ') || 'keine');
        set('managed', s.managed_by || 'Noch nicht mit Lucent gekoppelt');
        Akari.api('/api/lucent', { quiet: true }).then(r => { if (r.paired) set('managed', `Lucent, ${r.paired.issuer}`); }).catch(() => {});
        const meter = (k, v) => { const m = $(`[data-sys-meter="${k}"]`, el); if (m) m.style.setProperty('--v', `${Math.max(1, Math.round(v * 100))}%`); };
        meter('disk', s.disk.used / s.disk.total);
        if (s.memory?.total) meter('memory', 1 - s.memory.available / s.memory.total);
      };
      Akari.on('system', show);
      Akari.on('session', showMe);
      showMe(Akari.me);
      Akari.on('prefs', sync);
      show(Akari.system);
      sync();
      if (!narrow.matches || args.page) go(args.page || 'darstellung');

      // from Docker → Lucent: Lucent runs on this machine, the addresses are known
      const prefillLucent = v => {
        if (!v) return;
        const f = luForm.elements;
        if (v.lucent_url) f.lucent_url.value = v.lucent_url;
        if (v.base_url) f.base_url.value = v.base_url;
        if (!f.ui_url.value) f.ui_url.value = location.origin;
        requestAnimationFrame(() => f.code.focus());
      };
      prefillLucent(args.lucent);
      return { args(a) { if (a?.page) go(a.page); prefillLucent(a?.lucent); } };
    },
  });
})();
