/* VPN: into one's own network from anywhere (the role vpn, WireGuard: vpn.py).
   A page of Einstellungen (settings.js mounts AkariViews.vpn into it); without
   the role it is one switch that adds it, as Dateifreigabe does.

   On top what devices need to reach the machine (the address from outside,
   the port, the DNS server), then the devices: who is connected now, when
   last, how much went through. A new device gets its QR code and its file
   once, here and nowhere else: Akari keeps only its public key. */
(() => {
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const t = s => Akari.t(s);
  const $ = (q, el) => el.querySelector(q);

  const bytes = n => {
    if (!n) return '0 B';
    const u = ['B', 'KB', 'MB', 'GB', 'TB'], i = Math.min(u.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
    return `${(n / 1024 ** i).toLocaleString(Akari.locale(), { maximumFractionDigits: i ? 1 : 0 })} ${u[i]}`;
  };
  const ago = s => {
    if (!s) return t('noch nie verbunden');
    const d = Math.max(0, Date.now() / 1000 - s);
    if (d < 120) return t('gerade eben');
    const rel = new Intl.RelativeTimeFormat(Akari.locale(), { numeric: 'auto' });
    if (d < 3600) return rel.format(-Math.round(d / 60), 'minute');
    if (d < 86400) return rel.format(-Math.round(d / 3600), 'hour');
    return new Date(s * 1000).toLocaleDateString(Akari.locale());
  };

  // the app only leads to the page, so the Server-Manager's "Öffnen" of the VPN lands on it
  Akari.register('vpn', { title: 'VPN', icon: 'i-shield', art: 'settings', order: 74, dock: false, launch: false,
    redirect: () => Akari.open('settings', { page: 'vpn' }) });

  (window.AkariViews ||= {}).vpn = root => {
    root.classList.add('rm', 'rm--embed', 'sh', 'vpn');
    let data = null, role = null, timer = 0, adding = false, fresh = null;     // fresh: the device just made, with its QR code

    const load = async () => {
      clearTimeout(timer);
      if (!root.isConnected && data) return;
      try { data = await Akari.api('/api/vpn', { quiet: true }); } catch (e) { data = { error: e.message }; }
      role = null;
      if (data && !data.error && !data.installed) {
        try { const r = await Akari.api('/api/roles', { quiet: true }); role = { ...r.roles.find(x => x.id === 'vpn'), apt: r.apt || {} }; } catch {}
        if (role && (role.state === 'adding' || String(role.apt.running || '').startsWith('role:vpn'))) timer = setTimeout(load, 2000);
      } else if (data?.installed && data.peers.length) timer = setTimeout(load, 15000);     // who is connected changes
      draw();
    };

    const off = () => {
      const apt = role?.apt || {}, busy = role?.state === 'adding' || String(apt.running || '').startsWith('role:vpn');
      const failed = !busy && apt.last && !apt.last.ok && String(apt.last.job).startsWith('role:vpn');
      return `<p class="page__lede f-dim">${t('Von unterwegs ins eigene Netz: Handy und Laptop verbinden sich mit WireGuard, als wären sie zu Hause.')}</p>
        <div class="grp">
          <div class="opt"><span class="opt__txt"><b>VPN</b>
            <small>${t(busy ? 'Wird eingerichtet … apt installiert WireGuard. Du kannst das Fenster schließen, es läuft weiter.' : 'Aus. Einschalten fügt die Rolle VPN hinzu: WireGuard, und qrencode für die QR-Codes.')}</small></span>
            ${busy ? `<span class="f-badge f-badge--warn">${t('wird hinzugefügt …')}</span>` : `<button class="f-btn f-btn--primary" data-enable ${role ? '' : 'disabled'}>${t('Einschalten')}</button>`}</div>
          ${busy || failed ? `<div class="opt opt--stack"><span class="opt__txt"><b>${t(failed ? 'Das hat nicht geklappt.' : 'apt arbeitet')}</b></span>
            <pre class="up__log">${esc((apt.log || []).slice(-12).join('\n'))}</pre></div>` : ''}
        </div>`;
    };

    const row = p => `<div class="rm__role">
        <svg class="rm__art"><use href="#i-shield"/></svg>
        <span class="rm__txt"><b translate="no">${esc(p.name)}</b>
          <small>${p.online ? `<span class="f-badge f-badge--ok">${t('verbunden')}</span> ` : ''}${esc(ago(p.handshake))}${p.endpoint ? ` · <span translate="no">${esc(p.endpoint.replace(/:\d+$/, ''))}</span>` : ''}</small>
          <span class="rm__facts"><span class="f-kbd" translate="no">${esc(p.address.replace('/32', ''))}</span>
            <span class="f-dim">${t(p.route === 'all' ? 'alles über diesen Rechner' : 'nur ins Heimnetz')} · ↓ ${bytes(p.tx)} ↑ ${bytes(p.rx)}</span></span></span>
        <span class="rm__acts"><button class="f-btn f-btn--sm f-btn--ghost" data-drop="${esc(p.name)}">${t('Entfernen')}</button></span></div>`;

    const freshBox = () => `<section class="f-group rm__sec" data-fresh>
        <span class="f-label grp__label">${t('Neues Gerät')}: <span translate="no">${esc(fresh.peer.name)}</span></span>
        <div class="grp grp--form vpn__fresh">
          ${fresh.qr ? `<img class="vpn__qr" alt="${t('QR-Code für die WireGuard-App')}" src="data:image/svg+xml;base64,${btoa(fresh.qr)}">` : ''}
          <div class="vpn__how">
            <p><b>${t('In der WireGuard-App: Tunnel hinzufügen → QR-Code scannen.')}</b></p>
            <p class="f-dim">${t('Auf einem Computer: die Datei laden und in WireGuard importieren.')}</p>
            ${fresh.endpoint_missing ? `<p class="f-dim">${t('Die Adresse von außen fehlt noch: das Gerät nimmt die Adresse im Heimnetz und verbindet sich nur von dort. Oben eintragen und das Gerät neu hinzufügen.')}</p>` : ''}
            <p class="f-dim">${t('Den Schlüssel des Geräts behält Akari nicht: QR-Code und Datei gibt es nur jetzt.')}</p>
            <div class="sh__foot"><button class="f-btn" data-conf>${t('Datei laden')}</button><button class="f-btn f-btn--primary" data-done>${t('Fertig')}</button></div>
          </div>
        </div></section>`;

    const addForm = () => `<section class="f-group rm__sec" data-form>
        <span class="f-label grp__label">${t('Gerät hinzufügen')}</span>
        <div class="grp grp--form">
          <label class="f-field"><span>${t('Name')}</span><input class="f-input" name="name" placeholder="${t('Handy')}" autocomplete="off" translate="no">
            <small>${t('Damit du es in der Liste wiedererkennst.')}</small></label>
          <div class="f-field"><span>${t('Was über das VPN geht')}</span>
            <div class="sh__who">
              <label class="f-check"><input type="radio" name="route" value="lan" checked>${t('Nur das Heimnetz')}</label>
              <label class="f-check"><input type="radio" name="route" value="all">${t('Alles, auch das Internet')}</label>
            </div>
            <small>${t('Alles: unterwegs im fremden WLAN geht der ganze Verkehr verschlüsselt über diesen Rechner.')}</small></div>
          <div class="sh__foot"><button class="f-btn" data-cancel>${t('Abbrechen')}</button><button class="f-btn f-btn--primary" data-add>${t('Hinzufügen')}</button></div>
        </div></section>`;

    const draw = () => {
      if (!data || data.error) { root.innerHTML = `<div class="dk__empty"><p>${esc(data?.error || t('Akari antwortet nicht.'))}</p></div>`; return; }
      if (!data.installed) { root.innerHTML = off(); return; }
      const on = data.peers.filter(p => p.online).length;
      root.innerHTML = `
        <p class="page__lede f-dim">${t('Geräte, die sich von unterwegs mit diesem Rechner verbinden. Jedes hat seinen eigenen Schlüssel.')}</p>
        <section class="f-group rm__sec"><span class="f-label grp__label">${t('Erreichbar unter')}</span>
          <div class="grp grp--form" data-settings>
            <label class="f-field"><span>${t('Adresse von außen')}</span><input class="f-input" name="endpoint" value="${esc(data.endpoint)}" placeholder="${esc(data.suggest_endpoint || 'heim.example.org')}" spellcheck="false" translate="no">
              <small>${t('Der Name oder die öffentliche IP deines Anschlusses. Im Router: UDP-Port weiterleiten an diesen Rechner.')}</small></label>
            <label class="f-field"><span>${t('Port')}</span><input class="f-input" name="port" type="number" min="1024" max="65535" value="${esc(data.port)}">
              <small>UDP · ${t('die Firewall öffnet ihn selbst')}</small></label>
            <label class="f-field"><span>${t('DNS-Server')}</span><input class="f-input" name="dns" value="${esc(data.dns)}" placeholder="${t('wie das Gerät sonst auch')}" spellcheck="false" translate="no">
              <small>${t('Zum Beispiel der Router, damit Namen im Heimnetz gehen.')}</small></label>
            <label class="f-field"><span>${t('Netz des VPN')}</span><input class="f-input" name="subnet" value="${esc(data.subnet)}" ${data.peers.length ? 'disabled' : ''} translate="no">
              <small>${t(data.peers.length ? 'Ändert sich nur, solange kein Gerät eingetragen ist.' : 'Darf kein Netz sein, das es hier schon gibt.')}</small></label>
            <div class="sh__foot"><button class="f-btn f-btn--primary" data-save>${t('Sichern')}</button></div>
          </div></section>
        ${fresh ? freshBox() : ''}
        <section class="f-group rm__sec"><span class="f-label grp__label">${t('Geräte')} · ${data.peers.length}${on ? ` · ${on} ${t('verbunden')}` : ''}</span>
          ${data.peers.length ? `<div class="grp rm__list">${data.peers.map(row).join('')}</div>` : `<p class="f-dim rm__none">${t('Noch keins.')}</p>`}
          ${adding || fresh ? '' : `<div><button class="f-btn f-btn--primary" data-new><svg><use href="#i-plus"/></svg>${t('Gerät hinzufügen')}</button></div>`}</section>
        ${adding ? addForm() : ''}
        <p class="f-dim rm__none">${t('Heimnetz')}: <span translate="no">${esc(data.lans.join(', ') || '–')}</span> · ${t('Ausschalten heißt die Rolle VPN entfernen:')} <button class="f-btn f-btn--sm f-btn--ghost" data-open-app="roles">${t('Server-Manager')}</button></p>
        <p class="f-dim rm__none sh__where" translate="no">${esc(data.store)} → ${esc(data.conf)}</p>`;
      if (adding) $('[data-form] input[name="name"]', root)?.focus();
    };

    root.addEventListener('click', async e => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.openApp) return Akari.open(b.dataset.openApp);
      if ('enable' in b.dataset) {
        const ok = await Akari.ask({ title: t('VPN einschalten?'), text: `${t('apt installiert')}: ${(role.packages || []).join(', ')}.`, ok: t('Einschalten') });
        if (!ok) return;
        b.disabled = true;
        try { await Akari.api('/api/roles/vpn', { method: 'POST', json: { action: 'add' } }); } catch {}
        return load();
      }
      if ('save' in b.dataset) {
        const f = $('[data-settings]', root), v = n => $(`[name="${n}"]`, f).value.trim();
        b.disabled = true;
        try { data = await Akari.api('/api/vpn', { method: 'PUT', json: { endpoint: v('endpoint'), port: +v('port') || null, dns: v('dns'), subnet: v('subnet') || null } }); } catch { b.disabled = false; return; }
        return draw();
      }
      if ('new' in b.dataset) { adding = true; return draw(); }
      if ('cancel' in b.dataset) { adding = false; return draw(); }
      if ('add' in b.dataset) {
        const f = $('[data-form]', root);
        b.disabled = true;
        try {
          fresh = await Akari.api('/api/vpn/peers', { method: 'POST', json: { name: $('[name="name"]', f).value.trim(), route: $('[name="route"]:checked', f).value } });
          adding = false;
        } catch { b.disabled = false; return; }
        return load();
      }
      if ('conf' in b.dataset && fresh) {
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([fresh.conf], { type: 'text/plain' }));
        a.download = `${(fresh.peer.name.replace(/[^A-Za-z0-9_.-]+/g, '-') || 'akari')}.conf`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
        return;
      }
      if ('done' in b.dataset) { fresh = null; return draw(); }        // the key goes with it
      if (b.dataset.drop) {
        const ok = await Akari.ask({ title: `${b.dataset.drop} ${t('entfernen?')}`, text: t('Das Gerät kommt danach nicht mehr ins VPN. Wieder hinzufügen gibt ihm einen neuen Schlüssel.'), ok: t('Entfernen'), danger: true });
        if (!ok) return;
        try { await Akari.api(`/api/vpn/peers/${encodeURIComponent(b.dataset.drop)}`, { method: 'DELETE' }); } catch {}
        return load();
      }
    });

    load();
    return { reload: () => { fresh = null; return load(); } };
  };
})();
