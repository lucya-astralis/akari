/* Dateifreigabe: the file server's shares (the role files, shares.py).
   A page of Einstellungen (settings.js mounts AkariViews.shares into it); without
   the role it is one switch that adds it, as Dateifreigabe on a Mac.

   The shares as rows of one group, each with its folder, who may use it and
   its rights; a share is edited in the form below the list, a new one too.
   What is saved is /etc/akari/shares.json, Samba reads akari-shares.conf made
   from it. Accounts that have no password for the shares yet are named, with
   how they get one (signing in once in the browser). */
(() => {
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const t = s => Akari.t(s);

  // the page Einstellungen → Dateifreigabe (apps/settings.js mounts it); the app only leads there,
  // so the Server-Manager's "Öffnen" of the file server lands on it too
  Akari.register('shares', { title: 'Dateifreigabe', icon: 'i-drive', art: 'files', order: 73, dock: false, launch: false,
    redirect: () => Akari.open('settings', { page: 'freigaben' }) });
  (window.AkariViews ||= {}).shares = root => {
      const win = { body: root };
      win.body.classList.add('rm', 'rm--embed', 'sh');
      let data = null, edit = null;      // edit: the share in the form (null: none open; {} a new one)
      let role = null, timer = 0;        // the role Dateiserver, while it is not here (being added, or failed)

      const load = async () => {
        clearTimeout(timer);
        if (!root.isConnected && data) return;          // the window went
        try { data = await Akari.api('/api/shares', { quiet: true }); } catch (e) { data = { error: e.message }; }
        role = null;
        if (data && !data.error && !data.installed) {
          try { const r = await Akari.api('/api/roles', { quiet: true }); role = { ...r.roles.find(x => x.id === 'files'), apt: r.apt || {} }; } catch {}
          if (role && (role.state === 'adding' || String(role.apt.running || '').startsWith('role:files'))) timer = setTimeout(load, 2000);
        }
        draw();
      };

      // without the role: one switch, as Dateifreigabe on a Mac; it adds the role Dateiserver
      const off = () => {
        const apt = role?.apt || {}, adding = role?.state === 'adding' || String(apt.running || '').startsWith('role:files');
        const failed = !adding && apt.last && !apt.last.ok && String(apt.last.job).startsWith('role:files');
        return `<p class="page__lede f-dim">${t('Ordner im Netz freigeben, für Windows, macOS und Linux. Angemeldet wird mit dem Konto und seinem Passwort.')}</p>
          <div class="grp">
            <div class="opt"><span class="opt__txt"><b>${t('Dateifreigabe')}</b>
              <small>${t(adding ? 'Wird eingerichtet … apt installiert Samba. Du kannst das Fenster schließen, es läuft weiter.' : 'Aus. Einschalten fügt die Rolle Dateiserver hinzu: Samba, und wsdd2, damit Windows den Rechner findet.')}</small></span>
              ${adding ? `<span class="f-badge f-badge--warn">${t('wird hinzugefügt …')}</span>` : `<button class="f-btn f-btn--primary" data-enable ${role ? '' : 'disabled'}>${t('Einschalten')}</button>`}</div>
            ${adding || failed ? `<div class="opt opt--stack"><span class="opt__txt"><b>${t(failed ? 'Das hat nicht geklappt.' : 'apt arbeitet')}</b></span>
              <pre class="up__log">${esc((apt.log || []).slice(-12).join('\n'))}</pre></div>` : ''}
          </div>`;
      };

      const who = s => s.users.length ? s.users.join(', ') : t('alle Konten');
      const rights = s => t(s.read_only ? 'nur lesen' : 'lesen und schreiben') + (s.guest ? ` · ${t('Gäste lesen')}` : '');

      const row = s => `<div class="rm__role">
          <svg class="rm__art"><use href="#app-files"/></svg>
          <span class="rm__txt"><b translate="no">${esc(s.name)}</b><small>${esc(s.comment || s.path)}</small>
            <span class="rm__facts"><span class="f-kbd" translate="no">\\\\${esc(Akari.system?.hostname || '')}\\${esc(s.name)}</span>
              <span class="f-dim">${esc(who(s))} · ${esc(rights(s))}</span></span></span>
          <span class="rm__acts"><button class="f-btn f-btn--sm" data-edit="${esc(s.name)}">${t('Bearbeiten')}</button>
            <button class="f-btn f-btn--sm f-btn--ghost" data-drop="${esc(s.name)}">${t('Nicht mehr freigeben')}</button></span></div>`;

      const form = s => {
        const accs = data.accounts || [];
        return `<section class="f-group rm__sec" data-form>
          <span class="f-label grp__label">${t(s.name ? 'Freigabe bearbeiten' : 'Neue Freigabe')}</span>
          <div class="grp grp--form">
            <label class="f-field"><span>${t('Name')}</span><input class="f-input" name="name" value="${esc(s.name || '')}" placeholder="${t('Fotos')}" autocomplete="off" translate="no">
              <small>${t('So erscheint sie unter Windows und macOS im Netzwerk.')}</small></label>
            <label class="f-field"><span>${t('Ordner')}</span><input class="f-input" name="path" value="${esc(s.path || '')}" placeholder="${esc(data.root)}/${t('Name')}" translate="no">
              <small>${t('Leer lassen für einen neuen Ordner unter')} ${esc(data.root)}.</small></label>
            <label class="f-field"><span>${t('Beschreibung')}</span><input class="f-input" name="comment" value="${esc(s.comment || '')}" placeholder="${t('optional')}"></label>
            <div class="f-field"><span>${t('Wer darf')}</span>
              <div class="sh__who">
                <label class="f-check"><input type="checkbox" name="all" ${!s.users?.length ? 'checked' : ''}>${t('Alle Konten')}</label>
                ${accs.map(a => `<label class="f-check" translate="no"><input type="checkbox" name="user" value="${esc(a.name)}" ${s.users?.includes(a.name) ? 'checked' : ''} ${!s.users?.length ? 'disabled' : ''}>${esc(a.name)}</label>`).join('')}
              </div></div>
            <div class="f-field"><span>${t('Rechte')}</span>
              <div class="sh__who">
                <label class="f-check"><input type="checkbox" name="read_only" ${s.read_only ? 'checked' : ''}>${t('Nur lesen')}</label>
                <label class="f-check"><input type="checkbox" name="guest" ${s.guest ? 'checked' : ''}>${t('Gäste im Netz dürfen lesen')}</label>
              </div></div>
            <div class="sh__foot"><button class="f-btn" data-cancel>${t('Abbrechen')}</button><button class="f-btn f-btn--primary" data-save>${t('Speichern')}</button></div>
          </div></section>`;
      };

      const draw = () => {
        if (!data || data.error) { win.body.innerHTML = `<div class="dk__empty"><p>${esc(data?.error || t('Akari antwortet nicht.'))}</p></div>`; return; }
        if (!data.installed) { win.body.innerHTML = off(); return; }
        const missing = (data.accounts || []).filter(a => !a.samba).map(a => a.name);
        win.body.innerHTML = `
          <p class="page__lede f-dim">${t('Ordner, die der Dateiserver im Netz freigibt. Angemeldet wird mit dem Konto und seinem Passwort.')}</p>
          ${missing.length ? `<div class="grp"><div class="opt"><span class="opt__txt"><b>${t('Noch ohne Passwort für die Freigaben')}: <span translate="no">${esc(missing.join(', '))}</span></b>
            <small>${t('Samba kennt das Passwort erst, wenn sich das Konto einmal im Browser anmeldet oder ein neues bekommt.')}</small></span></div></div>` : ''}
          <section class="f-group rm__sec"><span class="f-label grp__label">${t('Freigegeben')} · ${data.shares.length}</span>
            ${data.shares.length ? `<div class="grp rm__list">${data.shares.map(row).join('')}</div>` : `<p class="f-dim rm__none">${t('Noch nichts.')}</p>`}
            ${edit ? '' : `<div><button class="f-btn f-btn--primary" data-new><svg><use href="#i-plus"/></svg>${t('Neue Freigabe')}</button></div>`}</section>
          ${edit ? form(edit) : ''}
          <p class="f-dim rm__none">${t('Ausschalten heißt die Rolle Dateiserver entfernen:')} <button class="f-btn f-btn--sm f-btn--ghost" data-open-app="roles">${t('Server-Manager')}</button></p>
          <p class="f-dim rm__none sh__where" translate="no">${esc(data.store)} → ${esc(data.conf)}</p>`;
        if (edit) $('[data-form] input[name="name"]', win.body)?.focus();
      };
      const $ = (q, el) => el.querySelector(q);

      win.body.addEventListener('change', e => {
        if (e.target.name === 'all') win.body.querySelectorAll('[name="user"]').forEach(i => { i.disabled = e.target.checked; });
      });
      win.body.addEventListener('click', async e => {
        const b = e.target.closest('button'); if (!b) return;
        if (b.dataset.openApp) return Akari.open(b.dataset.openApp);
        if ('enable' in b.dataset) {
          const ok = await Akari.ask({ title: t('Dateifreigabe einschalten?'), text: `${t('apt installiert')}: ${(role.packages || []).join(', ')}.`, ok: t('Einschalten') });
          if (!ok) return;
          b.disabled = true;
          try { await Akari.api('/api/roles/files', { method: 'POST', json: { action: 'add' } }); } catch {}
          return load();
        }
        if ('new' in b.dataset) { edit = {}; return draw(); }
        if ('cancel' in b.dataset) { edit = null; return draw(); }
        if (b.dataset.edit) { edit = { ...data.shares.find(s => s.name === b.dataset.edit) }; edit.old = edit.name; return draw(); }
        if (b.dataset.drop) {
          const ok = await Akari.ask({ title: `${b.dataset.drop} ${t('nicht mehr freigeben?')}`, text: t('Der Ordner und seine Dateien bleiben.'), ok: t('Nicht mehr freigeben'), danger: true });
          if (!ok) return;
          try { await Akari.api(`/api/shares/${encodeURIComponent(b.dataset.drop)}`, { method: 'DELETE' }); } catch {}
          return load();
        }
        if ('save' in b.dataset) {
          const f = $('[data-form]', win.body), v = n => $(`[name="${n}"]`, f);
          const all = v('all').checked;
          const body = { name: v('name').value.trim(), path: v('path').value.trim(), comment: v('comment').value.trim(),
            users: all ? [] : [...f.querySelectorAll('[name="user"]:checked')].map(i => i.value),
            read_only: v('read_only').checked, guest: v('guest').checked, old_name: edit.old || null };
          b.disabled = true;
          try { await Akari.api('/api/shares', { method: 'PUT', json: body }); edit = null; } catch { b.disabled = false; return; }
          return load();
        }
      });

      load();
      return { reload: load };
  };
})();
