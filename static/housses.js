/* Housses de porte (démo privée) : prénom en calque sur le décor.
   - Le calque est placé dans les coordonnées de l'IMAGE (object-fit: cover), donc il suit le décor quand le cadre le recadre.
   - Le prénom ne quitte jamais le navigateur : ni requête, ni URL, ni statistique. Il n'est pas enregistré. */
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
  if (img.complete) placer(); else img.addEventListener('load', placer);
  addEventListener('resize', placer);
  if (window.ResizeObserver) new ResizeObserver(placer).observe(cadre);
})();
