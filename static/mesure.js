/* Mesure d'audience, avec consentement. Un seul choix (cookie « mhm-mesure », 6 mois) vaut pour tout :
   - les statistiques internes du site (/api/p, /api/la, étapes du créateur, source d'une commande) : « oui » ou « oui-pub » ;
   - les outils externes, seulement s'ils sont réglés dans Railway (GA4_ID, META_PIXEL_ID, GOOGLE_ADS_ID + GOOGLE_ADS_ACHAT) : « oui-pub ».
   Avant le choix et après un refus : aucun identifiant, aucun envoi. Le serveur relit le cookie et n'enregistre rien sans accord
   (suivi.accord). Événements externes : voir window.mesure(…). */
(function () {
  const CLE = 'mhm-mesure', ANCIEN = 'mhm-consentement', DUREE = 180 * 86400;
  let cfg = null, actif = false, file = [], pret = false;
  const LS = { get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } }, set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} }, del(k) { try { localStorage.removeItem(k); } catch (_) {} } };
  const cookie = () => (document.cookie.match(/(?:^|; )mhm-mesure=(non|oui-pub|oui)(?:;|$)/) || [])[1] || null;
  function ecrire(v, le) {
    le = le || Math.floor(Date.now() / 1000);
    LS.set(CLE, v + '|' + le); LS.del(ANCIEN);
    document.cookie = CLE + '=' + v + '; path=/; max-age=' + Math.max(0, le + DUREE - Math.floor(Date.now() / 1000)) + '; SameSite=Lax' + (location.protocol === 'https:' ? '; Secure' : '');
    if (v === 'non') LS.del('mhm-v');
  }
  /* choix enregistré : 'oui', 'oui-pub', 'non' ou null ; en cas de désaccord entre les deux copies, le refus l'emporte */
  function lire() {
    const m = /^(non|oui-pub|oui)\|(\d+)$/.exec(LS.get(CLE) || ''), c = cookie();
    const l = m && +m[2] + DUREE > Date.now() / 1000 ? m[1] : null;
    if (c === 'non' || l === 'non') return 'non';
    return c || l;
  }
  const accord = () => /^oui/.test(lire() || '');
  window.mesureOk = accord;
  /* au chargement : refus de l'ancien bandeau repris tel quel (un ancien accord ne portait que sur la publicité : on redemande) */
  if (!lire() && LS.get(ANCIEN) === 'non') ecrire('non');
  else if (lire() && lire() !== cookie()) ecrire(lire(), +((LS.get(CLE) || '').split('|')[1]) || 0);
  if (!accord()) LS.del('mhm-v');
  const script = src => { const s = document.createElement('script'); s.async = true; s.src = src; document.head.appendChild(s); };

  function charger() {
    if (actif || !cfg) return; actif = true;
    if (cfg.ga4 || cfg.gads) {
      script('https://www.googletagmanager.com/gtag/js?id=' + encodeURIComponent(cfg.ga4 || cfg.gads));
      window.dataLayer = window.dataLayer || []; window.gtag = function () { dataLayer.push(arguments); };
      gtag('js', new Date());
      if (cfg.ga4) gtag('config', cfg.ga4, { anonymize_ip: true });
      if (cfg.gads) gtag('config', cfg.gads);
    }
    if (cfg.meta) {
      !function (f, b, e, v, n, t, s) { if (f.fbq) return; n = f.fbq = function () { n.callMethod ? n.callMethod.apply(n, arguments) : n.queue.push(arguments); };
        if (!f._fbq) f._fbq = n; n.push = n; n.loaded = !0; n.version = '2.0'; n.queue = []; t = b.createElement(e); t.async = !0; t.src = v;
        s = b.getElementsByTagName(e)[0]; s.parentNode.insertBefore(t, s); }(window, document, 'script', 'https://connect.facebook.net/en_US/fbevents.js');
      fbq('init', cfg.meta); fbq('track', 'PageView');
    }
    file.forEach(([n, p]) => envoyer(n, p)); file = [];
  }
  const META = { voir_produit: 'ViewContent', creation_commencee: 'CustomizeProduct', ajout_produit: 'AddToCart', paiement_commence: 'InitiateCheckout', achat: 'Purchase' };
  const GA = { voir_produit: 'view_item', ajout_produit: 'add_to_cart', paiement_commence: 'begin_checkout', achat: 'purchase' };
  function envoyer(nom, p) {
    p = p || {};
    if (window.gtag && cfg.ga4) gtag('event', GA[nom] || nom, Object.assign({ currency: 'EUR' }, p));
    if (window.fbq && cfg.meta) fbq(META[nom] ? 'track' : 'trackCustom', META[nom] || nom, p.value != null ? { value: p.value, currency: 'EUR' } : {});
    if (nom === 'achat' && window.gtag && cfg.gads && cfg.gads_achat) gtag('event', 'conversion', { send_to: cfg.gads + '/' + cfg.gads_achat, value: p.value, currency: 'EUR', transaction_id: p.transaction_id });
  }
  /* window.mesure('achat', { value: 149.4, transaction_id: 'abc' }) — rien avant l'accord, même mis de côté */
  window.mesure = function (nom, p) { if (lire() !== 'oui-pub') return; if (!pret) { file.push([nom, p]); return; } if (cfg && actif) envoyer(nom, p); };

  function arreter() {                                             // retrait de l'accord alors qu'un outil externe est déjà chargé
    file = []; if (!actif) return; actif = false;
    if (cfg.ga4) window['ga-disable-' + cfg.ga4] = true;
    if (window.gtag) gtag('consent', 'update', { analytics_storage: 'denied', ad_storage: 'denied', ad_user_data: 'denied', ad_personalization: 'denied' });
    if (window.fbq) fbq('consent', 'revoke');
  }
  function reprendre() {                                           // nouvel accord dans la même page
    if (cfg && cfg.ga4) window['ga-disable-' + cfg.ga4] = false;
    if (cfg && window.gtag) gtag('consent', 'update', { analytics_storage: 'granted', ad_storage: 'granted', ad_user_data: 'granted', ad_personalization: 'granted' });
    if (cfg && window.fbq) { fbq('consent', 'grant'); actif = true; }
    if (cfg && window.gtag) actif = true;
    if (cfg && !actif) charger();
  }
  function choisir(v) {
    const avant = accord();
    ecrire(v);
    if (v === 'oui-pub') reprendre(); else arreter();
    if (!avant && accord()) { parcours('visite'); vivant(); }
  }

  function bandeau(demande) {
    if (document.getElementById('mhm-cookies')) return;
    const d = document.createElement('div'); d.id = 'mhm-cookies'; d.setAttribute('role', 'dialog'); d.setAttribute('aria-label', "Mesure d'audience : votre choix");
    const c = lire(), etat = demande && c ? ' <b>Choix actuel : ' + (c === 'non' ? 'refusé' : 'accepté') + '.</b>' : '';
    d.innerHTML = '<p>' + (cfg ? "Acceptez-vous que nous mesurions les visites du site et l'efficacité de nos publicités ?" : 'Acceptez-vous que nous mesurions les visites du site, pour l\'améliorer ?') +
      ' Refuser ne change rien à votre création ni à votre commande.' + etat + ' <a href="/confidentialite#cookies">En savoir plus</a></p>' +
      '<div><button type="button" data-c="non">Refuser</button><button type="button" data-c="oui">Accepter</button></div>';
    d.style.cssText = 'position:fixed;left:12px;right:12px;bottom:12px;z-index:99;max-width:620px;margin:0 auto;background:#1F2557;color:#fff;border-radius:16px;padding:12px 14px;box-shadow:0 18px 40px rgba(0,0,0,.3);font:500 14px/1.4 Nunito,system-ui,sans-serif;display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;text-align:left;box-sizing:border-box';
    d.querySelector('p').style.cssText = 'margin:0;flex:1 1 300px;color:#fff;font:inherit'; d.querySelector('a').style.color = '#FFC94A';
    d.lastChild.style.cssText = 'display:flex;gap:8px;flex:1 1 200px';
    /* au-dessus des barres de boutons fixées en bas de l'écran, pour ne jamais cacher « Continuer » */
    const barres = ['actions', 'barreCta'].map(x => document.getElementById(x)).filter(Boolean), marge = document.body.style.paddingBottom;
    const placer = () => {
      const h = Math.max(0, ...barres.map(b => b.offsetHeight && (b.id !== 'barreCta' || b.classList.contains('on')) ? b.offsetHeight : 0));
      d.style.bottom = h + 12 + 'px'; document.body.style.paddingBottom = d.offsetHeight + 24 + 'px';
    };
    const ro = window.ResizeObserver ? new ResizeObserver(placer) : null;
    const fermer = () => { d.remove(); if (ro) ro.disconnect(); removeEventListener('scroll', placer); removeEventListener('resize', placer); document.body.style.paddingBottom = marge; };
    d.querySelectorAll('button').forEach(b => { b.style.cssText = 'flex:1;border:0;border-radius:999px;min-height:44px;padding:9px 16px;font:800 15px Nunito,system-ui,sans-serif;cursor:pointer;background:#FFC94A;color:#1F2557';
      b.onclick = () => { fermer(); choisir(b.dataset.c === 'non' ? 'non' : cfg ? 'oui-pub' : 'oui'); }; });
    document.body.appendChild(d); placer();
    addEventListener('scroll', placer, { passive: true }); addEventListener('resize', placer); if (ro) barres.concat(d).forEach(b => ro.observe(b));
    if (demande) d.querySelector('button').focus();
  }
  window.mesureChoix = () => bandeau(true);

  /* statistiques internes (identifiant aléatoire créé seulement après accord, voir /confidentialite) */
  window.parcoursId = function () {
    if (!accord()) return '';
    try { let v = localStorage.getItem('mhm-v'); if (!/^[a-f0-9]{24}$/.test(v || '')) { v = Array.from(crypto.getRandomValues(new Uint8Array(12)), b => b.toString(16).padStart(2, '0')).join(''); localStorage.setItem('mhm-v', v); } return v; } catch (_) { return ''; }
  };
  window.parcours = function (e) {
    try { const v = parcoursId(); if (!v) return; const body = JSON.stringify({ v, e, r: document.referrer, u: location.search });
      if (!(navigator.sendBeacon && navigator.sendBeacon('/api/p', new Blob([body], { type: 'application/json' })))) fetch('/api/p', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body, keepalive: true }); } catch (_) {}
  };
  if (!/^\/creer/.test(location.pathname)) parcours('visite');      // le configurateur envoie ses propres étapes
  /* « en ligne maintenant » (admin) : un signe de vie toutes les 45 s tant que l'onglet est visible */
  const vivant = () => { try { if (document.hidden) return; const v = parcoursId(); if (!v) return;
    fetch('/api/la', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ v, p: location.pathname + location.search.slice(0, 30), t: window.mhmTab || '' }), keepalive: true }).catch(() => {}); } catch (_) {} };
  if (!/^\/admin/.test(location.pathname)) { vivant(); setInterval(vivant, 45000); document.addEventListener('visibilitychange', vivant); }

  const proposer = () => { if (!lire() || (cfg && lire() === 'oui')) { if (document.body) bandeau(); else addEventListener('DOMContentLoaded', () => bandeau()); } };
  fetch('/api/mesure').then(r => r.json()).catch(() => null).then(c => {
    pret = true; cfg = c && (c.ga4 || c.meta || c.gads) ? c : null;
    if (cfg && lire() === 'oui-pub') charger(); else file = [];
    proposer();
  });
})();
