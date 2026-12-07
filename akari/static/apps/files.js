/* Dateien: the home folder, the network drives and the shares.

   Places on the left (favourites, drives and shares, the trash), the folder in
   the middle as a list or as a grid with pictures, a preview on the right.
   Selection as in any file manager: click, Ctrl/⌘-click, Shift-click, Ctrl+A.
   Drag entries onto a folder, a place or a crumb to move them (Ctrl/Alt
   copies; onto another drive always copies); drop files or whole folders from
   the computer to upload them. Space shows a large preview (Quick Look).

   Paths are what /api/fs calls them: relative in the home ("Dokumente/a.txt"),
   absolute on a drive or share ("/mnt/NAS/a.txt"). */
(() => {
  const t = s => Akari.t(s);
  const ICON = { dir: 'i-folder', image: 'i-image', text: 'i-file', archive: 'i-archive', audio: 'i-music', video: 'i-media', pdf: 'i-file', file: 'i-file' };
  const KIND = { dir: 'Ordner', image: 'Bild', text: 'Text', archive: 'Archiv', audio: 'Audio', video: 'Video', pdf: 'PDF', file: 'Datei' };
  const HOMEDIRS = { Schreibtisch: 'i-window', Dokumente: 'i-file', Downloads: 'i-down', Bilder: 'i-image', Musik: 'i-music', Videos: 'i-media' };
  const TRASH = '.local/share/Trash/files';
  const VIEWABLE = /\.(png|jpe?g|gif|webp|avif|bmp|ico|svg|mp4|m4v|webm|ogv|mov|mp3|m4a|aac|ogg|oga|opus|flac|wav|pdf)$/i;
  const ARCHIVE = /\.(zip|tar|tar\.gz|tgz|tar\.xz|txz|tar\.bz2|tbz2)$/i;
  const MAC = /Mac/.test(navigator.platform);
  const MOD = MAC ? '⌘' : '⌃';
  const DRAG = 'application/x-akari-files';
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const join = (dir, name) => dir ? (dir.endsWith('/') ? dir + name : `${dir}/${name}`) : name;
  const parent = p => p.includes('/') ? p.slice(0, p.lastIndexOf('/')) || '/' : '';
  const base = p => p.slice(p.lastIndexOf('/') + 1);
  const url = (what, p, extra = '') => `/api/fs${what ? `/${what}` : ''}?path=${encodeURIComponent(p)}${extra}`;
  const shown = p => p.startsWith('/') ? p : p ? `~/${p}` : '~';      // for the text clipboard and a terminal
  const hm = d => d.toLocaleTimeString(Akari.locale(), { hour: '2-digit', minute: '2-digit' });
  const when = s => {
    const d = new Date(s * 1000), now = new Date(), y = new Date(now);
    y.setDate(now.getDate() - 1);
    if (d.toDateString() === now.toDateString()) return `${t('Heute')}, ${hm(d)}`;
    if (d.toDateString() === y.toDateString()) return `${t('Gestern')}, ${hm(d)}`;
    return d.toLocaleDateString(Akari.locale(), { day: '2-digit', month: '2-digit', year: 'numeric' });
  };
  const whenLong = s => new Date(s * 1000).toLocaleString(Akari.locale(), { dateStyle: 'long', timeStyle: 'short' });
  const count = (n, one, many) => `${n} ${t(n === 1 ? one : many)}`;
  const PREFS = 'akari-files';
  const DEF = { view: 'list', sort: 'name', desc: false, hidden: false, preview: true };
  const prefs = () => { try { return { ...DEF, ...JSON.parse(localStorage.getItem(PREFS) || '{}') }; } catch { return { ...DEF }; } };

  // a dropped folder from the computer: every file in it, with its path
  const walkDrop = async items => {
    const out = [];
    const read = entry => new Promise(res => {
      if (entry.isFile) return entry.file(f => { out.push([f, entry.fullPath.replace(/^\//, '')]); res(); }, () => res());
      const r = entry.createReader(), all = [];
      const next = () => r.readEntries(async batch => {
        if (!batch.length) { for (const e of all) await read(e); return res(); }
        all.push(...batch); next();
      }, () => res());
      next();
    });
    for (const e of [...items].map(i => i.webkitGetAsEntry?.()).filter(Boolean)) await read(e);
    return out;
  };

  Akari.register('files', {
    title: 'Dateien', icon: 'i-drive', art: 'files', multi: true, size: [1000, 600], order: 10, desk: true,
    create(win, args) {
      const P = prefs();
      win.body.classList.add('fm');
      const dl = `fm-dirs-${Math.random().toString(36).slice(2, 9)}`;   // each window its own suggestions
      win.body.innerHTML = `
        <aside class="fm__side" data-side>
          <nav class="f-nav" aria-label="Orte">
            <span class="f-nav__group f-label">Favoriten</span>
            <div data-fav></div>
            <a class="f-nav__item" href="#" data-place="${TRASH}" data-drop-target="${TRASH}"><svg><use href="#i-trash"/></svg><span>Papierkorb</span><small class="fm__badge" data-trash-n></small></a>
            <span class="f-nav__group f-label" data-drives-h hidden>Netzlaufwerke</span>
            <div data-drives></div>
            <span class="f-nav__group f-label" data-shares-h hidden>Freigaben</span>
            <div data-shares></div>
          </nav>
          <div class="fm__df" data-df></div>
        </aside>
        <div class="fm__main">
          <div class="fm__bar">
            <button class="f-btn f-btn--ghost f-btn--icon f-btn--sm f-tip" data-tip="Zurück" data-act="back" aria-label="Zurück"><svg><use href="#i-back"/></svg></button>
            <button class="f-btn f-btn--ghost f-btn--icon f-btn--sm f-tip" data-tip="Vor" data-act="forward" aria-label="Vor"><svg class="fm__flip"><use href="#i-back"/></svg></button>
            <button class="f-btn f-btn--ghost f-btn--icon f-btn--sm f-tip" data-tip="Eine Ebene höher" data-act="up" aria-label="Eine Ebene höher"><svg><use href="#i-up"/></svg></button>
            <div class="fm__path" data-path-box>
              <nav class="fm__crumbs" data-crumbs aria-label="Pfad" translate="no"></nav>
              <input class="fm__path-edit" data-path-edit hidden aria-label="Pfad" spellcheck="false" autocomplete="off" list="${dl}" translate="no">
              <datalist id="${dl}" data-path-list></datalist>
            </div>
            <label class="fm__search"><svg><use href="#i-search"/></svg><input type="search" data-search placeholder="Suchen" aria-label="Suchen" spellcheck="false" autocomplete="off"></label>
            <span class="fm__views" role="group" aria-label="Ansicht">
              <button class="f-btn f-btn--ghost f-btn--icon f-btn--sm f-tip" data-tip="Liste" data-view="list" aria-label="Liste"><svg><use href="#i-list"/></svg></button>
              <button class="f-btn f-btn--ghost f-btn--icon f-btn--sm f-tip" data-tip="Symbole" data-view="grid" aria-label="Symbole"><svg><use href="#i-grid"/></svg></button>
            </span>
            <button class="f-btn f-btn--ghost f-btn--icon f-btn--sm f-tip" data-tip="Vorschau" data-act="preview" aria-label="Vorschau"><svg><use href="#i-sidebar"/></svg></button>
            <button class="f-btn f-btn--ghost f-btn--icon f-btn--sm f-tip" data-tip="Mehr" data-act="more" aria-label="Mehr"><svg><use href="#i-dots"/></svg></button>
          </div>
          <div class="fm__body">
            <div class="fm__pane">
              <div class="fm__head" data-head></div>
              <div class="fm__list" data-list role="listbox" aria-multiselectable="true" aria-label="Inhalt" tabindex="0" translate="no"></div>
            </div>
            <aside class="fm__info" data-info aria-label="Vorschau"></aside>
          </div>
          <div class="fm__foot">
            <span class="fm__status" data-status></span>
            <span class="fm__progs" data-progs hidden aria-live="polite"></span>
            <span class="fm__actions">
              <button class="f-btn f-btn--sm" data-act="restore" hidden><svg><use href="#i-restore"/></svg>Wiederherstellen</button>
              <button class="f-btn f-btn--sm f-btn--danger" data-act="empty" hidden><svg><use href="#i-trash"/></svg>Papierkorb leeren</button>
              <button class="f-btn f-btn--sm" data-act="mkdir"><svg><use href="#i-folder-plus"/></svg>Neuer Ordner</button>
              <button class="f-btn f-btn--sm f-btn--primary" data-act="upload"><svg><use href="#i-up-load"/></svg>Hochladen</button>
            </span>
          </div>
          <input type="file" multiple hidden data-picker>
          <input type="file" multiple hidden webkitdirectory data-picker-dir>
          <div class="fm__drop" data-drop hidden><span><svg><use href="#i-up-load"/></svg><b>Zum Hochladen loslassen</b><small data-drop-where translate="no"></small></span></div>
          <div class="fm__look" data-look hidden tabindex="-1" role="dialog" aria-modal="true" aria-label="Vorschau"></div>
          <div class="fm__sheet" data-sheet hidden role="dialog" aria-modal="true"></div>
        </div>`;
      const q = s => win.body.querySelector(s);
      const qa = s => [...win.body.querySelectorAll(s)];
      const list = q('[data-list]'), search = q('[data-search]'), info = q('[data-info]');

      let path = args.path ?? '', dir = null, entries = [], sel = new Set(), anchor = null, focusP = null;
      let found = null;          // search results (recursive, an array with .q and .cut), or null
      let filter = '';           // what the search field filters the folder by, until Enter searches
      let places = null, trashInfo = {};
      const back = [], fwd = [];

      const save = () => { try { localStorage.setItem(PREFS, JSON.stringify(P)); } catch {} };
      const inTrash = () => !!dir?.trash;
      const canWrite = () => !!dir?.writable && !inTrash() && !found;
      const rootPath = () => dir?.root?.path ?? '';

      /* ---------- what is shown ---------- */
      const items = () => {
        let xs = found || entries;
        if (!P.hidden) xs = xs.filter(e => !e.hidden);
        if (filter && !found) { const f = filter.toLowerCase(); xs = xs.filter(e => e.name.toLowerCase().includes(f)); }
        const d = P.desc ? -1 : 1;
        const by = {
          name: (a, b) => a.name.localeCompare(b.name, Akari.locale(), { numeric: true, sensitivity: 'base' }),
          size: (a, b) => (a.size ?? -1) - (b.size ?? -1),
          kind: (a, b) => t(KIND[a.kind]).localeCompare(t(KIND[b.kind])),
          mtime: (a, b) => a.mtime - b.mtime,
        };
        return [...xs].sort((a, b) => (b.dir - a.dir) || (by[P.sort](a, b) * d) || by.name(a, b));
      };
      const byP = p => (found || entries).find(e => e.p === p);
      const selected = () => [...sel].map(byP).filter(Boolean);

      const head = () => {
        const col = (k, label) => `<button data-sort="${k}" class="${P.sort === k ? `is-on${P.desc ? ' is-desc' : ''}` : ''}">${label}<svg><use href="#i-chev-down"/></svg></button>`;
        const third = inTrash() ? '<span>Gelöscht aus</span>' : found ? '<span>Ort</span>' : col('kind', 'Art');
        q('[data-head]').innerHTML = `${col('name', 'Name')}${col('size', 'Größe')}${third}${col('mtime', 'Geändert')}`;
        q('[data-head]').hidden = P.view === 'grid';
      };

      const icon = e => `<svg class="fm__ic fm__ic--${e.kind}"><use href="#${ICON[e.kind] || 'i-file'}"/></svg>`;
      // a picture that fails to load turns into the icon (see the error listener below)
      const thumb = (e, size) => e.thumb
        ? `<img class="fm__thumb" loading="lazy" decoding="async" alt="" draggable="false" data-kind="${e.kind}" src="${url('thumb', e.p, `&size=${size}&v=${e.mtime}`)}">`
        : icon(e);
      list.addEventListener('error', ev => {
        const img = ev.target;
        if (img.tagName === 'IMG' && img.classList.contains('fm__thumb')) img.outerHTML = icon({ kind: img.dataset.kind });
      }, true);
      const third = e => {
        if (inTrash()) { const i = trashInfo[e.name]; return i ? esc(shown(i.from)) : ''; }
        if (found) return esc(shown(e.where || ''));
        return esc(t(KIND[e.kind] || 'Datei'));
      };

      const render = () => {
        head();
        list.classList.toggle('is-grid', P.view === 'grid');
        const xs = items();
        const attrs = e => `class="${P.view === 'grid' ? 'fm__tile' : 'fm__row'}${e.hidden ? ' is-hidden' : ''}" role="option" aria-selected="false" data-p="${esc(e.p)}" draggable="true" ${e.dir ? `data-drop-target="${esc(e.p)}"` : ''}`;
        list.innerHTML = xs.length ? xs.map(e => P.view === 'grid' ? `
          <div ${attrs(e)} title="${esc(e.name)}">
            <span class="fm__art">${thumb(e, 256)}</span>
            <span class="fm__label" data-name>${esc(e.name)}</span>
          </div>` : `
          <div ${attrs(e)}>
            <span class="fm__name">${e.thumb ? `<span class="fm__mini">${thumb(e, 64)}</span>` : icon(e)}<span data-name>${esc(e.name)}</span>${e.link ? '<small>Link</small>' : ''}</span>
            <span class="fm__size">${e.dir ? '—' : Akari.fmtBytes(e.size)}</span>
            <span class="fm__kind">${third(e)}</span>
            <span class="fm__date">${when(e.mtime)}</span>
          </div>`).join('')
          : `<div class="fm__empty"><svg><use href="#${found || filter ? 'i-search' : inTrash() ? 'i-trash' : 'i-folder'}"/></svg><span>${t(found || filter ? 'Nichts gefunden.' : inTrash() ? 'Der Papierkorb ist leer.' : 'Dieser Ordner ist leer.')}</span></div>`;
        mark();
        if (focusP) list.querySelector(`[data-p="${CSS.escape(focusP)}"]`)?.scrollIntoView({ block: 'nearest' });
      };

      // selection changes attributes only, never rebuilds the rows (a rebuild between two clicks eats the double-click)
      const mark = () => {
        const cut = window.AkariFileClip?.op === 'cut' ? new Set(window.AkariFileClip.paths) : null;
        list.querySelectorAll('[data-p]').forEach(r => {
          r.setAttribute('aria-selected', sel.has(r.dataset.p));
          r.classList.toggle('is-cut', !!cut?.has(r.dataset.p));
          r.classList.toggle('is-focus', r.dataset.p === focusP);
        });
        status(); foot(); preview();
      };

      const status = () => {
        const xs = items(), s = selected();
        let txt;
        if (s.length) {
          const bytes = s.reduce((n, e) => n + (e.size || 0), 0);
          txt = `${count(s.length, 'Eintrag', 'Einträge')} ${t('ausgewählt')}${bytes ? ` · ${Akari.fmtBytes(bytes)}` : ''}`;
        } else if (found) txt = `${count(xs.length, 'Treffer', 'Treffer')}${found.cut ? ` · ${t('Suche abgebrochen, zu viele Einträge')}` : ''}`;
        else txt = count(xs.length, 'Eintrag', 'Einträge');
        if (dir?.df && !found) txt += ` · ${Akari.fmtBytes(dir.df.free)} ${t('frei')}`;
        if (dir && !dir.writable && !inTrash()) txt += ` · ${t('nur lesen')}`;
        q('[data-status]').textContent = txt;
      };

      const foot = () => {
        const s = selected();
        q('[data-act="restore"]').hidden = !inTrash() || !s.length;
        q('[data-act="empty"]').hidden = !inTrash() || !entries.length;
        q('[data-act="mkdir"]').hidden = q('[data-act="upload"]').hidden = inTrash() || !!found;
        q('[data-act="mkdir"]').disabled = q('[data-act="upload"]').disabled = !canWrite();
      };

      /* ---------- the preview on the right ---------- */
      let previewFor = null, infoReq = 0;
      const media = (e, big) => {
        const v = url('view', e.p, `&v=${e.mtime}`);
        const ok = VIEWABLE.test(e.name);
        if (e.kind === 'image' && ok) return `<img class="fm__pic" src="${!big && e.thumb ? url('thumb', e.p, `&size=512&v=${e.mtime}`) : v}" alt="" draggable="false">`;
        if (e.kind === 'video' && ok) return `<video class="fm__pic" src="${v}" controls preload="metadata"${big ? ' autoplay' : ''}></video>`;
        if (e.kind === 'audio' && ok) return `<div class="fm__big">${icon(e)}</div><audio src="${v}" controls preload="metadata"${big ? ' autoplay' : ''}></audio>`;
        if (e.kind === 'pdf' && big) return `<iframe class="fm__pdf" src="${v}" title="${esc(e.name)}"></iframe>`;
        if (e.kind === 'text' && e.size <= 256 * 1024) return `<pre class="fm__text" data-text>…</pre>`;
        return `<div class="fm__big">${icon(e)}</div>`;
      };
      const fillText = async (el, e) => {
        const pre = el.querySelector('[data-text]');
        if (!pre) return;
        try {
          const r = await Akari.api(url('text', e.p), { quiet: true });
          pre.textContent = r.text.slice(0, 20000) || t('(leer)');
        } catch { pre.textContent = t('Keine Vorschau.'); }
      };
      const preview = () => {
        win.body.classList.toggle('fm--noinfo', !P.preview);
        q('[data-act="preview"]').classList.toggle('is-on', P.preview);
        if (!P.preview) return;
        const s = selected();
        const key = s.length === 1 ? `${s[0].p}@${s[0].mtime}` : s.length ? `n${[...sel].join('|')}` : `d${path}@${entries.length}`;
        if (key === previewFor) return;
        previewFor = key;
        const n = ++infoReq;
        if (s.length > 1) {
          const bytes = s.reduce((a, e) => a + (e.size || 0), 0), dirs = s.filter(e => e.dir).length;
          info.innerHTML = `<div class="fm__big fm__big--stack"><svg class="fm__ic"><use href="#i-file"/></svg></div>
            <h3>${count(s.length, 'Eintrag', 'Einträge')}</h3>
            <dl>${dirs ? `<dt>${t('Ordner')}</dt><dd>${dirs}</dd>` : ''}<dt>${t('Dateien')}</dt><dd>${s.length - dirs}</dd>${bytes ? `<dt>${t('Größe')}</dt><dd>${Akari.fmtBytes(bytes)}${dirs ? ` + ${t('Ordner')}` : ''}</dd>` : ''}</dl>`;
          return;
        }
        const e = s[0];
        if (!e) {
          const ic = inTrash() ? 'i-trash' : dir?.root?.kind === 'drive' ? 'i-drive' : dir?.root?.kind === 'share' ? 'i-users' : path === '' ? 'i-home' : 'i-folder';
          info.innerHTML = `<div class="fm__big"><svg class="fm__ic fm__ic--dir"><use href="#${ic}"/></svg></div>
            <h3 translate="no">${esc(crumbLabel(path))}</h3>
            <dl><dt>${t('Inhalt')}</dt><dd>${count(entries.filter(x => P.hidden || !x.hidden).length, 'Eintrag', 'Einträge')}</dd>
            ${dir?.df ? `<dt>${t('Frei')}</dt><dd>${Akari.fmtBytes(dir.df.free)} / ${Akari.fmtBytes(dir.df.total)}</dd>` : ''}
            ${dir?.root?.address ? `<dt>${t('Adresse')}</dt><dd translate="no">${esc(dir.root.address)}</dd>` : ''}
            <dt>${t('Ort')}</dt><dd translate="no">${esc(shown(path))}</dd></dl>`;
          return;
        }
        info.innerHTML = `<div class="fm__media">${media(e, false)}</div>
          <h3 translate="no">${esc(e.name)}</h3>
          <dl><dt>${t('Art')}</dt><dd>${t(KIND[e.kind] || 'Datei')}${e.link ? ` · ${t('Link')}` : ''}</dd>
          <dt>${t('Größe')}</dt><dd data-size>${e.dir ? '…' : Akari.fmtBytes(e.size)}</dd>
          <dt>${t('Geändert')}</dt><dd>${whenLong(e.mtime)}</dd>
          ${inTrash() && trashInfo[e.name] ? `<dt>${t('Gelöscht aus')}</dt><dd translate="no">${esc(shown(trashInfo[e.name].from))}</dd>` : ''}
          ${inTrash() ? '' : `<dt>${t('Ort')}</dt><dd translate="no">${esc(shown(parent(e.p)))}</dd>`}</dl>
          <div class="fm__info-acts">
            <button class="f-btn f-btn--sm" data-act="open">${t(e.dir ? 'Öffnen' : e.kind === 'text' ? 'Bearbeiten' : VIEWABLE.test(e.name) ? 'Ansehen' : ARCHIVE.test(e.name) ? 'Entpacken' : 'Laden')}</button>
            <button class="f-btn f-btn--sm f-btn--ghost" data-act="info">${t('Informationen')}</button>
          </div>`;
        fillText(info, e);
        if (e.dir) Akari.api(url('info', e.p), { quiet: true }).then(r => {
          if (n !== infoReq) return;
          const el = info.querySelector('[data-size]');
          if (el) el.textContent = `${Akari.fmtBytes(r.size)}${r.counted ? '' : '+'} · ${count(r.files, 'Datei', 'Dateien')}`;
        }).catch(() => {});
      };

      /* ---------- where we are ---------- */
      const crumbLabel = p => {
        if (p === '') return 'Home';
        if (p === TRASH) return t('Papierkorb');
        if (dir && p === rootPath() && dir.root.kind !== 'home') return dir.root.name;
        return base(p);
      };
      const SEP = '<svg aria-hidden="true"><use href="#i-chev"/></svg>';
      const crumbs = () => {
        let html = '';
        if (found) html = `<button data-go="${esc(path)}">${esc(crumbLabel(path))}</button>${SEP}<span class="fm__crumb-q">${t('Suche')}: „${esc(found.q)}“</span>`;
        else if (path.startsWith(TRASH)) {
          html = `<button data-go="${TRASH}" data-drop-target="${TRASH}">${t('Papierkorb')}</button>`;
          let acc = TRASH;
          path.slice(TRASH.length + 1).split('/').filter(Boolean).forEach(x => { acc = join(acc, x); html += `${SEP}<button data-go="${esc(acc)}">${esc(x)}</button>`; });
        } else {
          const root = rootPath(), home = !dir || dir.root.kind === 'home';
          html = `<button data-go="${esc(root)}" data-drop-target="${esc(root)}">${home ? '<svg><use href="#i-home"/></svg>Home' : esc(dir.root.name)}</button>`;
          let acc = root;
          path.slice(root.length).split('/').filter(Boolean).forEach(x => {
            acc = join(acc, x);
            html += `${SEP}<button data-go="${esc(acc)}" data-drop-target="${esc(acc)}">${esc(x)}</button>`;
          });
        }
        const c = q('[data-crumbs]');
        c.innerHTML = html;
        c.scrollLeft = c.scrollWidth;
        qa('[data-place]').forEach(a => a.classList.toggle('is-on', a.dataset.place === path && !found));
        win.setTitle(`${t('Dateien')} · ${found ? t('Suche') : crumbLabel(path)}`);
        q('[data-act="back"]').disabled = !back.length;
        q('[data-act="forward"]').disabled = !fwd.length;
        q('[data-act="up"]').disabled = !found && (path === rootPath() || path === TRASH);
      };

      const sidebar = () => {
        if (!places) return;
        q('[data-fav]').innerHTML = [['', 'Home', 'i-home'], ...places.home.map(n => [n, n, HOMEDIRS[n] || 'i-folder'])].map(([p, label, ic]) =>
          `<a class="f-nav__item" href="#" data-place="${esc(p)}" data-drop-target="${esc(p)}"><svg><use href="#${ic}"/></svg><span>${esc(t(label))}</span></a>`).join('');
        // network drives (mounted from elsewhere) and shares (folders of this machine others use) apart
        for (const kind of ['drive', 'share']) {
          const rs = places.roots.filter(r => r.kind === kind);
          q(`[data-${kind}s]`).innerHTML = rs.map(r =>
            `<a class="f-nav__item${r.on ? '' : ' is-off'}" href="#" data-place="${esc(r.path)}" ${r.on ? `data-drop-target="${esc(r.path)}"` : ''} title="${esc(r.address || r.path)}"><svg><use href="#${kind === 'drive' ? 'i-drive' : 'i-users'}"/></svg><span translate="no">${esc(r.name)}</span>${r.on ? '' : `<small class="fm__badge">${t('getrennt')}</small>`}</a>`).join('');
          q(`[data-${kind}s-h]`).hidden = !rs.length;
        }
        q('[data-trash-n]').textContent = places.trash || '';
        const df = places.df;
        q('[data-df]').innerHTML = df ? `<span>Home: ${Akari.fmtBytes(df.free)} ${t('frei')}</span><span class="fm__meter"><i style="width:${Math.round(100 - df.free / df.total * 100)}%"></i></span>` : '';
        qa('[data-place]').forEach(a => a.classList.toggle('is-on', a.dataset.place === path && !found));
      };
      const loadPlaces = () => Akari.api('/api/fs/places', { quiet: true }).then(r => { places = r; sidebar(); }).catch(() => {});

      const load = async (to = path, { push = true, keep = false, select } = {}) => {
        try {
          const r = await Akari.api(url('', to));
          if (push && (to !== path || found)) { back.push(path); fwd.length = 0; }
          const same = r.path === path;
          path = r.path; dir = r;
          entries = r.entries.map(e => ({ ...e, p: join(path, e.name) }));
          if ((found && !keep) || !same) { found = null; filter = ''; search.value = ''; }
          sel = keep ? new Set([...sel].filter(p => entries.some(e => e.p === p))) : new Set();
          if (select) { const s = [].concat(select); sel = new Set(s); focusP = anchor = s[0]; }
          else if (!keep) focusP = anchor = null;
          if (r.trash) trashInfo = (await Akari.api('/api/fs/trashinfo', { quiet: true }).catch(() => ({ items: {} }))).items;
          previewFor = null;
          crumbs(); render();
        } catch {}
      };
      const reload = (o = {}) => load(path, { push: false, keep: true, ...o });

      // the other Dateien windows show the change too
      const changed = (...dirs) => { Akari.emit('fs-changed', dirs); loadPlaces(); };
      Akari.on('fs-changed', dirs => { if (win.body.isConnected && dirs.includes(path) && !found) reload(); });

      const runSearch = async () => {
        const s = search.value.trim();
        if (s.length < 2) return;
        try {
          q('[data-status]').textContent = t('Suche …');
          const r = await Akari.api(`/api/fs/search?path=${encodeURIComponent(path)}&q=${encodeURIComponent(s)}&hidden=${P.hidden}`);
          found = Object.assign(r.results.map(e => ({ ...e, p: e.path })), { q: s, cut: r.cut });
          filter = ''; sel = new Set(); focusP = anchor = null; previewFor = null;
          crumbs(); render();
        } catch {}
      };
      const endSearch = () => { if (found) { found = null; crumbs(); } filter = ''; search.value = ''; previewFor = null; render(); };

      /* ---------- the path bar: click beside the crumbs (or ⌘L) and type a path ---------- */
      const pathBox = q('[data-path-box]'), pathEdit = q('[data-path-edit]'), pathList = q('[data-path-list]');
      // what the field says and takes: ~/Dokumente in the home, /mnt/NAS on a drive
      // anything else is relative to the folder shown ("Projekt/src")
      const typedToPath = v => {
        v = v.trim().replace(/\/+$/, '') || '~';
        if (v === '~') return '';
        if (v.startsWith('~/')) return v.slice(2);
        if (v.startsWith('/')) return v;
        return join(path, v);
      };
      const editPath = () => {
        if (found) endSearch();
        pathEdit.value = `${shown(path)}/`;
        pathEdit.hidden = false;
        q('[data-crumbs]').hidden = true;
        pathEdit.focus();
        pathEdit.setSelectionRange(pathEdit.value.length, pathEdit.value.length);   // go on typing from here
        suggest();
      };
      const stopEdit = () => { pathEdit.hidden = true; q('[data-crumbs]').hidden = false; pathList.innerHTML = ''; suggestFor = null; };
      let suggestT, suggestFor = null;
      // the folders in the folder being typed, as suggestions
      const suggest = () => {
        clearTimeout(suggestT);
        suggestT = setTimeout(async () => {
          const v = pathEdit.value, cut = v.lastIndexOf('/');
          const base = cut < 0 ? shown(path) : v.slice(0, cut) || '/';
          if (`${cut < 0}${base}` === suggestFor) return;
          suggestFor = `${cut < 0}${base}`;
          try {
            const r = await Akari.api(url('', typedToPath(base)), { quiet: true });
            const pre = cut < 0 ? '' : base === '/' ? '/' : `${base}/`;
            pathList.innerHTML = r.entries.filter(e => e.dir && (P.hidden || !e.hidden)).slice(0, 200).map(e => `<option value="${esc(pre + e.name)}/">`).join('');
          } catch { pathList.innerHTML = ''; }
        }, 120);
      };
      const goTyped = async () => {
        const to = typedToPath(pathEdit.value);
        stopEdit();
        try {
          const r = await Akari.api(url('info', to), { quiet: true });
          if (r.dir) load(r.path);
          else load(parent(r.path), { select: r.path });     // a file: its folder, with it selected
          list.focus();
        } catch (err) { Facet.toast(`„${pathEdit.value.trim()}“ ${t('gibt es nicht oder liegt außerhalb der Orte von Dateien.')}`, { tone: 'err' }); }
      };
      pathEdit.addEventListener('input', suggest);
      pathEdit.addEventListener('keydown', ev => {
        ev.stopPropagation();
        if (ev.key === 'Enter') { ev.preventDefault(); goTyped(); }
        if (ev.key === 'Escape') { ev.preventDefault(); stopEdit(); list.focus(); }
        // Tab completes to the one folder that fits, or as far as all that fit agree
        if (ev.key === 'Tab' && !ev.shiftKey) {
          ev.preventDefault();
          const v = pathEdit.value, opts = [...pathList.options].map(o => o.value).filter(o => o.toLowerCase().startsWith(v.toLowerCase()));
          if (!opts.length) return;
          let common = opts[0];
          for (const o of opts) while (!o.toLowerCase().startsWith(common.toLowerCase())) common = common.slice(0, -1);
          pathEdit.value = opts.length === 1 ? opts[0] : (common.length > v.length ? common : v);
          suggest();
        }
      });
      pathEdit.addEventListener('blur', () => setTimeout(() => { if (document.activeElement !== pathEdit) stopEdit(); }, 150));
      // a click on the bar beside the crumbs, not on one of them
      pathBox.addEventListener('click', ev => { if (!ev.target.closest('button, input') && !found) editPath(); });

      /* ---------- opening ---------- */
      const fetchUrl = href => { const a = document.createElement('a'); a.href = href; document.body.append(a); a.click(); a.remove(); };
      const download = e => fetchUrl(e.dir ? `/api/fs/zip?p=${encodeURIComponent(e.p)}` : url('download', e.p));
      const downloadMany = es => es.length === 1 ? download(es[0]) : fetchUrl(`/api/fs/zip?${es.map(e => `p=${encodeURIComponent(e.p)}`).join('&')}`);
      const openEntry = e => {
        if (!e) return;
        if (e.dir) return load(e.p);
        if (ARCHIVE.test(e.name) && !inTrash()) return extract(e);
        if (e.kind === 'text' || e.size === 0) return Akari.open('editor', { path: e.p });
        if (e.kind === 'audio') return Akari.open('music', { path: e.p });
        if (VIEWABLE.test(e.name)) return look(e);
        download(e);
      };

      /* ---------- Quick Look ---------- */
      const lookEl = q('[data-look]');
      let looking = null;
      const look = e => {
        if (!e || e.dir) return;
        looking = e;
        lookEl.innerHTML = `<div class="fm__look-bar"><b translate="no">${esc(e.name)}</b><small>${Akari.fmtBytes(e.size)} · ${when(e.mtime)}</small>
            <span class="fm__spacer"></span>
            <button class="f-btn f-btn--sm f-btn--ghost" data-look-act="open">${t(e.kind === 'text' ? 'Bearbeiten' : 'Laden')}</button>
            <button class="f-btn f-btn--ghost f-btn--icon f-btn--sm" data-look-act="close" aria-label="Schließen"><svg><use href="#i-x"/></svg></button></div>
          <div class="fm__look-body">${media(e, true)}</div>`;
        lookEl.hidden = false;
        fillText(lookEl, e);
        lookEl.focus();
      };
      const unlook = () => { lookEl.hidden = true; lookEl.innerHTML = ''; looking = null; list.focus(); };
      lookEl.addEventListener('click', ev => {
        const b = ev.target.closest('[data-look-act]');
        if (ev.target === lookEl || ev.target.classList.contains('fm__look-body') || b?.dataset.lookAct === 'close') return unlook();
        if (b?.dataset.lookAct === 'open') { const e = looking; unlook(); e.kind === 'text' ? Akari.open('editor', { path: e.p }) : download(e); }
      });
      lookEl.addEventListener('keydown', ev => {
        if (ev.target.closest('video, audio') && ev.key === ' ') return;
        if (ev.key === 'Escape' || ev.key === ' ') { ev.preventDefault(); ev.stopPropagation(); return unlook(); }
        if (['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp'].includes(ev.key)) {
          ev.preventDefault();
          const xs = items().filter(x => !x.dir), i = xs.findIndex(x => x.p === looking?.p);
          const n = xs[(i + (ev.key === 'ArrowRight' || ev.key === 'ArrowDown' ? 1 : -1) + xs.length) % xs.length];
          if (n) { sel = new Set([n.p]); focusP = anchor = n.p; mark(); look(n); }
        }
      });

      /* ---------- Informationen ---------- */
      const sheet = q('[data-sheet]');
      const closeSheet = () => { sheet.hidden = true; sheet.innerHTML = ''; list.focus(); };
      sheet.addEventListener('click', ev => { if (ev.target === sheet || ev.target.closest('[data-sheet-close]')) closeSheet(); });
      sheet.addEventListener('keydown', ev => { if (ev.key === 'Escape') { ev.stopPropagation(); closeSheet(); } });
      const showInfo = async e => {
        const p = e ? e.p : path;
        try {
          const r = await Akari.api(url('info', p));
          const where = e ? shown(parent(p)) : shown(parent(p) || '');
          sheet.innerHTML = `<div class="fm__card">
            <header><div class="fm__big">${e?.thumb ? thumb(e, 128) : `<svg class="fm__ic fm__ic--${r.kind}"><use href="#${ICON[r.kind] || 'i-file'}"/></svg>`}</div>
              <div><h3 translate="no">${esc(e ? r.name : crumbLabel(p))}</h3><small>${t(KIND[r.kind] || 'Datei')} · ${Akari.fmtBytes(r.size)}${r.dir && !r.counted ? '+' : ''}</small></div></header>
            <dl>
              <dt>${t('Ort')}</dt><dd translate="no">${esc(where)}</dd>
              ${r.dir ? `<dt>${t('Inhalt')}</dt><dd>${count(r.files, 'Datei', 'Dateien')}, ${count(r.dirs, 'Ordner', 'Ordner')}${r.counted ? '' : ` (${t('nicht alles gezählt')})`}</dd>`
                : `<dt>${t('Größe')}</dt><dd>${Akari.fmtBytes(r.size)} (${r.size.toLocaleString(Akari.locale())} Bytes)</dd>`}
              ${r.link ? `<dt>${t('Link auf')}</dt><dd translate="no">${esc(r.target || '')}</dd>` : ''}
              <dt>${t('Typ')}</dt><dd translate="no">${esc(r.mime)}</dd>
              <dt>${t('Geändert')}</dt><dd>${whenLong(r.mtime)}</dd>
              <dt>${t('Letzter Zugriff')}</dt><dd>${whenLong(r.atime)}</dd>
              <dt>${t('Besitzer')}</dt><dd translate="no">${esc(r.owner)} : ${esc(r.group)}</dd>
              <dt>${t('Rechte')}</dt><dd><code translate="no">${esc(r.mode)}</code> (${esc(r.octal)})${r.writable ? '' : ` · ${t('nur lesen')}`}</dd>
            </dl>
            <footer><button class="f-btn f-btn--sm" data-copy-path>${t('Pfad kopieren')}</button><button class="f-btn f-btn--sm f-btn--primary" data-sheet-close>${t('Fertig')}</button></footer>
          </div>`;
          sheet.querySelector('[data-copy-path]').onclick = () => { Akari.clip.set(shown(p)); Facet.toast(t('Pfad kopiert.')); };
          sheet.hidden = false;
          sheet.querySelector('.f-btn--primary').focus();
        } catch {}
      };

      /* ---------- changing things ---------- */
      const post = (what, json) => Akari.api(`/api/fs/${what}`, { method: 'POST', json });

      // rename in place: the name turns into a field
      const rename = e => {
        e = e || selected()[0];
        if (!e || inTrash() || found || !dir?.writable) return;
        const el = list.querySelector(`[data-p="${CSS.escape(e.p)}"] [data-name]`);
        if (!el) return;
        const input = document.createElement('input');
        input.className = 'fm__edit';
        input.value = e.name;
        input.spellcheck = false;
        input.setAttribute('aria-label', t('Neuer Name'));
        el.replaceWith(input);
        input.focus();
        const dot = e.dir ? -1 : e.name.lastIndexOf('.');
        input.setSelectionRange(0, dot > 0 ? dot : e.name.length);
        let done = false;
        const finish = async ok => {
          if (done) return;
          done = true;
          const name = input.value.trim();
          if (!ok || !name || name === e.name) { input.replaceWith(el); list.focus(); return; }
          try {
            const r = await post('rename', { path: e.p, name });
            await reload({ select: r.path });
            changed(parent(e.p));
          } catch { input.replaceWith(el); }
          list.focus();
        };
        input.addEventListener('keydown', ev => {
          ev.stopPropagation();
          if (ev.key === 'Enter') { ev.preventDefault(); finish(true); }
          if (ev.key === 'Escape') { ev.preventDefault(); finish(false); }
        });
        input.addEventListener('blur', () => finish(true));
        ['click', 'dblclick', 'pointerdown', 'mousedown', 'dragstart'].forEach(k => input.addEventListener(k, ev => ev.stopPropagation()));
      };

      const create = async (what, name) => {
        if (!canWrite()) return;
        try {
          const r = await post(what, { path: join(path, name) });
          await reload({ select: r.path });
          changed(path);
          rename(byP(r.path));
        } catch {}
      };
      const mkdir = () => create('mkdir', t('Neuer Ordner'));
      const touch = () => create('touch', `${t('Neue Textdatei')}.txt`);

      // what to select once the selection is gone: the entry below it, or above
      const nextAfter = gone => {
        const xs = items(), ps = new Set(gone.map(e => e.p));
        const i = xs.findIndex(e => ps.has(e.p));
        return xs.slice(i).find(e => !ps.has(e.p)) || xs.slice(0, i).reverse().find(e => !ps.has(e.p));
      };
      const trash = async (hard = false) => {
        const es = selected();
        if (!es.length) return;
        const forGood = hard || inTrash() || es.some(e => e.p.startsWith('/'));
        if (forGood) {
          const title = es.length === 1 ? `„${es[0].name}“ endgültig löschen?` : `${count(es.length, 'Eintrag', 'Einträge')} ${t('endgültig löschen?')}`;
          const text = hard || inTrash() ? 'Das lässt sich nicht rückgängig machen.' : 'Auf Netzlaufwerken und Freigaben gibt es keinen Papierkorb. Das lässt sich nicht rückgängig machen.';
          if (!await Akari.ask({ title, text: t(text), ok: t('Löschen'), danger: true })) return;
        }
        try {
          await post(forGood ? 'delete' : 'trash', { paths: es.map(e => e.p) });
          if (!forGood) Akari.notify(es.length === 1 ? `„${es[0].name}“ liegt im Papierkorb.` : `${count(es.length, 'Eintrag', 'Einträge')} ${t('im Papierkorb.')}`);
          const next = nextAfter(es);
          await reload({ select: next ? next.p : undefined });
          if (found) { found = Object.assign(found.filter(e => !es.includes(e)), { q: found.q, cut: found.cut }); render(); }
          changed(...new Set(es.map(e => parent(e.p))), TRASH);
        } catch { reload(); }
      };
      const restore = async () => {
        const es = selected();
        if (!es.length) return;
        try {
          const r = await post('restore', { paths: es.map(e => e.p) });
          Akari.notify(es.length === 1 ? `„${es[0].name}“ ${t('ist wiederhergestellt.')}` : `${count(es.length, 'Eintrag', 'Einträge')} ${t('wiederhergestellt.')}`);
          await reload();
          changed(TRASH, ...r.restored.map(parent));
        } catch {}
      };
      const empty = async () => {
        const n = places?.trash ?? entries.length;
        if (!await Akari.ask({ title: t('Papierkorb leeren?'), text: `${n} ${n === 1 ? 'Eintrag wird' : 'Einträge werden'} endgültig gelöscht.`, ok: t('Leeren'), danger: true })) return;
        await post('empty-trash').catch(() => {});
        if (inTrash()) await reload();
        changed(TRASH);
      };
      /* ---------- long work: a job in the agent, a progress line in the foot, cancellable ---------- */
      const progs = q('[data-progs]');
      const progRow = (label, cancel) => {
        const el = document.createElement('span');
        el.className = 'fm__prog';
        el.innerHTML = `<span class="fm__prog-bar is-wait"><i></i></span><span class="fm__prog-txt"></span>
          <button class="f-btn f-btn--ghost f-btn--icon f-btn--sm f-tip" data-tip="${esc(t('Abbrechen'))}" aria-label="${esc(t('Abbrechen'))}"><svg><use href="#i-x"/></svg></button>`;
        const bar = el.querySelector('.fm__prog-bar'), txt = el.querySelector('.fm__prog-txt'), btn = el.querySelector('button');
        btn.onclick = ev => { ev.stopPropagation(); btn.disabled = true; txt.textContent = t('Breche ab …'); cancel(); };
        progs.append(el);
        progs.hidden = false;
        return {
          set(frac, text, more = '') {
            if (btn.disabled) return;
            bar.classList.toggle('is-wait', frac == null);
            bar.firstElementChild.style.width = frac == null ? '' : `${Math.round(Math.min(1, frac) * 100)}%`;
            txt.textContent = text;
            el.title = more ? `${text}\n${more}` : text;
          },
          done() { el.remove(); progs.hidden = !progs.children.length; },
        };
      };
      // how long is left, from the speed so far (once there is something to go by)
      const left = (j, frac) => {
        if (!frac || frac >= 1 || j.seconds < 2) return '';
        const s = Math.round(j.seconds / frac - j.seconds);
        return ` · ${s < 60 ? `${t('noch')} ${Math.max(1, s)} s` : `${t('noch')} ${Math.round(s / 60)} min`}`;
      };
      const pct = f => `${Math.floor(Math.min(1, f) * 100)} %`;
      const jobText = (j, label) => {
        if (j.counting) return `${label} · ${t('zähle …')}`;
        if (j.total) return `${label} · ${pct(j.done / j.total)}${left(j, j.done / j.total)}`;
        return j.items_total > 1 ? `${label} · ${j.items} / ${j.items_total}` : `${label} …`;
      };
      const jobMore = j => [j.total ? `${Akari.fmtBytes(j.done)} / ${Akari.fmtBytes(j.total)}` : '', j.name].filter(Boolean).join(' · ');
      const jobFrac = j => j.counting ? null : j.total ? j.done / j.total : j.items_total > 1 ? j.items / j.items_total : null;
      const sleep = ms => new Promise(r => setTimeout(r, ms));
      // runs one; the line shows only for work that takes longer than a moment
      const job = async (body, label) => {
        const j0 = await post('jobs', body);
        let row = null, misses = 0;
        const t0 = Date.now();
        try {
          for (;;) {
            let j;
            try { j = await Akari.api(`/api/fs/jobs/${j0.id}`, { quiet: true }); misses = 0; }
            catch (err) { if (++misses > 20) { Facet.toast(t('Der Vorgang meldet sich nicht mehr.'), { tone: 'err' }); throw err; } await sleep(500); continue; }
            if (j.state === 'done') return j.result;
            if (j.state === 'cancelled') { Facet.toast(t('Abgebrochen.')); throw new Error('cancelled'); }
            if (j.state === 'error') { Facet.toast(j.error || t('Das hat nicht geklappt.'), { tone: 'err' }); throw new Error(j.error); }
            if (!row && Date.now() - t0 > 400) row = progRow(label, () => post(`jobs/${j0.id}/cancel`).catch(() => {}));
            row?.set(jobFrac(j), jobText(j, label), jobMore(j));
            await sleep(row ? 400 : 100);
          }
        } finally { row?.done(); }
      };

      const compress = async () => {
        const es = selected();
        if (!es.length || !canWrite()) return;
        const where = path;
        try {
          const r = await job({ kind: 'compress', paths: es.map(e => e.p) }, t('Packe'));
          if (where === path) await reload({ select: r.path });
          changed(where);
        } catch { if (where === path) reload(); }
      };
      const extract = async e => {
        e = e || selected()[0];
        if (!e) return;
        try {
          const r = await job({ kind: 'extract', path: e.p }, `${t('Entpacke')} „${e.name}“`);
          if (parent(e.p) === path) await reload({ select: r.path });
          changed(parent(e.p));
        } catch {}
      };
      const duplicate = () => {
        const es = selected();
        if (es.length && canWrite()) move('copy', es.map(e => e.p), path);
      };

      // Akari's file clipboard, shared by every Dateien window; the paths also go
      // to the text clipboard, so they can be pasted into a terminal
      const clip = op => {
        const es = selected();
        if (!es.length || inTrash()) return;
        window.AkariFileClip = { op, paths: es.map(e => e.p), names: es.map(e => e.name) };
        Akari.clip.set(es.map(e => shown(e.p)).join(' '));
        Akari.emit('fileclip');
      };
      const move = async (op, paths, dest) => {
        if (!paths.length) return null;
        const what = paths.length === 1 ? `„${base(paths[0])}“` : count(paths.length, 'Eintrag', 'Einträge');
        try {
          const r = await job({ kind: 'paste', op, paths, dest }, `${t(op === 'copy' ? 'Kopiere' : 'Verschiebe')} ${what}`);
          await (dest === path ? reload({ select: r.done.map(n => join(dest, n)) }) : reload());
          changed(dest, ...(op === 'cut' ? new Set(paths.map(parent)) : []));
          return r;
        } catch { reload(); changed(dest); return null; }
      };
      const paste = async (into = path) => {
        const c = window.AkariFileClip;
        if (!c || inTrash() || (found && into === path)) return;
        const r = await move(c.op, c.paths, into);
        if (r && c.op === 'cut') { window.AkariFileClip = null; Akari.emit('fileclip'); }
      };
      Akari.on('fileclip', () => { if (win.body.isConnected) mark(); });

      /* ---------- upload, with progress ---------- */
      const send = (files, dest = path) => new Promise(res => {
        if (!files.length) return res();
        const fd = new FormData();
        files.forEach(([f, rel]) => { fd.append('files', f, f.name); fd.append('paths', rel || f.name); });
        const xhr = new XMLHttpRequest();
        xhr.open('POST', `/api/fs/upload?path=${encodeURIComponent(dest)}`);
        const label = `${t('Lade hoch')}: ${files.length === 1 ? `„${files[0][0].name}“` : count(files.length, 'Datei', 'Dateien')}`;
        const row = progRow(label, () => xhr.abort());
        row.set(null, `${label} …`);
        const t0 = Date.now();
        xhr.upload.onprogress = ev => {
          if (!ev.lengthComputable) return;
          const f = ev.loaded / ev.total;
          row.set(f >= 1 ? null : f, f >= 1 ? `${label} · ${t('speichere …')}` : `${label} · ${pct(f)}${left({ seconds: (Date.now() - t0) / 1000 }, f)}`,
            `${Akari.fmtBytes(ev.loaded)} / ${Akari.fmtBytes(ev.total)}`);
        };
        let aborted = false;
        xhr.onabort = () => { aborted = true; Facet.toast(t('Hochladen abgebrochen.')); };
        xhr.onloadend = async () => {
          row.done();
          let data = null;
          try { data = JSON.parse(xhr.responseText); } catch {}
          if (xhr.status === 401) location.reload();
          if (xhr.status >= 200 && xhr.status < 300) {
            Akari.notify(`${files.length} ${files.length === 1 ? 'Datei' : 'Dateien'} hochgeladen.`);
            await (dest === path ? reload({ select: (data?.saved || []).map(n => join(dest, n)) }) : reload());
            changed(dest);
          } else if (!aborted) Facet.toast(typeof data?.detail === 'string' ? data.detail : `${t('Hochladen fehlgeschlagen')} (${xhr.status || t('keine Verbindung')})`, { tone: 'err' });
          res();
        };
        xhr.send(fd);
      });
      q('[data-picker]').addEventListener('change', ev => { send([...ev.target.files].map(f => [f, f.name])); ev.target.value = ''; });
      q('[data-picker-dir]').addEventListener('change', ev => { send([...ev.target.files].map(f => [f, f.webkitRelativePath || f.name])); ev.target.value = ''; });

      /* ---------- drag and drop: entries inside Akari, files from the computer ---------- */
      const drop = q('[data-drop]'), main = q('.fm__main');
      let depth = 0, overT = null;
      const internal = ev => !!ev.dataTransfer?.types.includes(DRAG);
      const external = ev => !!ev.dataTransfer?.types.includes('Files') && !internal(ev);
      const rootOf = p => p.startsWith('/') ? (places?.roots.find(r => p === r.path || p.startsWith(`${r.path}/`))?.path || '/') : '~';
      const copies = (ev, from, dest) => ev.ctrlKey || ev.altKey || rootOf(from) !== rootOf(dest);
      list.addEventListener('dragstart', ev => {
        const r = ev.target.closest('[data-p]');
        if (!r) return;
        if (!sel.has(r.dataset.p)) { sel = new Set([r.dataset.p]); focusP = anchor = r.dataset.p; mark(); }
        const ps = [...sel];
        ev.dataTransfer.setData(DRAG, JSON.stringify(ps));
        ev.dataTransfer.setData('text/plain', ps.map(shown).join('\n'));
        ev.dataTransfer.effectAllowed = 'copyMove';
        if (ps.length > 1) {
          const g = document.createElement('div');
          g.className = 'fm__ghost';
          g.textContent = count(ps.length, 'Eintrag', 'Einträge');
          document.body.append(g);
          ev.dataTransfer.setDragImage(g, 12, 12);
          setTimeout(() => g.remove(), 0);
        }
      });
      const clearOver = keep => qa('.is-over').forEach(x => x !== keep && x.classList.remove('is-over'));
      win.body.addEventListener('dragover', ev => {
        const tgt = ev.target.closest('[data-drop-target]');
        if (internal(ev)) {
          const dest = tgt ? tgt.dataset.dropTarget : (ev.target.closest('.fm__list') && canWrite() ? path : null);
          if (dest == null || tgt?.getAttribute('aria-selected') === 'true') return clearOver();
          ev.preventDefault();
          ev.dataTransfer.dropEffect = dest === TRASH ? 'move' : copies(ev, path, dest) ? 'copy' : 'move';
          clearOver(tgt);
          tgt?.classList.add('is-over');
          // a folder held under the pointer for a moment opens (spring-loaded)
          if (tgt?.dataset.p && overT?.p !== tgt.dataset.p) {
            clearTimeout(overT?.id);
            overT = { p: tgt.dataset.p, id: setTimeout(() => { if (tgt.classList.contains('is-over')) load(tgt.dataset.p); }, 1100) };
          }
        } else if (external(ev)) {
          ev.preventDefault();
          ev.dataTransfer.dropEffect = 'copy';
          const into = tgt && tgt.dataset.dropTarget !== TRASH ? tgt : null;
          clearOver(into);
          into?.classList.add('is-over');
          q('[data-drop-where]').textContent = shown(into ? into.dataset.dropTarget : path);
        }
      });
      win.body.addEventListener('dragleave', ev => {
        const tgt = ev.target.closest('[data-drop-target]');
        if (tgt && !tgt.contains(ev.relatedTarget)) { tgt.classList.remove('is-over'); if (overT && overT.p === tgt.dataset.p) { clearTimeout(overT.id); overT = null; } }
      });
      main.addEventListener('dragenter', ev => { if (external(ev)) { depth++; drop.hidden = !canWrite(); } });
      main.addEventListener('dragleave', ev => { if (external(ev) && --depth <= 0) { depth = 0; drop.hidden = true; } });
      win.body.addEventListener('drop', async ev => {
        const tgt = ev.target.closest('[data-drop-target]');
        clearOver();
        clearTimeout(overT?.id);
        overT = null; depth = 0; drop.hidden = true;
        if (internal(ev)) {
          ev.preventDefault();
          const ps = JSON.parse(ev.dataTransfer.getData(DRAG) || '[]');
          const dest = tgt ? tgt.dataset.dropTarget : path;
          if (dest === TRASH) {
            if (ps.every(p => byP(p))) { sel = new Set(ps); return trash(); }
            try { await post('trash', { paths: ps }); changed(...new Set(ps.map(parent)), TRASH); } catch {}
            return;
          }
          if (ps.every(p => parent(p) === dest) || ps.includes(dest)) return;
          move(copies(ev, ps[0], dest) ? 'copy' : 'cut', ps, dest);
        } else if (external(ev)) {
          ev.preventDefault();
          const dest = tgt && tgt.dataset.dropTarget !== TRASH ? tgt.dataset.dropTarget : path;
          if (dest === path && !canWrite()) return;
          const its = ev.dataTransfer.items;
          const plain = [...ev.dataTransfer.files].map(f => [f, f.name]);
          const files = its && [...its].some(i => i.webkitGetAsEntry?.()) ? await walkDrop(its) : [];
          send(files.length ? files : plain, dest);
        }
      });

      /* ---------- menus ---------- */
      // a menu item gives the list its focus back first (else the keys after it go nowhere); rename then takes it
      const menu = (ev, its) => Akari.menu(ev, its.map(i => (i && i !== '-' ? { ...i, act: () => { list.focus({ preventScroll: true }); i.act(); } } : i)));
      const entryMenu = (ev, e) => {
        const es = selected(), one = es.length === 1, anyDir = es.some(x => x.dir);
        if (inTrash()) return menu(ev, [
          { label: 'Wiederherstellen', icon: 'i-restore', act: restore },
          one && { label: 'Informationen', icon: 'i-info', hint: `${MOD}I`, act: () => showInfo(e) },
          '-',
          { label: 'Endgültig löschen', icon: 'i-trash', danger: true, hint: 'Entf', act: () => trash(true) },
        ]);
        const w = !found && dir?.writable;
        menu(ev, [
          one && { label: ARCHIVE.test(e.name) ? 'Entpacken' : 'Öffnen', icon: e.dir ? 'i-folder' : 'i-chev', hint: '↵', act: () => openEntry(e) },
          one && e.dir && { label: 'In neuem Fenster öffnen', icon: 'i-window', act: () => Akari.open('files', { path: e.p }, { fresh: true }) },
          one && e.dir && { label: 'Im Terminal öffnen', icon: 'i-term', act: () => Akari.open('terminal', { cwd: e.p }, { fresh: true }) },
          one && !e.dir && e.kind !== 'text' && { label: 'Mit Editor öffnen', icon: 'i-edit', act: () => Akari.open('editor', { path: e.p }) },
          one && e.kind === 'audio' && { label: 'In Musik abspielen', icon: 'i-music', act: () => Akari.open('music', { path: e.p }) },
          one && !e.dir && VIEWABLE.test(e.name) && { label: 'Vorschau', icon: 'i-eye', hint: 'Leertaste', act: () => look(e) },
          { label: es.length > 1 || anyDir ? 'Als ZIP laden' : 'Laden', icon: 'i-down', act: () => downloadMany(es) },
          '-',
          { label: 'Kopieren', icon: 'i-copy', hint: `${MOD}C`, act: () => clip('copy') },
          w && { label: 'Ausschneiden', icon: 'i-cut', hint: `${MOD}X`, act: () => clip('cut') },
          one && e.dir && window.AkariFileClip && { label: 'Hier hinein einfügen', icon: 'i-paste', act: () => paste(e.p) },
          w && { label: 'Duplizieren', icon: 'i-copy', hint: `${MOD}D`, act: duplicate },
          { label: 'Pfad kopieren', icon: 'i-link', act: () => { Akari.clip.set(es.map(x => shown(x.p)).join('\n')); Facet.toast(t('Pfad kopiert.')); } },
          found && one && { label: 'Im Ordner zeigen', icon: 'i-folder', act: () => load(parent(e.p), { select: e.p }) },
          '-',
          one && w && { label: 'Umbenennen', icon: 'i-rename', hint: 'F2', act: () => rename(e) },
          w && { label: 'Komprimieren (ZIP)', icon: 'i-archive', act: compress },
          one && w && ARCHIVE.test(e.name) && { label: 'Hier entpacken', icon: 'i-archive', act: () => extract(e) },
          one && { label: 'Informationen', icon: 'i-info', hint: `${MOD}I`, act: () => showInfo(e) },
          '-',
          { label: es.some(x => x.p.startsWith('/')) ? 'Endgültig löschen' : 'In den Papierkorb', icon: 'i-trash', danger: true, hint: 'Entf', act: () => trash() },
        ]);
      };
      const folderMenu = ev => {
        if (inTrash()) return menu(ev, [
          { label: 'Papierkorb leeren', icon: 'i-trash', danger: true, disabled: !entries.length, act: empty },
          { label: 'Neu laden', icon: 'i-refresh', act: () => reload() },
        ]);
        menu(ev, [
          { label: 'Einfügen', icon: 'i-paste', hint: `${MOD}V`, disabled: !window.AkariFileClip || !canWrite(), act: () => paste() },
          '-',
          { label: 'Neuer Ordner', icon: 'i-folder-plus', hint: `${MOD}⇧N`, disabled: !canWrite(), act: mkdir },
          { label: 'Neue Textdatei', icon: 'i-edit', disabled: !canWrite(), act: touch },
          { label: 'Dateien hochladen', icon: 'i-up-load', disabled: !canWrite(), act: () => q('[data-picker]').click() },
          { label: 'Ordner hochladen', icon: 'i-folder', disabled: !canWrite(), act: () => q('[data-picker-dir]').click() },
          '-',
          { label: 'Im Terminal öffnen', icon: 'i-term', act: () => Akari.open('terminal', { cwd: path }, { fresh: true }) },
          { label: 'Alles auswählen', icon: 'i-list', hint: `${MOD}A`, act: selectAll },
          { label: P.hidden ? 'Ausgeblendete verbergen' : 'Ausgeblendete zeigen', icon: 'i-eye', hint: `${MOD}⇧.`, act: toggleHidden },
          { label: 'Informationen', icon: 'i-info', act: () => showInfo(null) },
          { label: 'Neu laden', icon: 'i-refresh', act: () => { reload(); loadPlaces(); } },
        ]);
      };
      const moreMenu = ev => menu(ev, [
        ...[['name', 'Name'], ['size', 'Größe'], ['kind', 'Art'], ['mtime', 'Geändert']].map(([k, l]) =>
          ({ label: `${t('Sortieren nach')} ${t(l)}${P.sort === k ? (P.desc ? ' ↓' : ' ↑') : ''}`, icon: 'i-list', act: () => sortBy(k) })),
        '-',
        { label: P.hidden ? 'Ausgeblendete verbergen' : 'Ausgeblendete zeigen', icon: 'i-eye', act: toggleHidden },
        { label: P.preview ? 'Vorschau ausblenden' : 'Vorschau zeigen', icon: 'i-sidebar', act: togglePreview },
        '-',
        { label: 'Neue Textdatei', icon: 'i-edit', disabled: !canWrite(), act: touch },
        { label: 'Ordner hochladen', icon: 'i-folder', disabled: !canWrite(), act: () => q('[data-picker-dir]').click() },
        { label: 'Papierkorb leeren', icon: 'i-trash', danger: true, disabled: !places?.trash, act: empty },
        { label: 'Netzlaufwerke verwalten', icon: 'i-drive', act: () => Akari.open('settings', { page: 'netzlaufwerke' }) },
      ]);
      const sortBy = k => { if (P.sort === k) P.desc = !P.desc; else { P.sort = k; P.desc = k === 'mtime' || k === 'size'; } save(); render(); };
      const toggleHidden = () => { P.hidden = !P.hidden; save(); render(); };
      const togglePreview = () => { P.preview = !P.preview; previewFor = null; save(); preview(); };
      const setView = v => { P.view = v; save(); qa('[data-view]').forEach(b => b.classList.toggle('is-on', b.dataset.view === v)); render(); };
      const selectAll = () => { sel = new Set(items().map(e => e.p)); mark(); };

      /* ---------- mouse ---------- */
      const act = {
        back: () => { if (!back.length) return; fwd.push(path); load(back.pop(), { push: false }); },
        forward: () => { if (!fwd.length) return; back.push(path); load(fwd.pop(), { push: false }); },
        up: () => {
          if (found) return endSearch();
          if (path === rootPath() || path === TRASH) return;
          const was = path, up = parent(path);
          load(up === '/' ? rootPath() : up, { select: was });
        },
        preview: togglePreview,
        more: b => { const r = b.getBoundingClientRect(); moreMenu({ preventDefault() {}, target: b, clientX: r.right - 220, clientY: r.bottom + 4 }); },
        mkdir, upload: () => q('[data-picker]').click(), restore, empty,
        open: () => openEntry(selected()[0]), info: () => showInfo(selected()[0]),
      };
      const clickAt = (ev, p) => {
        const mod = MAC ? ev.metaKey : ev.ctrlKey;
        if (ev.shiftKey && anchor) {
          const xs = items(), a = xs.findIndex(e => e.p === anchor), b = xs.findIndex(e => e.p === p);
          const range = xs.slice(Math.min(a, b), Math.max(a, b) + 1).map(e => e.p);
          sel = mod ? new Set([...sel, ...range]) : new Set(range);
        } else if (mod) {
          if (sel.has(p)) sel.delete(p); else sel.add(p);
          anchor = p;
        } else { sel = new Set([p]); anchor = p; }
        focusP = p;
        mark();
      };
      win.body.addEventListener('click', ev => {
        const b = ev.target.closest('[data-act]');
        if (b && act[b.dataset.act]) return act[b.dataset.act](b);
        const v = ev.target.closest('[data-view]');
        if (v) return setView(v.dataset.view);
        const s = ev.target.closest('[data-sort]');
        if (s) return sortBy(s.dataset.sort);
        const go = ev.target.closest('[data-go]');
        if (go) return load(go.dataset.go);
        const place = ev.target.closest('[data-place]');
        if (place) { ev.preventDefault(); return load(place.dataset.place); }
        const row = ev.target.closest('.fm__list [data-p]');
        if (row) {
          if (ev.target.closest('input')) return;
          clickAt(ev, row.dataset.p);
          list.focus({ preventScroll: true });
          if (ev.detail === 2 && !ev.shiftKey && !(MAC ? ev.metaKey : ev.ctrlKey)) openEntry(byP(row.dataset.p));
        } else if (ev.target.closest('.fm__list')) { sel = new Set(); anchor = focusP = null; mark(); list.focus({ preventScroll: true }); }
      });
      list.addEventListener('contextmenu', ev => {
        const row = ev.target.closest('[data-p]');
        if (row) {
          if (!sel.has(row.dataset.p)) { sel = new Set([row.dataset.p]); anchor = row.dataset.p; }
          focusP = row.dataset.p;
          mark();
          return entryMenu(ev, byP(row.dataset.p));
        }
        sel = new Set();
        mark();
        folderMenu(ev);
      });
      q('[data-side]').addEventListener('contextmenu', ev => {
        const a = ev.target.closest('[data-place]');
        if (!a) return;
        const p = a.dataset.place, root = places?.roots.find(r => r.path === p);
        menu(ev, [
          { label: 'Öffnen', icon: 'i-folder', act: () => load(p) },
          { label: 'In neuem Fenster öffnen', icon: 'i-window', act: () => Akari.open('files', { path: p }, { fresh: true }) },
          p === TRASH && { label: 'Papierkorb leeren', icon: 'i-trash', danger: true, disabled: !places?.trash, act: empty },
          root && { label: root.kind === 'share' ? 'Freigaben verwalten' : 'Netzlaufwerke verwalten', icon: root.kind === 'share' ? 'i-users' : 'i-drive', act: () => Akari.open('settings', { page: root.kind === 'share' ? 'freigaben' : 'netzlaufwerke' }) },
        ]);
      });
      // mouse buttons 4 and 5: back and forward
      win.body.addEventListener('mouseup', ev => { if (ev.button === 3) act.back(); if (ev.button === 4) act.forward(); });

      /* ---------- search field: typing filters this folder, Enter searches everything below ---------- */
      let filterT;
      search.addEventListener('input', () => {
        clearTimeout(filterT);
        filterT = setTimeout(() => {
          if (found && search.value.trim() !== found.q) { found = null; crumbs(); }
          filter = search.value.trim();
          previewFor = null;
          render();
        }, 80);
      });
      search.addEventListener('keydown', ev => {
        if (ev.key === 'Enter') { ev.preventDefault(); runSearch(); }
        if (ev.key === 'Escape') { ev.preventDefault(); endSearch(); list.focus(); }
        if (ev.key === 'ArrowDown') { ev.preventDefault(); list.focus(); if (!sel.size) moveTo(0, false); }
      });

      /* ---------- keyboard ---------- */
      let typed = '', typedT;
      const cols = () => {
        if (P.view !== 'grid') return 1;
        const tiles = list.querySelectorAll('.fm__tile');
        let n = 0;
        for (const x of tiles) { if (x.offsetTop !== tiles[0].offsetTop) break; n++; }
        return n || 1;
      };
      const moveTo = (i, extend) => {
        const xs = items();
        if (!xs.length) return;
        const n = xs[Math.max(0, Math.min(xs.length - 1, i))];
        if (extend && anchor) {
          const a = xs.findIndex(e => e.p === anchor), b = xs.indexOf(n);
          sel = new Set(xs.slice(Math.min(a, b), Math.max(a, b) + 1).map(e => e.p));
        } else { sel = new Set([n.p]); anchor = n.p; }
        focusP = n.p;
        mark();
        list.querySelector(`[data-p="${CSS.escape(n.p)}"]`)?.scrollIntoView({ block: 'nearest' });
      };
      win.body.addEventListener('keydown', ev => {
        if (ev.target.closest('input, textarea') || !sheet.hidden || !lookEl.hidden) return;
        const mod = MAC ? ev.metaKey : ev.ctrlKey, k = ev.key.toLowerCase();
        if ((ev.altKey && ev.key === 'ArrowLeft') || (mod && ev.key === '[')) { ev.preventDefault(); return act.back(); }
        if ((ev.altKey && ev.key === 'ArrowRight') || (mod && ev.key === ']')) { ev.preventDefault(); return act.forward(); }
        if ((ev.altKey || mod) && ev.key === 'ArrowUp') { ev.preventDefault(); return act.up(); }
        if (mod && ev.key === 'ArrowDown') { ev.preventDefault(); return openEntry(selected()[0]); }
        if (mod && k === 'f') { ev.preventDefault(); search.focus(); search.select(); return; }
        if (mod && k === 'l') { ev.preventDefault(); return editPath(); }
        if (mod && ev.shiftKey && k === 'n') { ev.preventDefault(); return mkdir(); }
        if (mod && ev.shiftKey && (k === '.' || k === '>' || k === ':')) { ev.preventDefault(); return toggleHidden(); }
        if (!ev.target.closest('.fm__list')) return;
        const xs = items(), i = xs.findIndex(e => e.p === focusP), c = cols();
        if (ev.key === 'ArrowDown') { ev.preventDefault(); return moveTo(i < 0 ? 0 : i + c, ev.shiftKey); }
        if (ev.key === 'ArrowUp') { ev.preventDefault(); return moveTo(i < 0 ? 0 : i - c, ev.shiftKey); }
        if (ev.key === 'ArrowRight' && c > 1) { ev.preventDefault(); return moveTo(i + 1, ev.shiftKey); }
        if (ev.key === 'ArrowLeft' && c > 1) { ev.preventDefault(); return moveTo(i - 1, ev.shiftKey); }
        if (ev.key === 'Home') { ev.preventDefault(); return moveTo(0, ev.shiftKey); }
        if (ev.key === 'End') { ev.preventDefault(); return moveTo(xs.length - 1, ev.shiftKey); }
        if (ev.key === 'Enter') { ev.preventDefault(); return selected().length === 1 && openEntry(selected()[0]); }
        if (ev.key === 'Backspace' && !mod) { ev.preventDefault(); return act.up(); }
        if (ev.key === 'Delete' || (MAC && mod && ev.key === 'Backspace')) { ev.preventDefault(); return trash(ev.shiftKey); }
        if (ev.key === 'F2') { ev.preventDefault(); return rename(); }
        if (ev.key === 'Escape') { if (sel.size) { sel = new Set(); mark(); } else if (found || filter) endSearch(); return; }
        if (ev.key === ' ' && !typed) { ev.preventDefault(); const e = selected()[0]; return e && (e.dir ? showInfo(e) : look(e)); }
        if (mod && !ev.shiftKey && !ev.altKey) {
          const keys = { a: selectAll, c: () => clip('copy'), x: () => canWrite() && clip('cut'), v: () => paste(), d: duplicate, i: () => showInfo(selected()[0] || null) };
          if (keys[k]) { ev.preventDefault(); keys[k](); }
          return;
        }
        // typing a name jumps to it
        if (ev.key.length === 1 && !mod && !ev.altKey) {
          typed += ev.key.toLowerCase();
          clearTimeout(typedT);
          typedT = setTimeout(() => { typed = ''; }, 700);
          const j = xs.findIndex(e => e.name.toLowerCase().startsWith(typed));
          if (j >= 0) moveTo(j, false);
        }
      });

      qa('[data-view]').forEach(b => b.classList.toggle('is-on', b.dataset.view === P.view));
      loadPlaces();
      load(path, { push: false });
      return {
        // the window takes focus on every click: not away from a field in it (the path bar, a name being renamed)
        focus: () => { if (!win.body.contains(document.activeElement) || document.activeElement === win.body) list.focus(); },
        args: a => { if (a?.path !== undefined) load(a.path); },
      };
    },
  });
})();
