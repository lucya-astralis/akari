/* AKARI: before the first picture. Loaded blocking in <head> of both pages.

   The look a person chose (theme, accent, Nova's side, cursors) is known on
   the server only after the page has drawn. Until then Nova would show Facet's
   violet and then glide into the real colour, on the login screen and again on
   every reload. So the last look this browser saw (localStorage, written by the
   desktop) goes onto <html> now, and while the page starts nothing glides
   (.is-booting). AkariBoot.done() ends that once the real look is applied.

   On the desktop akarid puts this desktop's own prefs into the page
   (#akari-prefs, gateway.py): then they go onto <html> instead, the same
   flags akari.js apply() sets, and the first picture is already the
   account's own, whoever used this browser before. */
(() => {
  const root = document.documentElement;
  root.classList.add('is-booting');
  let own = null;
  try { const el = document.getElementById('akari-prefs'); if (el) own = JSON.parse(el.textContent); } catch {}
  if (own && typeof own === 'object') {
    try {
      const flag = (name, on, v = '') => on ? root.setAttribute(name, v) : root.removeAttribute(name);
      const theme = own.theme || 'light';           // a new account starts light (akari.js DEFAULTS)
      if (theme === 'system') delete root.dataset.theme; else root.dataset.theme = theme;
      try { localStorage.setItem('facet-theme', theme); } catch {}
      if (own.tint) root.dataset.tint = own.tint;
      if (own.tint === 'custom' && Number.isFinite(+own.tintH)) root.style.setProperty('--akari-h', +own.tintH);
      const side = own.nova || (own.mirror ? 'right' : 'both');
      flag('data-mirror', side === 'right');
      flag('data-nova', side === 'both', 'both');
      flag('data-wallpaper', own.wallpaper === false, 'off');
      flag('data-nova-logo', ['akari', 'lucya'].includes(own.novaLogo ?? 'akari'), own.novaLogo ?? 'akari');
      flag('data-motion', !!own.motion, 'reduced');
      flag('data-cursors', own.cursors === false, 'off');
      root.classList.toggle('fx-lite', !!own.lite);
      root.dataset.dock = own.dock || 'm';
      root.dataset.bar = own.bar === 'top' ? 'top' : 'bottom';
      root.dataset.barAlign = ['left', 'right', 'split'].includes(own.barAlign) ? own.barAlign : 'center';
      flag('data-autohide', !!own.autohide);
    } catch {}
  } else try {
    const theme = localStorage.getItem('facet-theme');
    // nothing chosen in this browser yet: light, as a new account starts (akari.js DEFAULTS)
    if (theme === 'light' || theme === 'dark') root.dataset.theme = theme;
    else if (!theme) root.dataset.theme = 'light';
    const p = JSON.parse(localStorage.getItem('akari-prefs-last') || '{}');
    if (p.tint) root.dataset.tint = p.tint;
    if (p.tint === 'custom' && Number.isFinite(+p.tintH)) root.style.setProperty('--akari-h', +p.tintH);
    const side = p.nova || (p.mirror ? 'right' : 'both');   // a new account: Nova from both sides
    if (side === 'right') root.setAttribute('data-mirror', '');
    if (side === 'both') root.setAttribute('data-nova', 'both');
    if (p.cursors === false) root.setAttribute('data-cursors', 'off');
  } catch {}
  let ended = false;
  const done = () => {
    if (ended) return;
    ended = true;
    requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove('is-booting')));
  };
  setTimeout(done, 5000);           // never stuck, whatever happens while starting
  window.AkariBoot = { done };
})();
