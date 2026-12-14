"""Housses de porte personnalisées : DÉMO PRIVÉE (décembre 2026).

- Décors : kit Web V8 transmis par Milo (housses_catalogue.json, images dans static/housses/<ID>/). Identifiants stables (MD-XXX-00N).
- Visible seulement en démo : variable HOUSSES_DEMO=1 (préproduction) ou accès admin (?code=ADMIN_CODE, qui pose un cookie de démo).
  Sinon toutes les pages répondent 404 et rien n'apparaît sur l'accueil ni dans les créateurs.
- Aucun prix, délai, bouton d'achat, paiement, appel fournisseur ni envoi de fichier à un imprimeur.
- Le prénom est un calque côté navigateur : jamais envoyé au serveur, jamais dans l'URL, les journaux ou les statistiques.
- Le nom de travail interne n'apparaît dans aucune page publique ni métadonnée.
"""
import hashlib
import hmac
import json
import os
from html import escape
from pathlib import Path

from flask import Blueprint, Response, abort, jsonify, request

bp = Blueprint("housses", __name__)
RACINE = Path(__file__).resolve().parent
COOKIE = "housses_demo"


def catalogue():
    return json.loads((RACINE / "housses_catalogue.json").read_text(encoding="utf-8"))


def zone(z):
    """Zone du prénom, proportions [x, y, largeur, hauteur] de la composition 2:5. Accepte les deux formes du kit :
    tableau [x,y,l,h] ou objet {x, y, largeur, hauteur} (aussi width/height). None si absente ou invalide."""
    try:
        if isinstance(z, (list, tuple)) and len(z) == 4:
            x, y, l, h = (float(v) for v in z)
        elif isinstance(z, dict):
            x, y = float(z["x"]), float(z["y"])
            l = float(z.get("largeur", z.get("width", z.get("l"))))
            h = float(z.get("hauteur", z.get("height", z.get("h"))))
        else:
            return None
    except (TypeError, ValueError, KeyError):
        return None
    if not all(v == v for v in (x, y, l, h)) or l <= 0 or h <= 0 or x < 0 or y < 0 or x + l > 1.001 or y + h > 1.001:
        return None
    return [round(x, 4), round(y, 4), round(l, 4), round(h, 4)]


def _jeton():
    code = os.getenv("ADMIN_CODE", "")
    return hmac.new(code.encode() or b"local", b"housses-demo", hashlib.sha256).hexdigest()[:32]


def demo_ok():
    """Démo visible : préproduction (HOUSSES_DEMO=1), cookie de démo posé par un accès admin, ou accès admin direct."""
    if os.getenv("HOUSSES_DEMO") == "1":
        return True
    if hmac.compare_digest(request.cookies.get(COOKIE, ""), _jeton()):
        return True
    import boutique as B
    return B.admin_ok()


def _avec_cookie(resp):
    if request.args.get("code") and demo_ok():                 # accès admin : la démo reste ouverte 30 jours dans ce navigateur
        resp.set_cookie(COOKIE, _jeton(), max_age=30 * 86400, httponly=True, samesite="Lax",
                        secure=request.is_secure or request.headers.get("X-Forwarded-Proto") == "https")
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


def _public(d):
    return {"id": d["id"], "slug": d["slug"], "nom": d["nom"], "collection": d["collection"], "description": d["description"],
            "zone": zone(d.get("zone")), "zone_prevue": d.get("zone_prevue"), "couleur_prenom": d.get("couleur_prenom"),
            "images": d["images"], "alt": d["alt"], "ratio": d.get("ratio", "2:5")}


@bp.get("/api/housses")
def api_housses():
    """Catalogue de la démo. Sans accès démo : {demo: false} et rien d'autre (les créateurs n'affichent alors aucune suggestion)."""
    if not demo_ok():
        return jsonify(demo=False)
    return _avec_cookie(jsonify(demo=True, decors=[_public(d) for d in catalogue()["decors"]]))


