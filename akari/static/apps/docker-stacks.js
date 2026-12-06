/* Docker → Stacks and Adressen: the pages for what a Debian server with Docker
   is mostly for. docker.js mounts them (Akari.dockerStacks) and calls render
   for its pages 'stacks' and 'addresses'.

   Stacks are Compose projects under /srv/stacks (or adopted where they are):
   the file and its .env in an editor, checked by Akari before anything is
   saved (stacks.py audit). A finding that would make the stack root on the
   machine (privileged, the Docker socket, the host's network, /etc …) blocks
   saving and starting until an admin ticks it off: exactly those findings,
   until the file changes. Start, stop, update, nightly backup, restore.

   Adressen are names with HTTPS for a container's port, served by this
   machine's Caddy, or the setting that another server is the reverse proxy.
   All of it is /api/docker/stacks… and /api/docker/proxy… (admins only). */
(() => {
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const t = s => Akari.t(s);
  const when = sec => sec ? new Date(sec * 1000).toLocaleString(Akari.locale(), { dateStyle: 'short', timeStyle: 'short' }) : '–';
  const STATE = { running: ['läuft', 'ok'], partial: ['läuft teilweise', 'warn'], stopped: ['steht', ''], empty: ['nicht gestartet', ''] };
  const JOB = { up: 'startet …', down: 'hält an …', restart: 'startet neu …', update: 'aktualisiert …', check: 'sucht Updates …', backup: 'sichert …', restore: 'stellt wieder her …' };
  const TEMPLATE = `services:
  app:
    image: nginx:1.27
    restart: unless-stopped
    ports:
      - "127.0.0.1:8080:80"     # nur über eine Adresse (Docker → Adressen); ohne 127.0.0.1: aus dem Netz
    volumes:
      - ./data:/usr/share/nginx/html:ro
`;

  Akari.dockerStacks = (main, { head }) => {
    let view = null, timer = null, alive = true, page = null;   // view: null (list) | {stack, new}
    let draft = null;                                            // the editor's text, kept across redraws

    const stop = () => { clearTimeout(timer); };
    const later = (fn, ms) => { clearTimeout(timer); if (alive) timer = setTimeout(fn, ms); };

    /* ---------- the list ---------- */
    const list = async () => {
      let r;
      try { r = await Akari.api('/api/docker/stacks', { quiet: true }); } catch (e) { main.innerHTML = `<div class="dk__empty"><p>${esc(e.message)}</p></div>`; return; }
      if (page !== 'stacks' || view) return;
      if (!r.installed) {
        main.innerHTML = `${head('Stacks')}<div class="dk__empty dk__empty--small"><p class="f-dim">${t('Docker Compose fehlt. Es kommt mit der Rolle Container-Host (docker-compose).')}</p></div>`;
        return;
      }
      const busy = r.stacks.some(s => s.job) || r.maint;
      main.innerHTML = `${head('Stacks', 'Compose-Projekte: eine Datei beschreibt die Container einer App. Akari prüft sie, startet, aktualisiert und sichert sie.',
          `<button class="f-btn f-btn--sm" data-sk-maint ${r.maint ? 'disabled' : ''}><svg><use href="#i-refresh"/></svg>${t(r.maint ? 'Prüft …' : 'Nach Updates sehen')}</button>
           <button class="f-btn f-btn--sm f-btn--primary" data-sk-new><svg><use href="#i-plus"/></svg>${t('Neuer Stack')}</button>`)}
        <div class="grp">${r.stacks.map(s => {
          const [label, tone] = STATE[s.state] || [s.state, ''];
          return `<div class="dk__row sk__row" data-sk-open="${esc(s.name)}" tabindex="0">
            <i class="dk__dot ${s.state === 'running' ? (s.unhealthy ? 'is-warn' : 'is-ok') : s.state === 'partial' ? 'is-warn' : ''}"></i>
            <span class="dk__name" translate="no"><b>${esc(s.name)}</b><small>${esc(s.dir)}${s.adopted ? ` · ${t('übernommen')}` : ''}</small></span>
            <span class="sk__tags">${s.job ? `<span class="f-badge f-badge--warn">${esc(t(JOB[s.job] || 'arbeitet …'))}</span>`
              : `<span class="f-badge ${tone ? `f-badge--${tone}` : ''}">${esc(t(label))}${s.total ? ` ${s.running}/${s.total}` : ''}</span>`}
              ${s.updates.length ? `<span class="f-badge f-badge--acc f-tip" data-tip="${esc(s.updates.join(', '))}">${t('Update')}</span>` : ''}
              ${s.unhealthy ? `<span class="f-badge f-badge--err">${s.unhealthy} ${t('ungesund')}</span>` : ''}
              ${s.last && !s.last.ok ? `<span class="f-badge f-badge--err f-tip" data-tip="${esc(s.last.note || '')}">${t('Fehler')}</span>` : ''}</span>
            <span class="dk__status">${[s.auto_update && t('aktualisiert sich'), s.backup && t('nachts gesichert')].filter(Boolean).join(' · ')}</span>
            <span class="dk__rowacts">${s.job ? '<span class="dk__spin" aria-hidden="true"></span>' : s.state === 'running' || s.state === 'partial'
              ? `<button class="f-btn f-btn--ghost f-btn--icon f-tip" data-sk-job="down" data-name="${esc(s.name)}" data-tip="${t('Anhalten')}" aria-label="${t('Anhalten')}"><svg><use href="#i-pause"/></svg></button>`
              : `<button class="f-btn f-btn--ghost f-btn--icon f-tip" data-sk-job="up" data-name="${esc(s.name)}" data-tip="${t('Starten')}" aria-label="${t('Starten')}"><svg><use href="#i-play"/></svg></button>`}
              ${s.updates.length && !s.job ? `<button class="f-btn f-btn--ghost f-btn--icon f-tip" data-sk-job="update" data-name="${esc(s.name)}" data-tip="${t('Aktualisieren')}" aria-label="${t('Aktualisieren')}"><svg><use href="#i-down"/></svg></button>` : ''}</span>
          </div>`;
        }).join('') || `<div class="opt"><span class="opt__txt"><small>${t('Noch keine Stacks. Lege einen an oder übernimm ein Compose-Projekt, das schon läuft.')}</small></span></div>`}</div>
        ${r.foreign.length ? `<span class="f-label grp__label">${t('Von Hand gestartet')}</span>
          <div class="grp">${r.foreign.map(f => `<div class="opt"><span class="opt__txt"><b translate="no">${esc(f.name)}</b><small translate="no">${esc(f.dir || '')} · ${f.running}/${f.total} ${t('laufen')}</small></span>
            <button class="f-btn f-btn--sm" data-sk-adopt="${esc(f.name)}">${t('Übernehmen')}</button></div>`).join('')}</div>
          <p class="f-dim sk__note">${t('Übernehmen lässt die Dateien, wo sie sind: Akari prüft die Datei, zeigt den Stack hier und kann ihn aktualisieren und sichern.')}</p>` : ''}
        ${r.loose.length ? `<p class="f-dim sk__note">${r.loose.length} ${t('Container ohne Compose laufen außerdem; sie stehen unter Container.')}</p>` : ''}`;
      requestAnimationFrame(() => Facet.layout());
      later(() => page === 'stacks' && !view && list(), busy ? 2000 : 6000);
    };

    /* ---------- one stack: its containers, settings, file, backups, log ---------- */
    const findingsHtml = (fs, accepted) => !fs.length ? `<p class="f-dim sk__ok">${t('Keine Hinweise.')}</p>` : `<ul class="sk__findings">${fs.map(f =>
      `<li class="sk__f sk__f--${f.level}"><b>${f.level === 'danger' ? t('Gefahr') : t('Hinweis')}</b><span translate="no">${esc(f.service || '')}</span><span>${esc(t(f.text))}</span></li>`).join('')}</ul>
      ${fs.some(f => f.level === 'danger') && !accepted ? `<label class="f-check sk__accept"><input type="checkbox" data-sk-accept>
        ${t('Ich habe das geprüft: Dieser Stack bekommt damit Rechte über den ganzen Rechner.')}</label>` : ''}`;

    const detail = async () => {
      const v = view;
      if (v.new) {
        draft = draft || { name: '', compose: TEMPLATE, env: '' };
        main.innerHTML = `<header class="dk__head"><div class="dk__crumbs"><button class="f-btn f-btn--sm f-btn--ghost" data-sk-back><svg><use href="#i-back"/></svg>${t('Stacks')}</button>
            <h2 class="f-h2">${t('Neuer Stack')}</h2></div></header>
          <form class="grp grp--form" data-sk-form autocomplete="off">
            <label class="f-field"><span>Name</span><input class="f-input" name="name" required pattern="[a-z0-9][a-z0-9_\\-]{0,39}" spellcheck="false" placeholder="nextcloud" value="${esc(draft.name)}">
              <small>${t('Kleinbuchstaben, Ziffern, - und _. Der Ordner wird /srv/stacks/NAME.')}</small></label>
            ${editor(draft)}
            <div data-sk-findings></div>
            <div class="grp__foot"><span class="f-dim" data-sk-state></span><button class="f-btn" type="button" data-sk-check>${t('Prüfen')}</button>
              <button class="f-btn f-btn--primary" type="submit">${t('Anlegen')}</button></div>
          </form>`;
        main.querySelector('[name="name"]').focus();
        return;
      }
      let d;
      try { d = await Akari.api(`/api/docker/stacks/${encodeURIComponent(v.stack)}`, { quiet: true }); } catch { view = null; return list(); }
      if (view !== v) return;
      let ov = null;
      try { ov = (await Akari.api('/api/docker/stacks', { quiet: true })).stacks.find(s => s.name === v.stack); } catch {}
      if (view !== v) return;
      const keep = main.querySelector('[data-sk-form]') && draft && draft.stack === v.stack;
      if (!keep) draft = { stack: v.stack, compose: d.compose, env: d.env };
      const s = ov || { containers: [], updates: [], state: 'empty' };
      const [label, tone] = STATE[s.state] || [s.state, ''];
      const html = `<header class="dk__head"><div class="dk__crumbs"><button class="f-btn f-btn--sm f-btn--ghost" data-sk-back><svg><use href="#i-back"/></svg>${t('Stacks')}</button>
          <h2 class="f-h2" translate="no">${esc(d.name)}</h2><span class="f-badge ${tone ? `f-badge--${tone}` : ''}">${esc(t(label))}</span>
          ${d.job ? `<span class="f-badge f-badge--warn">${esc(t(JOB[d.job] || 'arbeitet …'))}</span>` : ''}</div>
          <div class="dk__acts">${d.job ? '<span class="dk__spin" aria-hidden="true"></span>' : `
            ${s.state === 'running' || s.state === 'partial'
              ? `<button class="f-btn f-btn--sm" data-sk-job="down" data-name="${esc(d.name)}"><svg><use href="#i-pause"/></svg>${t('Anhalten')}</button>
                 <button class="f-btn f-btn--sm" data-sk-job="restart" data-name="${esc(d.name)}"><svg><use href="#i-refresh"/></svg>${t('Neu starten')}</button>`
              : `<button class="f-btn f-btn--sm f-btn--primary" data-sk-job="up" data-name="${esc(d.name)}" ${d.accepted ? '' : 'disabled'}><svg><use href="#i-play"/></svg>${t('Starten')}</button>`}
            <button class="f-btn f-btn--sm" data-sk-job="update" data-name="${esc(d.name)}" ${d.accepted ? '' : 'disabled'}><svg><use href="#i-down"/></svg>${t(s.updates.length ? 'Update einspielen' : 'Images aktualisieren')}</button>
            <button class="f-btn f-btn--ghost f-btn--icon f-tip" data-sk-more="${esc(d.name)}" data-tip="${t('Mehr')}" aria-label="${t('Mehr')}"><svg><use href="#i-list"/></svg></button>`}</div></header>
        ${d.last && !d.last.ok ? `<p class="f-status f-status--err">${t('Zuletzt fehlgeschlagen')}: ${esc(d.last.action)} · ${esc(d.last.note || '')}</p>` : ''}
        ${!d.accepted && !d.invalid ? `<p class="f-status f-status--err">${t('Die Datei hat Gefahren, die noch niemand erlaubt hat: Akari startet den Stack erst danach. Unten prüfen.')}</p>` : ''}
        ${d.invalid ? `<p class="f-status f-status--err">${esc(d.invalid)}</p>` : ''}
        ${s.updates.length ? `<p class="f-status">${t('Neuere Images sind da für')}: <b translate="no">${esc(s.updates.join(', '))}</b></p>` : ''}
        <div class="grp" translate="no">${s.containers.map(c => `<div class="dk__row dk__row--plain"><i class="dk__dot ${c.state === 'running' ? (c.health === 'unhealthy' ? 'is-warn' : 'is-ok') : ''}"></i>
            <span class="dk__name"><b>${esc(c.service || c.name)}</b><small>${esc(c.image)}</small></span>
            <span class="dk__ports">${c.ports.map(p => `<code>${esc(p)}</code>`).join('')}</span><span class="dk__status">${esc(c.status)}</span></div>`).join('')
          || `<div class="opt"><span class="opt__txt"><small>${t('Keine Container: noch nicht gestartet.')}</small></span></div>`}</div>
        <span class="f-label grp__label">${t('Pflege')}</span>
        <div class="grp">
          <label class="opt"><span class="opt__txt"><b>${t('Aktualisiert sich selbst')}</b><small>${t('Nachts neue Images laden und den Stack damit neu starten. Ohne das meldet Akari Updates nur (auch an Lucent).')}</small></span>
            <span class="f-switch"><input type="checkbox" data-sk-set="auto_update" ${d.auto_update ? 'checked' : ''}><i></i></span></label>
          <label class="opt"><span class="opt__txt"><b>${t('Nachts sichern')}</b><small>${t('Hält den Stack kurz an und sichert Ordner und Volumes nach /srv/backups/stacks; die letzten sieben bleiben.')}</small></span>
            <span class="f-switch"><input type="checkbox" data-sk-set="backup" ${d.backup ? 'checked' : ''}><i></i></span></label>
        </div>
        <span class="f-label grp__label">${t('Compose-Datei')} <span class="f-dim" translate="no">${esc(d.dir)}/${esc(d.file)}</span></span>
        <form class="grp grp--form" data-sk-form autocomplete="off">
          ${editor(draft)}
          <div data-sk-findings>${findingsHtml(d.findings, d.accepted)}</div>
          <div class="grp__foot"><span class="f-dim" data-sk-state></span><button class="f-btn" type="button" data-sk-check>${t('Prüfen')}</button>
            <button class="f-btn f-btn--primary" type="submit">${t('Sichern')}</button></div>
        </form>
        <span class="f-label grp__label">${t('Sicherungen')}</span>
        <div class="grp">${d.backups.map(b => `<div class="opt"><span class="opt__txt"><b>${when(b.at)}</b><small translate="no">${esc(b.file)} · ${Akari.fmtBytes(b.size)}</small></span>
            <a class="f-btn f-btn--sm f-btn--ghost" href="/api/docker/stacks/${encodeURIComponent(d.name)}/backups/${encodeURIComponent(b.file)}" download>${t('Laden')}</a>
            <button class="f-btn f-btn--sm" data-sk-restore="${esc(b.file)}" data-name="${esc(d.name)}" ${d.job ? 'disabled' : ''}>${t('Wiederherstellen')}</button></div>`).join('')
          || `<div class="opt"><span class="opt__txt"><small>${t('Noch keine.')}</small></span></div>`}
          <div class="opt"><span class="opt__txt"><small>${t('Eine Sicherung enthält die .env und alle Daten: Sie bleibt auf diesem Rechner, nur für Konten, die verwalten.')}</small></span>
            <button class="f-btn f-btn--sm" data-sk-job="backup" data-name="${esc(d.name)}" ${d.job ? 'disabled' : ''}>${t('Jetzt sichern')}</button></div></div>
        <div class="dk__ghead"><span class="f-label">${t('Protokoll')}</span><button class="f-btn f-btn--sm f-btn--ghost" data-sk-logs="${esc(d.name)}">${t('Container-Ausgabe')}</button></div>
        <pre class="dk__log dk__log--small sk__log" data-sk-log translate="no">${esc(d.job_log.join('\n') || t('(noch nichts)'))}</pre>`;
      const pos = main.scrollTop;
      if (keep) {      // the editor stays as typed: everything else is drawn afresh around it
        const form = main.querySelector('[data-sk-form]');
        const tmp = document.createElement('div'); tmp.innerHTML = html;
        tmp.querySelector('[data-sk-form]').replaceWith(form);
        main.replaceChildren(...tmp.childNodes);
      } else main.innerHTML = html;
      main.scrollTop = pos;
      later(() => view === v && detail(), d.job ? 2000 : 8000);
    };

    const editor = dr => `
      <label class="f-field"><span>compose.yaml</span><textarea class="f-input sk__code" name="compose" rows="16" spellcheck="false" autocapitalize="off" translate="no">${esc(dr.compose)}</textarea></label>
      <details class="sk__env" ${dr.env ? '' : ''}><summary class="f-label">.env ${dr.env ? `<span class="f-dim">(${dr.env.split('\n').filter(l => l.trim() && !l.startsWith('#')).length} ${t('Variablen')})</span>` : ''}</summary>
        <label class="f-field"><textarea class="f-input sk__code" name="env" rows="6" spellcheck="false" autocapitalize="off" translate="no" placeholder="POSTGRES_PASSWORD=…">${esc(dr.env)}</textarea>
        <small>${t('Geheimnisse wie Passwörter gehören hierher, nicht in die Compose-Datei. Nur root kann die Datei lesen.')}</small></label></details>`;

    /* ---------- checking and saving ---------- */
    const form = () => main.querySelector('[data-sk-form]');
    const values = () => { const f = form().elements; return { name: view.new ? f.name.value.trim() : view.stack, compose: f.compose.value, env: f.env.value }; };
    let lastCheck = null;
    const check = async () => {
      const v = values(), out = main.querySelector('[data-sk-findings]'), state = main.querySelector('[data-sk-state]');
      state.textContent = t('Prüft …');
      try {
        lastCheck = await Akari.api('/api/docker/stacks-check', { method: 'POST', json: v, quiet: true });
        lastCheck.text = v.compose + '\0' + v.env;
        out.innerHTML = findingsHtml(lastCheck.findings, false);
        state.textContent = `${lastCheck.services.length} ${t('Dienste')}: ${lastCheck.services.join(', ')}`;
      } catch (e) { out.innerHTML = ''; state.textContent = e.message; lastCheck = null; }
      return lastCheck;
    };
    main.addEventListener('submit', async e => {
      if (!e.target.matches('[data-sk-form]')) return;
      e.preventDefault();
      const v = values(), state = main.querySelector('[data-sk-state]'), btn = e.target.querySelector('[type="submit"]');
      // the fingerprint goes only with what was checked and ticked off, and only for the same text
      const ticked = main.querySelector('[data-sk-accept]')?.checked;
      const accept = ticked && lastCheck && lastCheck.text === v.compose + '\0' + v.env ? lastCheck.fingerprint : null;
      btn.disabled = true; state.textContent = t('Prüft und sichert …');
      try {
        const r = await Akari.api(`/api/docker/stacks/${encodeURIComponent(v.name)}`, { method: 'PUT', json: { compose: v.compose, env: v.env, accept, new: !!view.new }, quiet: true });
        Akari.notify(t(view.new ? 'Der Stack ist angelegt. Starten, wenn alles passt.' : 'Gesichert. Neu starten oder aktualisieren übernimmt es.'));
        draft = null; lastCheck = null;
        view = { stack: r.name }; detail();
      } catch (err) {
        btn.disabled = false;
        if (err.status === 409 && err.detail?.findings) {
          await check();
          state.textContent = t('Erst die Gefahren prüfen und ausdrücklich erlauben.');
        } else state.textContent = err.message;
      }
    });
    main.addEventListener('input', e => {
      if (!e.target.closest('[data-sk-form]') || !draft) return;
      const f = form().elements;
      draft.compose = f.compose.value; draft.env = f.env.value; if (f.name) draft.name = f.name.value;
      if (lastCheck && lastCheck.text !== draft.compose + '\0' + draft.env) {     // changed since the check: tick off again
        const a = main.querySelector('[data-sk-accept]'); if (a) { a.checked = false; a.closest('label').hidden = true; }
      }
    });

    const job = async (name, action, arg = '') => {
      try { await Akari.api(`/api/docker/stacks/${encodeURIComponent(name)}/${action}`, { method: 'POST', json: { arg } }); }
      catch (err) {
        if (err.status === 409) { view = { stack: name }; draft = null; detail(); }
        return;
      }
      view ? later(detail, 600) : later(list, 600);
    };

    main.addEventListener('click', async e => {
      if (page !== 'stacks') return;
      const b = e.target.closest('button, [data-sk-open]');
      if (!b) return;
      if (b.matches('[data-sk-new]')) { view = { new: true }; draft = null; return detail(); }
      if (b.matches('[data-sk-back]')) { view = null; draft = null; return list(); }
      if (b.matches('[data-sk-maint]')) { b.disabled = true; await Akari.api('/api/docker/stacks-maint', { method: 'POST' }).catch(() => {}); return later(list, 800); }
      if (b.matches('[data-sk-check]')) return check();
      if (b.matches('[data-sk-job]')) { b.disabled = true; return job(b.dataset.name, b.dataset.skJob); }
      if (b.matches('[data-sk-adopt]')) {
        const name = b.dataset.skAdopt;
        if (!await Akari.ask({ title: `${name} ${t('übernehmen?')}`, text: t('Die Dateien bleiben, wo sie sind. Akari prüft die Compose-Datei; hat sie Gefahren, startet Akari den Stack erst, wenn sie erlaubt sind (er läuft bis dahin weiter wie bisher).'), ok: t('Übernehmen') })) return;
        try { await Akari.api('/api/docker/stacks-adopt', { method: 'POST', json: { project: name } }); view = { stack: name }; draft = null; return detail(); } catch {}
        return list();
      }
      if (b.matches('[data-sk-restore]')) {
        if (!await Akari.ask({ title: t('Wiederherstellen?'), text: `${t('Der Stack wird angehalten; sein Ordner und seine Volumes werden durch den Stand der Sicherung ersetzt')} (${b.dataset.skRestore}).`, ok: t('Wiederherstellen'), danger: true })) return;
        return job(b.dataset.name, 'restore', b.dataset.skRestore);
      }
      if (b.matches('[data-sk-logs]')) {
        const pre = main.querySelector('[data-sk-log]');
        pre.textContent = '…';
        try { pre.textContent = (await Akari.api(`/api/docker/stacks/${encodeURIComponent(b.dataset.skLogs)}/logs?lines=400`, { quiet: true })).text || t('(noch nichts)'); pre.scrollTop = pre.scrollHeight; } catch (err) { pre.textContent = err.message; }
        return clearTimeout(timer);                 // the output stays until the next action
      }
      if (b.matches('[data-sk-more]')) {
        const name = b.dataset.skMore;
        return Akari.menu(e, [
          { label: t('Nach Updates sehen'), icon: 'i-refresh', act: () => job(name, 'check') },
          { label: t('Gefahren erlauben …'), icon: 'i-shield', act: () => { main.querySelector('[data-sk-check]')?.click(); main.querySelector('[data-sk-form]')?.scrollIntoView({ behavior: 'smooth' }); } },
          '-',
          { label: t('Von der Liste nehmen …'), icon: 'i-x', act: () => forget(name, false) },
          { label: t('Löschen …'), icon: 'i-trash', danger: true, act: () => forget(name, true) },
        ]);
      }
      const r = b.closest('[data-sk-open]');
      if (r && !e.target.closest('button')) { view = { stack: r.dataset.skOpen }; draft = null; detail(); }
    });
    main.addEventListener('keydown', e => { const r = e.target.closest('[data-sk-open]'); if (r && e.key === 'Enter' && page === 'stacks') { view = { stack: r.dataset.skOpen }; draft = null; detail(); } });
    // ticking off: accept now for an adopted file (nothing to save) or keep it for Sichern
    main.addEventListener('change', async e => {
      if (page === 'stacks' && e.target.matches('[data-sk-set]')) {
        try { await Akari.api(`/api/docker/stacks/${encodeURIComponent(view.stack)}`, { method: 'PATCH', json: { [e.target.dataset.skSet]: e.target.checked } }); }
        catch { e.target.checked = !e.target.checked; }
      }
      if (page === 'stacks' && e.target.matches('[data-sk-accept]') && e.target.checked && view?.stack && lastCheck) {
        const v = values();
        if (lastCheck.text !== v.compose + '\0' + v.env || draft?.compose !== v.compose) return;
        // unchanged against the file on disk? then accept without saving (the adopted case)
        try {
          const d = await Akari.api(`/api/docker/stacks/${encodeURIComponent(view.stack)}`, { quiet: true });
          if (d.compose === v.compose && d.env === v.env) {
            await Akari.api(`/api/docker/stacks/${encodeURIComponent(view.stack)}/accept`, { method: 'POST', json: { fingerprint: lastCheck.fingerprint } });
            Akari.notify(t('Erlaubt, bis sich die Datei ändert.'));
            draft = null; detail();
          }
        } catch {}
      }
    });

    const forget = async (name, del) => {
      if (!await Akari.ask(del
        ? { title: `${name} ${t('löschen?')}`, text: t('Hält den Stack an und löscht seinen Ordner und seine Volumes, also alle Daten. Sicherungen bleiben. Das lässt sich nicht rückgängig machen.'), label: t('Zum Bestätigen den Namen eintippen'), value: '', ok: t('Löschen'), danger: true }
        : { title: `${name} ${t('von der Liste nehmen?')}`, text: t('Hält den Stack an. Ordner, Volumes und Sicherungen bleiben.'), ok: t('Von der Liste nehmen') })
        .then(x => del ? x === name : x)) return;
      try { await Akari.api(`/api/docker/stacks/${encodeURIComponent(name)}${del ? '?delete=true' : ''}`, { method: 'DELETE' }); } catch {}
      view = null; draft = null; list();
    };

    /* ---------- Adressen ---------- */
    const addresses = async () => {
      let r;
      try { r = await Akari.api('/api/docker/proxy', { quiet: true }); } catch (e) { main.innerHTML = `<div class="dk__empty"><p>${esc(e.message)}</p></div>`; return; }
      if (page !== 'addresses') return;
      const ports = r.ports.filter((p, i, a) => a.findIndex(q => q.port === p.port) === i);
      main.innerHTML = `${head('Adressen', 'Ein Name mit HTTPS für die Web-App eines Containers: cloud.example.org statt 192.168.1.10:8080.')}
        ${r.installed ? '' : `<p class="f-status f-status--err">${t('Adressen brauchen Caddy, das mit der Rolle Desktop kommt.')}</p>`}
        <div class="grp">${r.sites.map(x => `<div class="opt"><span class="opt__txt"><b translate="no">${esc(x.host)}</b>
            <small translate="no">→ 127.0.0.1:${x.port}${x.target ? ` · ${esc(x.target.container)}` : ` · ${t('kein Container auf diesem Port')}`} · ${t(x.tls === 'public' ? "Let's Encrypt" : 'eigenes Zertifikat')} · ${t(x.access === 'lan' ? 'nur lokales Netz' : 'alle')}</small></span>
            <a class="f-btn f-btn--sm f-btn--ghost" href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${t('Öffnen')}</a>
            <button class="f-btn f-btn--ghost f-btn--icon f-tip" data-px-rm="${esc(x.host)}" data-tip="${t('Entfernen')}" aria-label="${t('Entfernen')}"><svg><use href="#i-trash"/></svg></button></div>`).join('')
          || `<div class="opt"><span class="opt__txt"><small>${t('Noch keine Adressen.')}</small></span></div>`}</div>
        <span class="f-label grp__label">${t('Neue Adresse')}</span>
        <form class="grp grp--form" data-px-form autocomplete="off">
          <label class="f-field"><span>${t('Name')}</span><input class="f-input" name="host" required spellcheck="false" placeholder="cloud.example.org"><small>${t('Der Name muss auf diesen Rechner zeigen (DNS oder Router).')}</small></label>
          <label class="f-field"><span>${t('Container-Port')}</span><input class="f-input" name="port" required inputmode="numeric" list="px-ports" placeholder="8080">
            <datalist id="px-ports">${ports.map(p => `<option value="${p.port}">${esc(p.container)}${p.stack ? ` (${esc(p.stack)})` : ''}</option>`).join('')}</datalist>
            <small>${t('Der Port, den der Container auf diesem Rechner veröffentlicht. Am sichersten nur für diesen Rechner: "127.0.0.1:8080:80" in der Compose-Datei.')}</small></label>
          <label class="f-field"><span>${t('Zertifikat')}</span><select class="f-input f-select" name="tls">
            <option value="">${t('Automatisch')}</option><option value="public">${t("Let's Encrypt (öffentlicher Name, Ports 80 und 443 von außen erreichbar)")}</option><option value="internal">${t('Eigenes (Heimnetz; Browser warnen, bis Akaris Zertifikat vertraut ist)')}</option></select></label>
          <label class="f-field"><span>${t('Wer darf')}</span><select class="f-input f-select" name="access">
            <option value="lan">${t('Nur das lokale Netz')}</option><option value="any">${t('Alle, auch aus dem Internet')}</option></select></label>
          <div class="grp__foot"><span class="f-dim" data-px-state></span><button class="f-btn f-btn--primary" type="submit">${t('Hinzufügen')}</button></div>
        </form>
        <span class="f-label grp__label">${t('Ein anderer Server ist der Reverse Proxy')}</span>
        <form class="grp grp--form" data-px-ext>
          <label class="opt"><span class="opt__txt"><b>${t('Anfragen kommen über einen anderen Server')}</b>
            <small>${t('Nginx Proxy Manager, Traefik oder ein anderer Akari leitet weiter. Akari glaubt dann nur ihm, wer wirklich fragt; in der Firewall lassen sich Container-Ports nur für ihn öffnen.')}</small></span>
            <span class="f-switch"><input type="checkbox" name="on" ${r.external.on ? 'checked' : ''}><i></i></span></label>
          <label class="f-field"><span>${t('Seine Adressen')}</span><textarea class="f-input sk__code" name="addresses" rows="2" spellcheck="false" placeholder="192.168.1.5">${esc(r.external.addresses.join('\n'))}</textarea>
            <small>${t('Eine je Zeile, höchstens ein /24. Dort als Ziel eintragen')}: <code translate="no">http://${esc(r.address || 'DIESER-RECHNER')}:PORT</code></small></label>
          <div class="grp__foot"><span class="f-dim" data-px-ext-state></span><button class="f-btn" type="button" data-px-fw>${t('Container-Ports in der Firewall')}</button><button class="f-btn f-btn--primary" type="submit">${t('Sichern')}</button></div>
        </form>`;
      requestAnimationFrame(() => Facet.layout());
    };
    main.addEventListener('submit', async e => {
      if (e.target.matches('[data-px-form]')) {
        e.preventDefault();
        const f = e.target.elements, state = e.target.querySelector('[data-px-state]');
        state.textContent = t('Caddy prüft …');
        try {
          await Akari.api('/api/docker/proxy/sites', { method: 'PUT', json: { host: f.host.value.trim(), port: Number(f.port.value), tls: f.tls.value || null, access: f.access.value }, quiet: true });
          Akari.notify(t('Die Adresse ist da. Das erste Zertifikat kann eine Minute dauern.'));
          addresses();
        } catch (err) { state.textContent = err.message; }
      }
      if (e.target.matches('[data-px-ext]')) {
        e.preventDefault();
        const f = e.target.elements, state = e.target.querySelector('[data-px-ext-state]');
        try {
          await Akari.api('/api/docker/proxy/external', { method: 'PUT', json: { on: f.on.checked, addresses: f.addresses.value.split(/[\s,]+/).filter(Boolean) }, quiet: true });
          state.textContent = t('Gesichert.');
        } catch (err) { state.textContent = err.message; }
      }
    });
    main.addEventListener('click', async e => {
      if (page !== 'addresses') return;
      const b = e.target.closest('button');
      if (b?.matches('[data-px-rm]')) {
        if (!await Akari.ask({ title: `${b.dataset.pxRm} ${t('entfernen?')}`, text: t('Der Container läuft weiter; nur der Name führt nicht mehr hin.'), ok: t('Entfernen'), danger: true })) return;
        await Akari.api(`/api/docker/proxy/sites/${encodeURIComponent(b.dataset.pxRm)}`, { method: 'DELETE' }).catch(() => {});
        addresses();
      }
      if (b?.matches('[data-px-fw]')) Akari.open('settings', { page: 'firewall' });
    });

    return {
      render(p) { page = p; stop(); if (p === 'stacks') return view ? detail() : list(); if (p === 'addresses') return addresses(); },
      leave() { page = null; view = null; draft = null; stop(); },
      close() { alive = false; stop(); },
    };
  };
})();
