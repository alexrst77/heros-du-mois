/* Housses de porte (démo privée) : prénom en calque sur le décor.
   - Le calque est placé dans les coordonnées de l'IMAGE (object-fit: cover), donc il suit le décor quand le cadre le recadre.
   - Le prénom n'est envoyé qu'au moment de commander (il faut l'imprimer) ; jamais dans l'URL ni les statistiques. */
(function () {
  const H = window.HOUSSE || {};
  const $ = id => document.getElementById(id);
  const cadre = $('cadre'), img = $('decor'), calque = $('calque'), champ = $('nom');

  // Zone : tableau [x,y,l,h] ou objet {x,y,largeur,hauteur} ; null si absente ou invalide (le serveur l'a déjà normalisée).
  function zone(z) {
    let v = null;
    if (Array.isArray(z) && z.length === 4) v = z.map(Number);
    else if (z && typeof z === 'object') v = [z.x, z.y, z.largeur ?? z.width ?? z.l, z.hauteur ?? z.height ?? z.h].map(Number);
    if (!v || v.some(n => !isFinite(n)) || v[2] <= 0 || v[3] <= 0 || v[0] < 0 || v[1] < 0 || v[0] + v[2] > 1.001 || v[1] + v[3] > 1.001) return null;
    return v;
  }
  const Z = zone(H.zone);
  const CONSEIL = H.couleur_prenom || '#FFFFFF';
  const COULEURS = [['conseil', 'Conseillée', CONSEIL], ['blanc', 'Blanc', '#FFFFFF'], ['nuit', 'Bleu nuit', '#1F2557'], ['or', 'Or', '#F2C14E']];
  let couleur = CONSEIL;
  const CADRAGES = [['2/5', '2:5'], ['80/200', 'Essai 80 × 200'], ['73/204', 'Essai 73 × 204'], ['83/204', 'Essai 83 × 204']];

  if (!Z) {                                         // pas de zone exploitable : décor seul, personnalisation désactivée
    $('perso').hidden = true; $('indispo').hidden = false; calque.hidden = true;
  }

  // Couleurs
  $('couleurs').innerHTML = COULEURS.map(([k, n, c], i) =>
    `<button type="button" class="puce" data-c="${c}" aria-pressed="${i === 0}"><span class="pastille" style="background:${c}"></span>${n}</button>`).join('');
  $('couleurs').onclick = e => { const b = e.target.closest('[data-c]'); if (!b) return;
    couleur = b.dataset.c; $('couleurs').querySelectorAll('[data-c]').forEach(x => x.setAttribute('aria-pressed', x === b)); placer(); };

  // Cadrages d'essai (repères de maquette)
  $('cadrages').innerHTML = CADRAGES.map(([r, n], i) => `<button type="button" class="puce" data-r="${r}" aria-pressed="${i === 0}">${n}</button>`).join('');
  $('cadrages').onclick = e => { const b = e.target.closest('[data-r]'); if (!b) return;
    cadre.style.aspectRatio = b.dataset.r.replace('/', ' / ');
    $('cadrages').querySelectorAll('[data-r]').forEach(x => x.setAttribute('aria-pressed', x === b)); placer(); };

  // Prénom composé plus tôt DANS CETTE SESSION (créateur de livre ou de cahier) : proposé, jamais appliqué tout seul
  let memo = ''; try { memo = (sessionStorage.getItem('mhm_prenom_session') || '').trim().slice(0, 20); } catch (_) {}
  const rep = $('reprendre');
  if (memo && Z) { rep.hidden = false; rep.textContent = `Utiliser son prénom (${memo})`; rep.onclick = () => { champ.value = memo; placer(); champ.focus(); }; }
  $('sans').onclick = () => { champ.value = ''; placer(); };
  if (champ) champ.addEventListener('input', placer);

  // Retour au parcours : si le visiteur vient d'un créateur, on lui propose d'y revenir
  try { const r = sessionStorage.getItem('mhm_retour'); if (r && r.startsWith('/creer')) { const a = $('retour'); a.href = r; a.textContent = 'Revenir à ma création'; } } catch (_) {}

  function placer() {
    if (!Z || !img.naturalWidth) { calque.textContent = ''; $('etat').textContent = Z ? '' : ''; return; }
    const cw = cadre.clientWidth, ch = cadre.clientHeight, iw = img.naturalWidth, ih = img.naturalHeight;
    const s = Math.max(cw / iw, ch / ih), dw = iw * s, dh = ih * s, ox = (cw - dw) / 2, oy = (ch - dh) / 2;   // object-fit: cover, centré
    const x = ox + Z[0] * dw, y = oy + Z[1] * dh, w = Z[2] * dw, h = Z[3] * dh;
    Object.assign(calque.style, { left: x + 'px', top: y + 'px', width: w + 'px', height: h + 'px', color: couleur,
      textShadow: couleur.toUpperCase() === '#FFFFFF' || couleur.toUpperCase() === '#F2C14E' ? '0 1px 3px rgba(0,0,0,.55), 0 0 10px rgba(0,0,0,.35)' : '0 1px 2px rgba(255,255,255,.7)' });
    const t = (champ.value || '').replace(/\s+/g, ' ').trim();
    calque.innerHTML = ''; const sp = document.createElement('span'); sp.textContent = t; calque.appendChild(sp);
    let f = Math.max(8, h * 0.78); calque.style.fontSize = f + 'px';            // réduction tant que le prénom dépasse la zone
    while (t && sp.getBoundingClientRect().width > w * 0.94 && f > 8) { f -= 1; calque.style.fontSize = f + 'px'; }
    const coupe = x < -0.5 || y < -0.5 || x + w > cw + 0.5 || y + h > ch + 0.5;
    $('etat').textContent = !t ? 'Décor sans texte.' : coupe ? 'Attention : avec ce cadrage, la zone du prénom sort en partie du cadre.' : '';
    cadre.dataset.zone = [x, y, w, h].map(v => v.toFixed(1)).join(',');     // utilisé par les tests
  }
  /* ---------- commande : total calculé par le serveur, paiement bloqué tant qu'il n'est pas à jour ---------- */
  const couleurCle = () => { const b = $('couleurs').querySelector('[aria-pressed=true]'); const i = b ? [...$('couleurs').children].indexOf(b) : 0; return COULEURS[i] ? COULEURS[i][0] : 'conseil'; };
  const eu = c => (c / 100).toFixed(2).replace('.', ',') + ' €';
  const esc = t => String(t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  let nDevis = 0, devisOk = false;
  async function devis() {
    const z = $('devis'), b = $('payer'); if (!z) return;
    const n = ++nDevis; devisOk = false; b.disabled = true; b.textContent = 'Calcul du total…';
    try {
      const r = await fetch('/api/housses/devis', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pays: $('a_p').value, code_promo: $('promo').value.trim() }) });
      const q = await r.json(); if (n !== nDevis) return;
      if (!r.ok) throw new Error(q.erreur || 'Total indisponible');
      const tape = $('promo').value.trim();
      z.innerHTML = q.lignes.map(l => `<div><span>${esc(l.nom)}</span><span>${l.montant < 0 ? '− ' + eu(-l.montant) : eu(l.montant)}</span></div>`).join('')
        + `<div class="tot"><span>Total TTC, livraison comprise</span><span>${eu(q.total)}</span></div>`
        + (tape && !q.code_promo ? `<p class="erreur">${q.erreur_code ? esc(q.erreur_code) : `Le code « ${esc(tape)} » n'existe pas.`}</p>` : '');
      devisOk = !(tape && !q.code_promo);
      b.disabled = !devisOk; b.textContent = devisOk ? 'Payer · ' + eu(q.total) : 'Corrigez le code promo';
    } catch (e) { if (n !== nDevis) return; z.innerHTML = `<p class="erreur">${esc(e.message)}</p>`; b.textContent = 'Total indisponible'; }
  }
  function majPerso() { const avec = !!(champ && champ.value.trim()); if ($('persoL')) $('persoL').hidden = !avec; }
  if ($('commande')) {
    $('a_p').onchange = devis; $('promo').onchange = devis;
    try { const pr = sessionStorage.getItem('promo'); if (pr) $('promo').value = pr; } catch (_) {}
    if (champ) champ.addEventListener('input', majPerso);
    $('sans').addEventListener('click', majPerso); if (rep) rep.addEventListener('click', majPerso);
    fetch('/api/compte', { cache: 'no-store' }).then(r => r.json()).then(c => { if (!c || !c.connecte) return; const a = c.adresse || {};   // connecté : adresse pré-remplie
      if (!$('mail').value) $('mail').value = c.email || '';
      [['a_nom', 'nom'], ['a_l1', 'adresse1'], ['a_l2', 'adresse2'], ['a_cp', 'code_postal'], ['a_v', 'ville'], ['a_t', 'telephone']].forEach(([i, k]) => { if (!$(i).value && a[k]) $(i).value = a[k]; });
      if (a.pays && [...$('a_p').options].some(o => o.value === a.pays)) { $('a_p').value = a.pays; devis(); } }).catch(() => {});
    devis();
    $('payer').onclick = async () => {
      const err = $('perr'); err.textContent = '';
      if (!devisOk) { err.textContent = "Le total n'est pas encore à jour."; return; }
      const prenom = Z ? (champ.value || '').replace(/\s+/g, ' ').trim() : '';
      if (prenom && !/^[A-Za-zÀ-ÖØ-öø-ÿŒœ' \-]{1,20}$/.test(prenom)) { err.textContent = 'Le prénom ne peut contenir que des lettres, espaces, tirets ou apostrophes.'; champ.focus(); return; }
      if (!/^[^@\s]+@[^@\s]+\.[a-z]{2,}$/i.test($('mail').value.trim())) { err.textContent = 'Indiquez une adresse e-mail valide.'; $('mail').focus(); return; }
      if (!$('cgv').checked) { err.textContent = 'Acceptez les conditions générales de vente pour continuer.'; return; }
      if (prenom && !$('persoOk').checked) { err.textContent = 'Cochez la case sur la housse personnalisée pour continuer.'; return; }
      const b = $('payer'); b.disabled = true; b.textContent = 'Redirection vers le paiement…';
      try {
        const r = await fetch('/api/housses/commande', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
          decor: H.id, prenom, couleur: couleurCle(), email: $('mail').value.trim(), cgv: true, personnalise_ok: !!(prenom && $('persoOk').checked), code_promo: $('promo').value.trim(),
          adresse: { nom: $('a_nom').value, adresse1: $('a_l1').value, adresse2: $('a_l2').value, code_postal: $('a_cp').value, ville: $('a_v').value, pays: $('a_p').value, telephone: $('a_t').value } }) });
        const j = await r.json(); if (!r.ok) throw new Error(j.erreur || 'Erreur');
        try { window.mesure && mesure('begin_checkout', { value: 0, currency: 'EUR', item_id: 'housse' }); } catch (_) {}
        location.href = j.url;
      } catch (e) { err.textContent = e.message; b.disabled = false; devis(); }
    };
  }

  if (img.complete) placer(); else img.addEventListener('load', placer);
  addEventListener('resize', placer);
  if (window.ResizeObserver) new ResizeObserver(placer).observe(cadre);
})();