CSS = """
.hd{max-width:1080px;margin:0 auto;padding:18px 16px 80px}
.hd h1{font:800 clamp(28px,4vw,42px)/1.1 var(--titre);margin:8px 0 8px}
.demo{background:#FFF6E0;border:1px solid #F1D9A6;border-radius:12px;padding:10px 14px;font-size:14px;margin:10px 0 18px}
.ariane{font-size:14px;color:var(--encre-2)}.ariane a{color:inherit}
.grille{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:16px;list-style:none;margin:0;padding:0}
.grille a{display:block;text-decoration:none;color:var(--encre)}
.grille img{width:100%;aspect-ratio:2/5;object-fit:cover;border-radius:12px;display:block;background:#eee}
.grille b{display:block;margin:8px 0 2px;font-size:16px}.grille span{font-size:13px;color:var(--encre-2)}
.fiche{display:grid;grid-template-columns:minmax(220px,340px) 1fr;gap:28px;align-items:start}
@media (max-width:760px){.fiche{grid-template-columns:1fr}}
.cadre{position:relative;overflow:hidden;border-radius:14px;background:#ddd;margin:0 auto;width:100%;max-width:340px;aspect-ratio:2/5;box-shadow:0 6px 22px rgba(0,0,0,.18)}
.cadre img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.prenom{position:absolute;display:flex;align-items:center;justify-content:center;text-align:center;white-space:nowrap;pointer-events:none;
  font-family:var(--titre);font-weight:800;line-height:1;overflow:visible}
.ctrl label{display:block;font-weight:700;margin:14px 0 6px}
.ctrl input[type=text]{width:100%;max-width:340px;font:inherit;font-size:18px;padding:10px 12px;border:1px solid var(--trait);border-radius:10px}
.rang{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.puce{border:1px solid var(--trait);background:#fff;border-radius:999px;padding:7px 12px;font:inherit;font-size:14px;cursor:pointer}
.puce[aria-pressed=true]{border-color:var(--encre);box-shadow:inset 0 0 0 1px var(--encre)}
.pastille{display:inline-block;width:16px;height:16px;border-radius:50%;vertical-align:-3px;margin-right:6px;border:1px solid rgba(0,0,0,.25)}
.aide{font-size:13px;color:var(--encre-2);margin:6px 0 0}
.alerte{background:#FDECEC;border:1px solid #F3B9B9;border-radius:10px;padding:8px 12px;font-size:14px;margin:10px 0 0}
.simus{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:22px}
.simus figure{margin:0}.simus img{width:100%;border-radius:12px;display:block}
.simus figcaption{font-size:13px;color:var(--encre-2);margin-top:6px}
.autres{margin-top:34px}.autres .grille{grid-template-columns:repeat(auto-fill,minmax(96px,1fr))}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
"""


def _page(titre, corps, script=""):
    import seo
    html = f"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(titre)} – Mon Héros du Mois</title>
<meta name="robots" content="noindex, nofollow">
<link rel="icon" type="image/png" href="/static/marque/favicon-64.png">
<link rel="stylesheet" href="/static/theme.css"><style>{CSS}</style></head>
<body>
<header class="top"><div class="in wrap"><a href="/" aria-label="Mon Héros du Mois, accueil"><img class="logo-img" src="/static/marque/logo-h.webp" alt="Mon Héros du Mois" width="640" height="247"></a>
<a class="btn petit" href="/creer">Créer son livre</a></div></header>
<main class="hd">{corps}</main>
{seo.pied()}
{script}
</body></html>"""
    return _avec_cookie(Response(html, mimetype="text/html"))


DEMO = ("<p class='demo' role='note'><b>Démo privée.</b> Les housses de porte ne sont pas encore en vente : prix, délai, dimensions réelles, "
        "tissu et fichier d'impression restent à valider. Les vues sur porte et en chambre sont des simulations.</p>")


@bp.get("/housses-de-porte")
def galerie():
    if not demo_ok():
        abort(404)
    cartes = "".join(
        f"<li><a href='/housses-de-porte/{escape(d['slug'])}'><img src='{escape(d['images']['decor'])}' alt='{escape(d['alt']['decor'])}' "
        f"width='560' height='1400' loading='lazy'><b>{escape(d['nom'])}</b><span>{escape(d['collection'])}</span></a></li>"
        for d in catalogue()["decors"])
    corps = (f"<nav class='ariane' aria-label=\"Fil d'Ariane\"><a href='/'>Accueil</a> › Housses de porte</nav>"
             f"<h1>Housses de porte personnalisées</h1><p>Sa porte devient l'entrée de son monde : choisissez un décor, puis voyez son prénom dessus.</p>"
             f"{DEMO}<ul class='grille'>{cartes}</ul>"
             f"<p class='aide' style='margin-top:22px'><a href='/creer'>Créer son livre</a> · <a href='/'>Retour à l'accueil</a></p>")
    return _page("Housses de porte personnalisées", corps)


@bp.get("/housses-de-porte/<slug>")
def fiche(slug):
    if not demo_ok():
        abort(404)
    cat = catalogue()["decors"]
    d = next((x for x in cat if x["slug"] == slug or x["id"] == slug), None)
    if not d:
        abort(404)
    p = _public(d)
    autres = "".join(f"<li><a href='/housses-de-porte/{escape(x['slug'])}'><img src='{escape(x['images']['decor'])}' alt='' width='560' height='1400' loading='lazy'>"
                     f"<b>{escape(x['nom'])}</b></a></li>" for x in cat if x["id"] != d["id"])
    corps = f"""<nav class='ariane' aria-label="Fil d'Ariane"><a href='/'>Accueil</a> › <a href='/housses-de-porte'>Housses de porte</a> › {escape(d['nom'])}</nav>
