/* Netzlaufwerke: other machines' storage, mounted here (SMB, NFS, iSCSI; drives.py).
   A page of Einstellungen (settings.js mounts AkariViews.drives into it).

   The drives as rows of one group, each with where it comes from, the folder
   it appears in, whether it is connected and how full it is; connect and
   disconnect without forgetting it, edit, forget. A drive is edited in the
   form below the list: the kind first, then the server, and "Suchen" asks
   the server what it offers (shares, exports, targets) so one is a click.
   Saving tries the mount: one that does not mount is not kept, and the
   message says why. */
(() => {
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const t = s => Akari.t(s);
  const KINDS = [['smb', 'SMB'], ['nfs', 'NFS'], ['iscsi', 'iSCSI']];
  const VERSIONS = { smb: ['', '3.1.1', '3.0', '2.1', '2.0', '1.0'], nfs: ['', '4.2', '4.1', '4', '3'] };
  const size = n => {
    const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0;
    while (n >= 1000 && i < u.length - 1) { n /= 1000; i++; }
    return `${i ? n.toFixed(n < 10 ? 1 : 0) : n} ${u[i]}`;
  };

  // the page Einstellungen → Netzlaufwerke (apps/settings.js mounts it); the app only leads there
  Akari.register('drives', { title: 'Netzlaufwerke', icon: 'i-drive', art: 'files', order: 74, dock: false, launch: false,
    redirect: () => Akari.open('settings', { page: 'netzlaufwerke' }) });
  (window.AkariViews ||= {}).drives = root => {
      const win = { body: root };
      win.body.classList.add('rm', 'rm--embed', 'sh', 'nd');
      const uid = Math.random().toString(36).slice(2, 8);     // ids of the form's radios, one set per window
      let data = null, edit = null, found = null, busy = false;   // edit: the drive in the form (null: none; {} a new one)

      const load = async () => {
        try { data = await Akari.api('/api/drives', { quiet: true }); } catch (e) { data = { error: e.message }; }
        draw();
      };
      const $ = (q, el = win.body) => el.querySelector(q);

      const STATE = { on: ['verbunden', 'ok'], off: ['getrennt', ''], failed: ['Fehler', 'err'], activating: ['verbindet …', 'warn'] };
      const badge = st => { const [l, tone] = STATE[st] || [st, '']; return `<span class="f-badge ${tone ? `f-badge--${tone}` : ''}">${esc(t(l))}</span>`; };
      const who = d => d.kind === 'nfs' ? t('Rechte vom Server') : (d.shared ? t('alle Konten') : (d.owner || 'root')) + (d.read_only ? ` · ${t('nur lesen')}` : '');

      const row = d => {
        const u = d.usage, pct = u && u.size ? Math.max(1, Math.round(u.used / u.size * 100)) : 0;
        return `<div class="rm__role nd__row">
          <svg class="rm__art"><use href="#app-files"/></svg>
          <span class="rm__txt"><b><span translate="no">${esc(d.name)}</span> <span class="f-badge">${esc(d.kind === 'iscsi' ? 'iSCSI' : d.kind.toUpperCase())}</span> ${badge(d.state)}</b>
            <small translate="no">${esc(d.address)} → ${esc(d.path)}</small>
            ${u ? `<span class="nd__use"><span class="f-meter ${pct > 90 ? 'f-meter--warn' : ''}"><b style="--v:${pct}%"></b></span>
              <small class="f-dim">${esc(size(u.used))} / ${esc(size(u.size))} · ${esc(size(u.free))} ${t('frei')}</small></span>` : ''}
            ${d.error ? `<small class="nd__err">${esc(d.error)}</small>` : ''}
            <span class="rm__facts"><span class="f-dim">${esc(who(d))}</span></span></span>
          <span class="rm__acts">
            <button class="f-btn f-btn--sm" data-switch="${esc(d.name)}" data-on="${d.on && d.state !== 'failed' ? 0 : 1}" ${busy ? 'disabled' : ''}>${t(d.on && d.state !== 'failed' ? 'Trennen' : 'Verbinden')}</button>
            <button class="f-btn f-btn--sm" data-edit="${esc(d.name)}" ${busy ? 'disabled' : ''}>${t('Bearbeiten')}</button>
            <button class="f-btn f-btn--sm f-btn--ghost" data-drop="${esc(d.name)}" ${busy ? 'disabled' : ''}>${t('Vergessen')}</button></span></div>`;
      };

      const field = (name, label, value, { ph = '', hint = '', type = 'text', mono = true } = {}) =>
        `<label class="f-field"><span>${t(label)}</span><input class="f-input" type="${type}" name="${name}" value="${esc(value ?? '')}" placeholder="${esc(ph)}" autocomplete="${type === 'password' ? 'new-password' : 'off'}" ${mono ? 'translate="no"' : ''}>
          ${hint ? `<small>${hint}</small>` : ''}</label>`;

      const form = s => {
        const k = s.kind || 'smb', tools = data.tools || {};
        const remoteLabel = { smb: 'Freigabe', nfs: 'Export', iscsi: 'Ziel (IQN)' }[k];
        const remotePh = { smb: 'Fotos', nfs: '/srv/nfs/fotos', iscsi: 'iqn.2004-04.com.nas:fotos' }[k];
        const serverPh = { smb: 'nas.local', nfs: '192.168.1.20', iscsi: 'nas.local:3260' }[k];
        const canScan = tools[`${k}_scan`];
        const pwHint = s.old && s.has_password ? t('Leer lassen: das bisherige bleibt.') : '';
        return `<section class="f-group rm__sec" data-form>
          <span class="f-label grp__label">${t(s.old ? 'Netzlaufwerk bearbeiten' : 'Neues Netzlaufwerk')}</span>
          <div class="grp grp--form">
            <div class="f-field"><span>${t('Art')}</span>
              <div class="f-seg" role="radiogroup">${KINDS.map(([v, l]) =>
                `<input type="radio" name="kind" id="nd-${v}-${uid}" value="${v}" ${k === v ? 'checked' : ''}><label for="nd-${v}-${uid}">${l}</label>`).join('')}<span class="f-seg__thumb"></span></div>
              <small>${t({ smb: 'Windows-Freigaben, Samba, die meisten NAS.', nfs: 'Linux- und Unix-Server, NAS mit NFS.', iscsi: 'Eine ganze Platte übers Netz, von einem NAS oder SAN.' }[k])}</small>
              ${tools[k] === false ? `<small class="nd__err">${t('Dafür fehlen hier die Werkzeuge: sie kommen mit akari-server.')}</small>` : ''}</div>
            ${field('name', 'Name', s.name, { ph: t('Fotos'), hint: t('So heißt es hier, und der Ordner unter /mnt.') })}
            <div class="nd__pair">
              ${field('server', 'Server', s.server, { ph: serverPh })}
              ${k === 'smb' || k === 'iscsi' ? field('user', k === 'iscsi' ? 'CHAP-Benutzer' : 'Benutzer', s.user, { ph: t(k === 'iscsi' ? 'leer: ohne CHAP' : 'leer: als Gast') }) : ''}
            </div>
            ${k === 'smb' || k === 'iscsi' ? `<div class="nd__pair">
              ${field('password', k === 'iscsi' ? 'CHAP-Passwort' : 'Passwort', s.password || '', { type: 'password', hint: pwHint, ph: s.old && s.has_password ? '••••••••' : '' })}
              ${k === 'smb' ? field('domain', 'Domäne', s.domain, { ph: t('optional') }) : '<span></span>'}</div>` : ''}
            <div class="f-field"><span>${t(remoteLabel)}</span>
              <div class="nd__scan"><input class="f-input" name="remote" value="${esc(s.remote || '')}" placeholder="${esc(remotePh)}" autocomplete="off" translate="no">
                <button class="f-btn" data-scan ${canScan ? '' : 'disabled'} title="${esc(t('Den Server fragen, was er anbietet'))}"><svg><use href="#i-search"/></svg>${t('Suchen')}</button></div>
              ${found ? (found.error ? `<small class="nd__err">${esc(found.error)}</small>` : found.busy ? `<small>${t('Fragt den Server …')}</small>`
                : found.list.length ? `<div class="nd__found">${found.list.map(f => `<button class="f-chip" data-pick="${esc(f.remote)}" translate="no" title="${esc(f.note)}">${esc(f.remote)}</button>`).join('')}</div>`
                : `<small>${t('Der Server bietet nichts an, oder nicht für dieses Konto.')}</small>`) : ''}</div>
            ${k === 'iscsi' ? `<div class="nd__pair">
              ${field('lun', 'LUN', s.lun ?? 0, { type: 'number' })}
              ${field('part', 'Partition', s.part ?? 0, { type: 'number', hint: t('0: die ganze Platte') })}</div>` : ''}
            ${field('path', 'Ordner', s.path, { ph: `${data.root}/${t('Name')}`, hint: `${t('Leer lassen für')} ${esc(data.root)}/${t('Name')}. ${t('Ein leerer Ordner: was darin liegt, würde verdeckt.')}` })}
            ${k !== 'nfs' ? `<div class="nd__pair">
              <label class="f-field"><span>${t('Gehört')}</span><select class="f-input f-select" name="owner">
                <option value="">root</option>${(data.accounts || []).map(a => `<option value="${esc(a.name)}" ${s.owner === a.name ? 'selected' : ''} translate="no">${esc(a.name)}</option>`).join('')}</select>
                <small>${t(k === 'iscsi' ? 'Gilt beim Formatieren. Danach entscheidet das Dateisystem.' : 'Wem die Dateien hier gehören.')}</small></label>
              ${k === 'smb' ? `<label class="f-field"><span>${t('Version')}</span><select class="f-input f-select" name="version">
                ${VERSIONS.smb.map(v => `<option value="${v}" ${s.version === v ? 'selected' : ''}>${v || t('Automatisch')}</option>`).join('')}</select></label>` : '<span></span>'}</div>`
              : `<label class="f-field"><span>${t('Version')}</span><select class="f-input f-select" name="version">
                ${VERSIONS.nfs.map(v => `<option value="${v}" ${s.version === v ? 'selected' : ''}>${v || t('Automatisch')}</option>`).join('')}</select>
                <small>${t('Wer was darf, entscheidet der NFS-Server.')}</small></label>`}
            <div class="f-field"><span>${t('Rechte')}</span>
              <div class="sh__who">
                ${k !== 'nfs' ? `<label class="f-check"><input type="checkbox" name="shared" ${s.shared !== false ? 'checked' : ''}>${t('Alle Konten dürfen')}</label>` : ''}
                <label class="f-check"><input type="checkbox" name="read_only" ${s.read_only ? 'checked' : ''}>${t('Nur lesen')}</label>
                <label class="f-check"><input type="checkbox" name="on" ${s.on !== false ? 'checked' : ''}>${t('Gleich verbinden, und nach jedem Start')}</label>
                ${k === 'iscsi' ? `<label class="f-check"><input type="checkbox" name="format">${t('Leeres Laufwerk formatieren (ext4)')}</label>` : ''}
              </div></div>
            <details class="nd__more" ${s.options ? 'open' : ''}><summary>${t('Weitere Optionen')}</summary>
              ${field('options', 'Mount-Optionen', s.options, { ph: k === 'nfs' ? 'soft,timeo=100' : 'noatime', hint: t('Durch Komma getrennt, wie in der fstab.') })}</details>
            <div class="sh__foot"><button class="f-btn" data-cancel>${t('Abbrechen')}</button><button class="f-btn f-btn--primary" data-save>${t(s.on === false ? 'Speichern' : 'Speichern und verbinden')}</button></div>
          </div></section>`;
      };

      const draw = () => {
        if (!data || data.error) { win.body.innerHTML = `<div class="dk__empty"><p>${esc(data?.error || t('Akari antwortet nicht.'))}</p></div>`; return; }
        if (!data.installed && !data.drives.length) {
          win.body.innerHTML = `<div class="dk__empty"><p>${t('Die Werkzeuge für SMB, NFS und iSCSI fehlen. Sie kommen mit akari-server: sudo apt install akari-server')}</p></div>`;
          return;
        }
        const on = data.drives.filter(d => d.state === 'on').length;
        win.body.innerHTML = `
          <p class="page__lede f-dim">${t('Speicher anderer Rechner, hier als Ordner: Freigaben von Windows und NAS (SMB), NFS-Exporte und iSCSI-Platten. Sie kommen nach jedem Start wieder.')}</p>
          <section class="f-group rm__sec"><span class="f-label grp__label">${t('Laufwerke')} · ${data.drives.length}${data.drives.length ? ` · ${on} ${t('verbunden')}` : ''}</span>
            ${data.drives.length ? `<div class="grp rm__list">${data.drives.map(row).join('')}</div>` : `<p class="f-dim rm__none">${t('Noch keine.')}</p>`}
            ${edit ? '' : `<div><button class="f-btn f-btn--primary" data-new ${busy ? 'disabled' : ''}><svg><use href="#i-plus"/></svg>${t('Netzlaufwerk verbinden')}</button>
              <button class="f-btn f-btn--ghost" data-reload><svg><use href="#i-refresh"/></svg>${t('Neu laden')}</button></div>`}</section>
          ${edit ? form(edit) : ''}
          <p class="f-dim rm__none sh__where" translate="no">${esc(data.store)} → /etc/systemd/system/*.mount</p>`;
        if (edit) requestAnimationFrame(() => Facet.layout());     // the thumb of Art sits under the kind
        if (edit && !edit.focused) { edit.focused = true; $('[data-form] input[name="' + (edit.old ? 'server' : 'name') + '"]')?.focus(); }
      };

      // what the form holds now, so a redraw (another kind, results of Suchen) keeps it
      const read = () => {
        const f = $('[data-form]'); if (!f) return edit;
        const v = n => f.querySelector(`[name="${n}"]`);
        const out = { ...edit, kind: f.querySelector('[name="kind"]:checked')?.value || edit.kind || 'smb' };
        for (const n of ['name', 'server', 'remote', 'user', 'domain', 'path', 'options', 'version', 'owner']) if (v(n)) out[n] = v(n).value.trim();
        for (const n of ['lun', 'part']) if (v(n)) out[n] = parseInt(v(n).value, 10) || 0;
        for (const n of ['shared', 'read_only', 'on', 'format']) if (v(n)) out[n] = v(n).checked;
        if (v('password')) out.password = v('password').value;
        return out;
      };

      win.body.addEventListener('change', e => {
        if (e.target.name === 'kind') {
          edit = read(); found = null;
          if (edit.kind !== 'smb') edit.domain = '';
          if (!VERSIONS[edit.kind]?.includes(edit.version)) edit.version = '';
          draw();
        }
      });
      win.body.addEventListener('click', async e => {
        const b = e.target.closest('button'); if (!b) return;
        if (b.dataset.openApp) return Akari.open(b.dataset.openApp);
        if ('reload' in b.dataset) return load();
        if ('new' in b.dataset) { edit = { kind: 'smb', shared: true, on: true }; found = null; return draw(); }
        if ('cancel' in b.dataset) { edit = null; found = null; return draw(); }
        if (b.dataset.edit) { edit = { ...data.drives.find(d => d.name === b.dataset.edit) }; edit.old = edit.name; found = null; return draw(); }
        if (b.dataset.pick) { edit = read(); edit.remote = b.dataset.pick; if (!edit.name) edit.name = b.dataset.pick.split(/[/:]/).filter(Boolean).pop().replace(/[^A-Za-z0-9_.-]/g, '-').slice(0, 41); found = null; return draw(); }
        if ('scan' in b.dataset) {
          edit = read();
          if (!edit.server) { Facet.toast(t('Erst den Server eintragen.'), { tone: 'warn' }); return; }
          found = { busy: true }; draw();
          try {
            const r = await Akari.api('/api/drives/scan', { method: 'POST', quiet: true,
              json: { kind: edit.kind, server: edit.server, user: edit.kind === 'smb' ? edit.user || '' : '', password: edit.password || '', domain: edit.domain || '' } });
            found = { list: r.found };
          } catch (err) { found = { error: err.message }; }
          return draw();
        }
        if (b.dataset.switch) {
          const on = b.dataset.on === '1';
          if (!on) {
            const ok = await Akari.ask({ title: `${b.dataset.switch} ${t('trennen?')}`, text: t('Es bleibt in der Liste und lässt sich wieder verbinden. Nach einem Neustart bleibt es getrennt.'), ok: t('Trennen') });
            if (!ok) return;
          }
          busy = true; draw();
          try { await Akari.api(`/api/drives/${encodeURIComponent(b.dataset.switch)}/switch`, { method: 'POST', json: { on } }); } catch {}
          busy = false; return load();
        }
        if (b.dataset.drop) {
          const ok = await Akari.ask({ title: `${b.dataset.drop} ${t('vergessen?')}`, text: t('Es wird getrennt und nicht mehr verbunden. Was auf dem Server liegt, bleibt dort.'), ok: t('Vergessen'), danger: true });
          if (!ok) return;
          busy = true; draw();
          try { await Akari.api(`/api/drives/${encodeURIComponent(b.dataset.drop)}`, { method: 'DELETE' }); } catch {}
          busy = false; return load();
        }
        if ('save' in b.dataset) {
          const s = read();
          if (s.format) {
            const ok = await Akari.ask({ title: t('Laufwerk formatieren?'), text: t('Akari formatiert es nur, wenn nichts darauf ist: kein Dateisystem, keine Partitionen. Sonst bricht es ab.'), ok: t('Formatieren'), danger: true });
            if (!ok) return;
          }
          const body = { name: s.name || '', kind: s.kind, server: s.server || '', remote: s.remote || '', path: s.path || '', user: s.user || '', domain: s.domain || '',
            version: s.version || '', owner: s.owner || '', shared: s.kind === 'nfs' ? true : !!s.shared, read_only: !!s.read_only, on: !!s.on,
            lun: s.lun || 0, part: s.part || 0, options: s.options || '', format: !!s.format, old_name: s.old || null,
            password: s.password ? s.password : (s.old ? null : '') };
          b.disabled = true; b.textContent = t(s.on ? 'Verbindet …' : 'Speichert …');
          try { await Akari.api('/api/drives', { method: 'PUT', json: body }); edit = null; found = null; Facet.toast(t(s.on ? 'Verbunden.' : 'Gespeichert.'), { tone: 'ok' }); }
          catch { edit = s; draw(); return; }
          return load();
        }
      });

      load();
      return { reload: load };
  };
})();