<h1>{escape(d['nom'])}</h1>{DEMO}
<div class='fiche'>
  <div>
    <div class='cadre' id='cadre'><img id='decor' src='{escape(p['images']['decor'])}' alt='{escape(p['alt']['decor'])}' width='560' height='1400'>
      <div class='prenom' id='calque' aria-hidden='true'></div></div>
    <p class='aide' id='etat' aria-live='polite'></p>
  </div>
  <div class='ctrl'>
    <p>{escape(d['description'])}</p>
    <div id='perso'>
      <label for='nom'>Son prénom sur le décor <span class='aide' style='display:inline'>(facultatif)</span></label>
      <input type='text' id='nom' maxlength='20' autocomplete='off' autocapitalize='words' spellcheck='false' placeholder='Prénom'>
      <div class='rang'><button type='button' class='puce' id='reprendre' hidden></button><button type='button' class='puce' id='sans'>Garder le décor sans texte</button></div>
      <p class='aide'>Le prénom s'affiche seulement sur votre écran : il n'est pas enregistré.</p>
      <label>Couleur du prénom</label><div class='rang' id='couleurs' role='group' aria-label='Couleur du prénom'></div>
    </div>
    <p class='alerte' id='indispo' hidden>La personnalisation n'est pas disponible pour ce modèle : le décor est présenté seul.</p>
    <label>Cadrage d'essai</label>
    <div class='rang' id='cadrages' role='group' aria-label="Cadrage d'essai"></div>
    <p class='aide'>Repères de maquette pour vérifier que le prénom suit le décor quand l'image est recadrée. Ce ne sont pas des tailles de porte.</p>
    <div class='simus'>
      <figure><img src='{escape(p['images']['chambre'])}' alt='{escape(p['alt']['chambre'])}' loading='lazy' width='1360' height='1050'><figcaption>Simulation : vue en chambre (sans prénom)</figcaption></figure>
      <figure><img src='{escape(p['images']['porte'])}' alt='{escape(p['alt']['porte'])}' loading='lazy' width='922' height='1350'><figcaption>Simulation : vue sur une porte (sans prénom)</figcaption></figure>
    </div>
    <p class='aide' style='margin-top:18px'><a id='retour' href='/creer'>Créer son livre</a> · <a href='/housses-de-porte'>Tous les décors</a></p>
  </div>
</div>
<section class='autres'><h2 style='font-size:24px'>Autres décors</h2><ul class='grille'>{autres}</ul></section>"""
    donnees = json.dumps(p, ensure_ascii=False).replace("</", "<\\/")
    script = f"<script>window.HOUSSE = {donnees};</script><script src='/static/housses.js'></script>"
    return _page(d["nom"] + " – housse de porte personnalisée", corps, script)
