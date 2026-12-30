"""Housses de porte personnalisées (en vente depuis le 14/12/2026).

- Décors : kit Web V8 transmis par Milo (housses_catalogue.json ; vignettes dans static/housses/<ID>/, compositions 2:5 sans perte
  dans housses_fichiers/, jamais servies telles quelles). Identifiants stables (MD-XXX-00N).
- Prix, livraison et délai : validés par Alex le 14/12/2026 (paiement.PRIX_HOUSSE, livraison du cahier seul, 10 à 20 jours ouvrés).
- Paiement Stripe comme le reste du site. Fabrication : Alex commande la housse chez le fournisseur depuis l'admin (fichier décor +
  prénom téléchargeable), puis la marque expédiée avec le lien de suivi. Aucune connexion automatique au fournisseur pour l'instant.
- Le prénom n'est envoyé au serveur qu'au moment de la commande (il faut l'imprimer). Avant, l'aperçu se fait dans le navigateur.
- Nouvelles commandes SUSPENDUES par Alex le 30/12/2026 (COMMANDES_OUVERTES) : catalogue, fiches et prix restent visibles, les commandes
  déjà passées suivent leur cours. Réouverture seulement sur accord direct d'Alex, après validation des fichiers d'impression.
- HOUSSES_DESACTIVE=1 dans Railway : la rubrique disparaît (pages 404, plus de carte ni de suggestion).
"""
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import threading
import time
import uuid
from html import escape
from pathlib import Path

from flask import Blueprint, Response, abort, jsonify, request, send_file

import commandes as db
import paiement

bp = Blueprint("housses", __name__)
RACINE = Path(__file__).resolve().parent
FICHIERS = RACINE / "housses_fichiers"
POLICE = RACINE / "static" / "housses" / "fredoka-bold.ttf"
DELAI = (10, 20)                                       # jours ouvrés annoncés (validé par Alex)
COULEURS = {"conseil": None, "blanc": "#FFFFFF", "nuit": "#1F2557", "or": "#F2C14E"}
PRENOM_OK = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿŒœ' \-]{1,20}$")
EMAIL = re.compile(r"^[^@\s]{1,80}@[^@\s]{1,80}\.[a-zA-Z]{2,}$")
NOMS_PAYS = {"FR": "France", "BE": "Belgique", "LU": "Luxembourg", "MC": "Monaco", "CH": "Suisse"}


def actif():
    return os.getenv("HOUSSES_DESACTIVE") != "1"


# Suspension des nouvelles commandes (décision d'Alex, 30/12/2026). Ne remettre à True que sur son accord direct.
COMMANDES_OUVERTES = False
MSG_SUSPENDU = "Commandes temporairement suspendues — nos décors restent à découvrir."


def refus_suspendu():
    """Réponse à toute tentative de nouvelle commande de housse pendant la suspension : rien n'est créé, Stripe n'est pas appelé."""
    return jsonify(erreur=MSG_SUSPENDU, suspendu=True), 409


def catalogue():
    return json.loads((RACINE / "housses_catalogue.json").read_text(encoding="utf-8"))


def decor(ident):
    return next((d for d in catalogue()["decors"] if d["id"] == ident or d["slug"] == ident), None)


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


def _public(d):
    return {"id": d["id"], "slug": d["slug"], "nom": d["nom"], "collection": d["collection"], "description": d["description"],
            "zone": zone(d.get("zone")), "zone_prevue": d.get("zone_prevue"), "couleur_prenom": d.get("couleur_prenom"),
            "images": d["images"], "alt": d["alt"], "ratio": d.get("ratio", "2:5")}


def _eur(c):
    return f"{c / 100:.2f} €".replace(".", ",")


@bp.get("/api/housses")
def api_housses():
    if not actif():
        return jsonify(demo=False, actif=False)
    return jsonify(demo=True, actif=True, commandes_ouvertes=COMMANDES_OUVERTES, prix=paiement.PRIX_HOUSSE, port=paiement.PORT_FR[1], delai=DELAI,
                   decors=[_public(d) for d in catalogue()["decors"]])


# ------------------------------------------------------------------ fichier d'impression (décor + prénom)
def composer(ident, prenom="", couleur=None):
    """Image du décor avec le prénom posé dans sa zone, à la résolution de la composition 2:5 du kit (PNG)."""
    from PIL import Image, ImageDraw, ImageFont
    d = decor(ident)
    im = Image.open(FICHIERS / f"{d['id']}.webp").convert("RGB")
    z = zone(d.get("zone"))
    prenom = re.sub(r"\s+", " ", prenom or "").strip()
    if prenom and z:
        W, H = im.size
        x, y, w, h = z[0] * W, z[1] * H, z[2] * W, z[3] * H
        coul = couleur or d.get("couleur_prenom") or "#FFFFFF"
        taille = max(8, int(h * 0.78))
        while taille > 8:
            f = ImageFont.truetype(str(POLICE), taille)
            l, t, r, b = f.getbbox(prenom)
            if r - l <= w * 0.94:
                break
            taille -= 1
        f = ImageFont.truetype(str(POLICE), taille)
        l, t, r, b = f.getbbox(prenom)
        px, py = x + (w - (r - l)) / 2 - l, y + (h - (b - t)) / 2 - t
        dr = ImageDraw.Draw(im)
        clair = coul.upper() in ("#FFFFFF", "#F2C14E")
        ombre = (0, 0, 0) if clair else (255, 255, 255)
        dr.text((px, py), prenom, font=f, fill=coul, stroke_width=max(1, taille // 18), stroke_fill=ombre)
    return im


# ------------------------------------------------------------------ commande
@bp.post("/api/housses/commande")
def commander():
    import boutique as B
    if not actif():
        abort(404)
    if not COMMANDES_OUVERTES:
        return refus_suspendu()
    d = request.get_json(force=True, silent=True) or {}
    deja, url_deja, cle_idem = B.commande_en_double(dict(d, _produit="housse"))
    if deja:
        return jsonify(id=deja, url=url_deja or f"{B.base_url()}/housses-de-porte/merci?x=1&commande={deja}&test=1", deja=True)
    dec = decor(str(d.get("decor") or ""))
    if not dec:
        return jsonify(erreur="Décor introuvable."), 400
    prenom = re.sub(r"\s+", " ", str(d.get("prenom") or "")).strip()
    if prenom and not PRENOM_OK.match(prenom):
        return jsonify(erreur="Le prénom ne peut contenir que des lettres, des espaces, des tirets ou des apostrophes (20 caractères au plus)."), 400
    if prenom and not zone(dec.get("zone")):
        return jsonify(erreur="Ce décor ne peut pas recevoir de prénom."), 400
    cle = str(d.get("couleur") or "conseil")
    if cle not in COULEURS:
        return jsonify(erreur="Couleur inconnue."), 400
    email = str(d.get("email") or "").strip()[:190]
    if not EMAIL.match(email):
        return jsonify(erreur="Adresse e-mail invalide."), 400
    addr, err = B.parse_address(d.get("adresse"))
    if err:
        return jsonify(erreur=err), 400
    if addr["pays"] not in paiement.PAYS_HOUSSE:
        return jsonify(erreur="La housse de porte est livrée en France, en Belgique, au Luxembourg, à Monaco et en Suisse."), 400
    if d.get("cgv") is not True:
        return jsonify(erreur="Merci d'accepter les conditions générales de vente."), 400
    if prenom and d.get("personnalise_ok") is not True:
        return jsonify(erreur="Cochez la case : une housse avec prénom est personnalisée et ne peut pas être retournée."), 400
    import cartes_cadeaux as CC
    carte = None
    if CC.est_code(d.get("code_promo")):
        k, err = CC.utilisable(d.get("code_promo"))
        if err:
            return jsonify(erreur=err), 400
        carte, d = k["code"], dict(d, code_promo=None)
    promo = paiement.promo_valide(d.get("code_promo"))
    if d.get("code_promo") and not promo:
        return jsonify(erreur="Ce code promo n'existe pas."), 400
    promo = promo[0] if promo else None
    pays = addr["pays"]
    lignes = paiement.lignes("housse", pays, promo=promo)
    lignes[0] = (f"Housse de porte personnalisée « {dec['nom']} »" + (f", prénom « {prenom} »" if prenom else ", sans prénom"),) + tuple(lignes[0][1:])
    montant = paiement.total("housse", pays, promo=promo)
    oid = uuid.uuid4().hex[:12]
    folder = B.STORE / oid
    folder.mkdir(parents=True)
    housse = {"decor": dec["id"], "nom_decor": dec["nom"], "prenom": prenom, "couleur": cle, "couleur_hex": COULEURS[cle] or dec.get("couleur_prenom")}
    (folder / "livre.json").write_text(json.dumps({"form": {"prenom": prenom or dec["nom"], "housse": housse, "code_promo": promo, "formule": "housse"},
                                                   "guides": {}, "apercus": {}, "lignes": lignes}, ensure_ascii=False), encoding="utf-8")
    db.create(id=oid, formule="housse", email=email, adresse=addr, statut="attente_paiement", montant=montant, origine=oid, numero=1,
              titre=f"Housse « {dec['nom']} »" + (f" – {prenom}" if prenom else ""))
    m_carte = CC.reserver(carte, oid, montant) if carte else 0
    if m_carte:
        db.update(oid, montant=montant - m_carte)
        lj = json.loads((folder / "livre.json").read_text(encoding="utf-8")); lj["carte_cadeau"] = {"code": carte, "montant": m_carte}
        (folder / "livre.json").write_text(json.dumps(lj, ensure_ascii=False), encoding="utf-8")
    try:
        import comptes
        comptes.noter_commande(oid, addr)
    except Exception as e:
        B.log(f"housse {oid} : rattachement au compte impossible : {e}")
    retour = f"{B.base_url()}/housses-de-porte/merci?x=1"
    if m_carte and m_carte >= montant:
        B.noter_idem(cle_idem, oid)
        B.confirm_paid(oid)
        return jsonify(id=oid, url=f"{retour}&commande={oid}&carte=1")
    if not paiement.configured():
        B.noter_idem(cle_idem, oid)
        return jsonify(id=oid, url=f"{retour}&commande={oid}&test=1")
    try:
        sid, url = paiement.checkout(oid, "housse", email, B.base_url(), pays=pays, promo=promo,
                                     remise_cents=paiement.remise("housse", pays, promo=promo) + m_carte, retour=retour,
                                     remise_nom=f"Carte cadeau {carte}" if m_carte else None)
    except paiement.StripeError as e:
        db.update(oid, statut="erreur", erreur=str(e))
        if m_carte:
            CC.liberer(oid)
        return jsonify(erreur=str(e)), 502
    db.update(oid, stripe_session=sid)
    B.noter_idem(cle_idem, oid)
    return jsonify(id=oid, url=url)


@bp.post("/api/housses/devis")
def devis():
    d = request.get_json(force=True, silent=True) or {}
    pays = str(d.get("pays") or "FR").upper()
    import cartes_cadeaux as CC
    carte = CC.norm(d.get("code_promo")) if CC.est_code(d.get("code_promo")) else None
    promo = None if carte else paiement.promo_valide(d.get("code_promo"))
    promo = promo[0] if promo else None
    try:
        lignes = [{"nom": l[0], "montant": l[1] * l[2]} for l in paiement.lignes("housse", pays, promo=promo)]
        total = paiement.total("housse", pays, promo=promo)
    except ValueError as e:
        return jsonify(erreur=str(e)), 400
    if carte:
        m, err = CC.deduction(carte, total)
        if err:
            return jsonify(lignes=lignes, total=total, code_promo=None, erreur_code=err)
        lignes.append({"nom": f"Carte cadeau {carte}", "montant": -m})
        return jsonify(lignes=lignes, total=total - m, code_promo=carte)
    return jsonify(lignes=lignes, total=total, code_promo=promo)


@bp.get("/api/housses/commande/<oid>")
def etat_commande(oid):
    """Retour de Stripe : le paiement est vérifié auprès de Stripe (le webhook fait de même) ; jamais de prénom dans la réponse."""
    import boutique as B
    o = db.get(oid)
    if not o or o.get("formule") != "housse":
        abort(404)
    sid = request.args.get("session_id") or ""
    if o["statut"] == "attente_paiement" and sid and o.get("stripe_session") == sid and paiement.configured():
        try:
            s = paiement.session(sid)
            if (s.get("metadata") or {}).get("commande") == oid and s.get("payment_status") == "paid":
                B.confirm_paid(oid)
                o = db.get(oid)
        except Exception as e:
            B.log(f"housse {oid} : vérification Stripe impossible : {e}")
    return jsonify(statut="payee" if o["statut"] not in ("attente_paiement", "erreur", "annulee") else o["statut"], montant=o["montant"])


def apres_paiement(oid):
    """Paiement reçu : fichier d'impression composé (décor + prénom) ; la housse attend d'être commandée chez le fournisseur."""
    import boutique as B
    try:
        h = B.load_book(oid)[0]["housse"]
        im = composer(h["decor"], h.get("prenom"), h.get("couleur_hex"))
        im.save(B.STORE / oid / "housse_impression.png")
        db.update(oid, statut="housse_a_commander")
        B.log(f"housse {oid} payée : fichier prêt ({im.size[0]}×{im.size[1]} px), à commander chez le fournisseur")
    except Exception as e:
        db.update(oid, statut="housse_a_commander", erreur=f"Fichier non composé : {e}")
        B.log(f"housse {oid} : fichier non composé : {e}")


def mail_confirmation(oid):
    import boutique as B
    o = db.get(oid)
    if not o or not o.get("email") or not B.mail_configure():
        return False
    try:
        h = B.load_book(oid)[0]["housse"]
    except Exception:
        return False
    site = (os.getenv("PUBLIC_URL") or "https://www.monherosdumois.fr").rstrip("/")
    d1, d2 = B._jours_ouvres(time.time(), DELAI[0]), B._jours_ouvres(time.time(), DELAI[1])
    a = o.get("adresse") or {}
    adr = ", ".join(x for x in (a.get("nom"), a.get("adresse1"), a.get("adresse2"), f"{a.get('code_postal') or ''} {a.get('ville') or ''}".strip()) if x)
    quoi = f"la housse de porte « {h['nom_decor']} »" + (f" au prénom de {h['prenom']}" if h.get("prenom") else "")
    texte = (f"Bonjour,\n\nMerci pour votre commande ! Le paiement est bien reçu ({_eur(o['montant'] or 0)}).\n\nCommande n° {oid.upper()} : {quoi}.\n\n"
             f"Livraison : {adr}\n\nEt maintenant ?\n1. Nous préparons le fichier et lançons la fabrication.\n2. Vous recevez un mail avec le lien de suivi dès l'expédition.\n\n"
             f"Livraison estimée entre le {B._date_fr(d1)} et le {B._date_fr(d2)}.\n\nUne question ? Répondez simplement à ce mail.\n\nÀ très vite,\nL'équipe Mon Héros du Mois\n{site}")
    ok = B.send_mail("✨ Commande confirmée : votre housse de porte", texte, reply_to=B.CONTACT, to=o["email"])
    B.log(f"housse {oid} : mail de confirmation {'envoyé' if ok else 'non envoyé'} à {o['email']}")
    return ok


# ------------------------------------------------------------------ admin
@bp.get("/admin/housse/<oid>/fichier.png")
def admin_fichier(oid):
    import boutique as B
    if not B.admin_ok():
        abort(403)
    o = db.get(oid)
    if not o or o.get("formule") != "housse":
        abort(404)
    p = B.STORE / oid / "housse_impression.png"
    if not p.exists():
        h = B.load_book(oid)[0]["housse"]
        composer(h["decor"], h.get("prenom"), h.get("couleur_hex")).save(p)
    return send_file(p, mimetype="image/png", as_attachment=request.args.get("dl") == "1", download_name=f"housse-{oid}.png")


@bp.post("/admin/api/housse/<oid>/expediee")
def admin_expediee(oid):
    """Housse commandée et expédiée par le fournisseur : lien de suivi noté, mail « colis parti » au client."""
    import boutique as B
    if not B.admin_ok():
        abort(403)
    o = db.get(oid)
    if not o or o.get("formule") != "housse":
        abort(404)
    url = str((request.get_json(force=True, silent=True) or {}).get("suivi") or "").strip()[:500]
    if url and not url.startswith(("http://", "https://")):
        return jsonify(erreur="Le lien de suivi doit commencer par https://"), 400
    db.update(oid, statut="expediee", suivi=[url] if url else None, erreur=None)
    threading.Thread(target=B.mail_expedition, args=(oid,), daemon=True).start()
    B.log(f"housse {oid} : expédiée" + (f" (suivi {url})" if url else ""))
    return jsonify(ok=True)


# ------------------------------------------------------------------ pages
CSS = """
.hd{padding-bottom:40px}
.grille{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:18px;list-style:none;margin:0;padding:0}
.grille a{display:block;text-decoration:none;color:var(--encre)}
.grille img{width:100%;aspect-ratio:2/5;max-height:340px;object-fit:cover;object-position:center 30%;border-radius:16px;display:block;background:#eee;border:2px solid var(--encre);box-shadow:5px 5px 0 var(--luciole)}
.grille b{display:block;margin:10px 0 2px;font-size:17px}.grille span{font-size:14px;color:var(--encre-2)}
.fiche{display:grid;grid-template-columns:minmax(220px,360px) 1fr;gap:36px;align-items:start;padding:26px 0 30px}
@media (max-width:820px){.fiche{grid-template-columns:1fr;gap:22px}}
.cadre{position:relative;overflow:hidden;border-radius:18px;background:#ddd;margin:0 auto;width:100%;max-width:360px;aspect-ratio:2/5;border:2px solid var(--encre);box-shadow:8px 8px 0 var(--luciole)}
.cadre img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
@font-face{font-family:"Housse";src:url("/static/housses/fredoka-bold.ttf") format("truetype");font-weight:700;font-display:swap}
.prenom{position:absolute;display:flex;align-items:center;justify-content:center;text-align:center;white-space:nowrap;pointer-events:none;font-family:"Housse",var(--titre);font-weight:700;line-height:1}
.prix-h{font:400 clamp(30px,4vw,40px)/1 var(--titre);margin:6px 0 4px}.prix-s{color:var(--encre-2);margin:0 0 14px}
.ctrl label.t{display:block;font-weight:800;margin:16px 0 6px}
.ctrl input[type=text],.ctrl input[type=email],.ctrl input[type=tel],.ctrl select{width:100%;font:inherit;font-size:17px;padding:11px 12px;border:1px solid var(--trait);border-radius:12px;background:#fff}
.rang{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.puce{border:1px solid var(--trait);background:#fff;border-radius:999px;padding:8px 13px;font:inherit;font-size:14px;cursor:pointer;color:var(--encre)}
.puce[aria-pressed=true]{border-color:var(--encre);box-shadow:inset 0 0 0 1px var(--encre)}
.pastille{display:inline-block;width:16px;height:16px;border-radius:50%;vertical-align:-3px;margin-right:6px;border:1px solid rgba(0,0,0,.25)}
.aide{font-size:14px;color:var(--encre-2);margin:6px 0 0}
.alerte{background:#FDECEC;border:1px solid #F3B9B9;border-radius:10px;padding:8px 12px;font-size:14px;margin:10px 0 0}
.boite{background:var(--papier);border:1px solid var(--trait);border-radius:18px;padding:18px;margin:18px 0 0}
.boite h2{font:400 24px/1.2 var(--titre);margin:0 0 10px}
.champs2{display:grid;grid-template-columns:1fr 1fr;gap:10px}@media (max-width:480px){.champs2{grid-template-columns:1fr}}
.cases label{display:flex;gap:10px;align-items:flex-start;font-size:15px;margin:10px 0}
.devis div{display:flex;justify-content:space-between;gap:10px;margin:4px 0}.devis .tot{font-weight:900;border-top:1px solid var(--trait);padding-top:8px;margin-top:8px}
.erreur{color:#B3261E;font-weight:700}
.simus{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:8px}
.simus figure{margin:0}.simus img{width:100%;border-radius:14px;display:block}
.simus figcaption{font-size:13px;color:var(--encre-2);margin-top:6px}
.autres .grille{grid-template-columns:repeat(auto-fill,minmax(110px,1fr))}.autres .grille img{max-height:240px}
.suspendu{background:#FFF6DC;border:2px solid var(--encre);border-radius:14px;padding:14px 16px;font-weight:800;margin:16px 0 0}
.faits{list-style:none;padding:0;margin:14px 0 0;display:grid;gap:8px}.faits li{padding-left:26px;position:relative}.faits li:before{content:"✓";position:absolute;left:0;font-weight:900}
"""


def _page(titre, desc, chemin, corps, script="", image="/static/housses/MD-DRA-001/chambre.webp", ld=None):
    import seo
    b = seo.base()
    html = f"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(titre)} – Mon Héros du Mois</title>
<meta name="description" content="{escape(desc)}">
<link rel="canonical" href="{b}{chemin}">
<link rel="icon" type="image/png" href="/static/marque/favicon-64.png"><link rel="apple-touch-icon" href="/static/marque/apple-touch-icon.png">
<meta property="og:type" content="website"><meta property="og:site_name" content="Mon Héros du Mois"><meta property="og:locale" content="fr_FR">
<meta property="og:title" content="{escape(titre)}"><meta property="og:description" content="{escape(desc)}"><meta property="og:url" content="{b}{chemin}">
<meta property="og:image" content="{b}{image}"><meta name="twitter:card" content="summary_large_image"><meta name="theme-color" content="#2E1A6E">
{'<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False) + '</script>' if ld else ''}
<link rel="stylesheet" href="/static/theme.css"><script src="/static/mesure.js"></script>
<style>{seo.CSS}{CSS}</style></head>
<body>
<header class="top"><div class="in wrap"><a href="/" aria-label="Mon Héros du Mois, accueil"><img class="logo-img" src="/static/marque/logo-h.webp" alt="Mon Héros du Mois" width="640" height="247"></a>
<a class="btn petit" href="/housses-de-porte">Voir les décors</a></div></header>
<main class="wrap hd">{corps}</main>
{seo.pied()}
{script}
</body></html>"""
    return Response(html, mimetype="text/html")


FAQ = [
    ("Comment se pose la housse ?", "C'est une housse en tissu extensible avec un bord élastique : elle s'enfile sur la porte, sans colle ni vis. "
     "D'après notre fournisseur, elle s'adapte aux portes jusqu'à 85 cm de large."),
    ("Le prénom est-il obligatoire ?", "Non. Vous pouvez garder le décor sans texte, ou ajouter son prénom dans la zone prévue sur l'illustration. "
     "Vous voyez le résultat avant de commander."),
    ("Quand vais-je la recevoir ?", f"Comptez {DELAI[0]} à {DELAI[1]} jours ouvrés : la housse est fabriquée à la commande, puis expédiée avec un numéro de suivi."),
    ("Puis-je la retourner ?", "Une housse avec prénom est personnalisée : elle ne peut pas être retournée, sauf défaut. Une housse sans prénom peut être "
     "retournée sous 14 jours après réception (frais de retour à votre charge). En cas de défaut de fabrication, écrivez-nous avec une photo."),
    ("Les photos de la porte sont-elles réelles ?", "Non : les vues sur une porte et dans une chambre sont des simulations, pour vous donner une idée du rendu."),
]


def _faq():
    """Questions affichées : pendant la suspension, aucun délai de réception n'est annoncé."""
    return "".join(f"<details><summary>{escape(q)}</summary><p>{escape(a if COMMANDES_OUVERTES else a.replace(' avant de commander', ' sur la fiche du décor'))}</p></details>"
                   for q, a in FAQ if COMMANDES_OUVERTES or not q.startswith("Quand vais-je"))


@bp.get("/housses-de-porte")
def galerie():
    if not actif():
        abort(404)
    cat = catalogue()["decors"]
    cartes = "".join(
        f"<li><a href='/housses-de-porte/{escape(d['slug'])}'><img src='{escape(d['images']['decor'])}' alt='{escape(d['alt']['decor'])}' "
        f"width='560' height='1400' loading='lazy'><b>{escape(d['nom'])}</b><span>{escape(d['collection'])} · {_eur(paiement.PRIX_HOUSSE)}</span></a></li>"
        for d in cat)
    faq = _faq()
    corps = f"""<nav class='ariane' aria-label="Fil d'Ariane"><a href='/'>Accueil</a> › Housses de porte</nav>
<section class='tete'>
  <div><span class='kick'>Nouveau</span><h1>Sa porte devient magique</h1>
    <p class='intro'>Une housse de porte illustrée, à enfiler sur la porte de sa chambre. Choisissez un décor, ajoutez son prénom si vous le souhaitez, et voyez le résultat{' avant de commander' if COMMANDES_OUVERTES else ' tout de suite'}.</p>
    {'' if COMMANDES_OUVERTES else f"<p class='suspendu' style='margin:0 0 16px'>{MSG_SUSPENDU}</p>"}<a class='btn' href='#decors'>{'Choisir un décor' if COMMANDES_OUVERTES else 'Découvrir les décors'}</a>
    <p class='ia-l'>{_eur(paiement.PRIX_HOUSSE)} + livraison ({_eur(paiement.PORT_FR[1])} en France){f' · fabriquée à la commande, {DELAI[0]} à {DELAI[1]} jours ouvrés' if COMMANDES_OUVERTES else ''}</p></div>
  <img src='/static/housses/MD-DRA-001/chambre.webp' alt='Simulation : le décor Dragon protecteur sur la porte d’une chambre d’enfant' width='1360' height='1050' fetchpriority='high'>
</section>
<section id='decors'><h2 style='font:400 clamp(26px,3vw,34px)/1.15 var(--titre);margin:0 0 16px'>Les décors</h2><ul class='grille'>{cartes}</ul>
<p class='aide' style='margin-top:14px'>Les vues sur porte et en chambre de chaque fiche sont des simulations.</p></section>
<section class='corps'><h2>Comment ça marche</h2><ul><li>Vous choisissez un décor parmi nos illustrations.</li><li>Vous ajoutez son prénom (ou pas) et sa couleur : l'aperçu se met à jour tout de suite.</li>
<li>La housse est imprimée à la commande, puis expédiée avec un numéro de suivi.</li></ul></section>
<section class='faq'><h2>Vos questions</h2>{faq}</section>
<section class='fin'><p class='fin-t'>Et son livre ?</p><p>Le même enfant peut aussi devenir le héros de son propre livre illustré.</p><a class='btn' href='/creer'>Créer son livre</a></section>"""
    ld = {"@context": "https://schema.org", "@type": "ItemList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "url": f"/housses-de-porte/{d['slug']}", "name": d["nom"]} for i, d in enumerate(cat)]}
    return _page("Housse de porte personnalisée pour enfant", "Une housse de porte illustrée pour sa chambre, avec son prénom si vous le souhaitez. "
                 "Aperçu immédiat" + (", fabriquée à la commande." if COMMANDES_OUVERTES else "."), "/housses-de-porte", corps, ld=ld)


@bp.get("/housses-de-porte/merci")
def merci():
    if not actif():
        abort(404)
    corps = """<section class='tete' style='grid-template-columns:1fr'><div><span class='kick'>Commande</span><h1 id='titreM'>Merci !</h1>
<p class='intro' id='msgM'>Nous vérifions votre paiement…</p><a class='btn' href='/housses-de-porte'>Voir les autres décors</a> <a class='btn clair' href='/compte'>Mon compte</a></div></section>"""
    script = """<script>(function(){var q=new URLSearchParams(location.search),id=q.get('commande');if(!id){return}
if(q.get('annule')){document.getElementById('titreM').textContent='Paiement annulé';document.getElementById('msgM').textContent="Rien n'a été débité. Vous pouvez reprendre votre commande quand vous voulez.";return}
fetch('/api/housses/commande/'+encodeURIComponent(id)+'?session_id='+encodeURIComponent(q.get('session_id')||'')).then(function(r){return r.json()}).then(function(j){
var m=document.getElementById('msgM');if(j.statut==='payee'){m.textContent='Votre paiement est bien reçu. Vous allez recevoir un e-mail de confirmation, puis le lien de suivi dès l’expédition.';
try{window.mesure&&mesure('purchase',{value:(j.montant||0)/100,currency:'EUR',item_id:'housse'})}catch(e){}}
else{m.textContent=q.get('test')?'Mode test : aucun paiement réel.':'Le paiement est en cours de confirmation : vous recevrez un e-mail dès qu’il est validé.'}}).catch(function(){})})();</script>"""
    if not COMMANDES_OUVERTES:
        script = script.replace("Vous pouvez reprendre votre commande quand vous voulez.", MSG_SUSPENDU)
    r = _page("Merci pour votre commande", "Commande de housse de porte.", "/housses-de-porte/merci", corps, script)
    r.headers["X-Robots-Tag"] = "noindex"
    return r


@bp.get("/housses-de-porte/<slug>")
def fiche(slug):
    if not actif():
        abort(404)
    cat = catalogue()["decors"]
    d = next((x for x in cat if x["slug"] == slug or x["id"] == slug), None)
    if not d:
        abort(404)
    p = _public(d)
    autres = "".join(f"<li><a href='/housses-de-porte/{escape(x['slug'])}'><img src='{escape(x['images']['decor'])}' alt='' width='560' height='1400' loading='lazy'>"
                     f"<b>{escape(x['nom'])}</b></a></li>" for x in cat if x["id"] != d["id"])
    pays = "".join(f"<option value='{k}'>{v}</option>" for k, v in NOMS_PAYS.items() if k in paiement.PAYS_HOUSSE)
    faq = _faq()
    corps = f"""<nav class='ariane' aria-label="Fil d'Ariane"><a href='/'>Accueil</a> › <a href='/housses-de-porte'>Housses de porte</a> › {escape(d['nom'])}</nav>
<div class='fiche'>
  <div>
    <div class='cadre' id='cadre'><img id='decor' src='{escape(p['images']['decor'])}' alt='{escape(p['alt']['decor'])}' width='560' height='1400'>
      <div class='prenom' id='calque' aria-hidden='true'></div></div>
    <p class='aide' id='etat' aria-live='polite'></p>
  </div>
  <div class='ctrl'>
    <span class='kick'>{escape(d['collection'])}</span>
    <h1 style='margin-bottom:8px'>{escape(d['nom'])}</h1>
    <p class='prix-h'>{_eur(paiement.PRIX_HOUSSE)}</p><p class='prix-s'>+ livraison ({_eur(paiement.PORT_FR[1])} en France){f' · fabriquée à la commande, livrée en {DELAI[0]} à {DELAI[1]} jours ouvrés' if COMMANDES_OUVERTES else ''}</p>
    {'' if COMMANDES_OUVERTES else f"<p class='suspendu' id='suspendu' style='margin:0 0 16px'>{MSG_SUSPENDU}</p>"}
    <p>{escape(d['description'])}</p>
    <ul class='faits'><li>Tissu extensible à bord élastique : elle s'enfile sur la porte, sans colle ni vis</li><li>S'adapte aux portes jusqu'à 85 cm de large (donnée fournisseur)</li><li>Son prénom dans le décor, si vous le souhaitez</li></ul>
    <div id='perso'>
      <label class='t' for='nom'>Son prénom sur le décor <span class='aide' style='display:inline'>(facultatif)</span></label>
      <input type='text' id='nom' maxlength='20' autocomplete='off' autocapitalize='words' spellcheck='false' placeholder='Prénom'>
      <div class='rang'><button type='button' class='puce' id='reprendre' hidden></button><button type='button' class='puce' id='sans'>Garder le décor sans texte</button></div>
      <label class='t'>Couleur du prénom</label><div class='rang' id='couleurs' role='group' aria-label='Couleur du prénom'></div>
    </div>
    <p class='alerte' id='indispo' hidden>Ce décor ne peut pas recevoir de prénom{' : il est vendu tel quel' if COMMANDES_OUVERTES else ''}.</p>
    <div class='rang' id='cadrages' hidden style='display:none'></div>
    <section class='boite' id='commande' aria-labelledby='cmdT'><h2 id='cmdT'>Commander</h2>
      <label class='t' for='mail'>Votre e-mail</label><input type='email' id='mail' autocomplete='email' placeholder='vous@exemple.fr'>
      <label class='t' for='a_nom'>Nom et prénom</label><input type='text' id='a_nom' autocomplete='name' maxlength='80'>
      <label class='t' for='a_l1'>Adresse</label><input type='text' id='a_l1' autocomplete='address-line1' maxlength='120'>
      <label class='t' for='a_l2'>Complément <span class='aide' style='display:inline'>(facultatif)</span></label><input type='text' id='a_l2' autocomplete='address-line2' maxlength='120'>
      <div class='champs2'><div><label class='t' for='a_cp'>Code postal</label><input type='text' id='a_cp' autocomplete='postal-code' inputmode='numeric' maxlength='12'></div>
        <div><label class='t' for='a_v'>Ville</label><input type='text' id='a_v' autocomplete='address-level2' maxlength='80'></div></div>
      <div class='champs2'><div><label class='t' for='a_p'>Pays</label><select id='a_p'>{pays}</select></div>
        <div><label class='t' for='a_t'>Téléphone</label><input type='tel' id='a_t' autocomplete='tel' maxlength='20'></div></div>
      <label class='t' for='promo'>Code promo ou carte cadeau <span class='aide' style='display:inline'>(facultatif)</span></label><input type='text' id='promo' maxlength='30' autocomplete='off'>
      <div class='devis' id='devis' aria-live='polite' style='margin-top:14px'></div>
      <div class='cases'><label><input type='checkbox' id='cgv'> <span>J'accepte les <a href='/cgv' target='_blank'>conditions générales de vente</a>.</span></label>
        <label id='persoL' hidden><input type='checkbox' id='persoOk'> <span>Je sais qu'une housse avec prénom est personnalisée : elle ne peut pas être retournée, sauf défaut.</span></label></div>
      <button type='button' class='btn' id='payer' style='width:100%;justify-content:center' disabled>Calcul du total…</button>
      <p class='erreur' id='perr' role='alert'></p>
      <p class='aide'>Paiement sécurisé par Stripe. Vous recevez un e-mail de confirmation, puis le lien de suivi à l'expédition.</p>
    </section>
  </div>
</div>
<section><h2 style='font:400 clamp(26px,3vw,34px)/1.15 var(--titre);margin:10px 0 12px'>Dans sa chambre</h2><div class='simus'>
  <figure><img src='{escape(p['images']['chambre'])}' alt='{escape(p['alt']['chambre'])}' loading='lazy' width='1360' height='1050'><figcaption>Simulation : vue en chambre (sans prénom)</figcaption></figure>
  <figure><img src='{escape(p['images']['porte'])}' alt='{escape(p['alt']['porte'])}' loading='lazy' width='922' height='1350'><figcaption>Simulation : vue sur une porte (sans prénom)</figcaption></figure>
</div></section>
<section class='faq'><h2>Vos questions</h2>{faq}</section>
<section class='autres'><h2 style='font:400 clamp(24px,3vw,30px)/1.15 var(--titre);margin:10px 0 12px'>Autres décors</h2><ul class='grille'>{autres}</ul>
<p class='aide' style='margin-top:16px'><a id='retour' href='/creer'>Créer son livre</a> · <a href='/housses-de-porte'>Tous les décors</a></p></section>"""
    if not COMMANDES_OUVERTES:                      # formulaire retiré de la page (le script ne branche la commande que si #commande existe)
        corps = re.sub(r"    <section class='boite' id='commande'.*?</section>\n", "", corps, flags=re.S)
    donnees = json.dumps(p, ensure_ascii=False).replace("</", "<\\/")
    script = f"<script>window.HOUSSE = {donnees};</script><script src='/static/housses.js?v=2'></script>"
    import seo
    b = seo.base()
    ld = {"@context": "https://schema.org", "@type": "Product", "name": f"Housse de porte personnalisée « {d['nom']} »", "image": [b + p["images"]["decor"]],
          "description": d["description"], "brand": {"@type": "Brand", "name": "Mon Héros du Mois"},
          "offers": {"@type": "Offer", "price": f"{paiement.PRIX_HOUSSE / 100:.2f}", "priceCurrency": "EUR", "availability": "https://schema.org/" + ("MadeToOrder" if COMMANDES_OUVERTES else "OutOfStock"),
                     "url": f"{b}/housses-de-porte/{d['slug']}"}}
    return _page(f"Housse de porte {d['nom']} personnalisée", f"{d['description']} Avec son prénom si vous le souhaitez. {_eur(paiement.PRIX_HOUSSE)}.",
                 f"/housses-de-porte/{d['slug']}", corps, script, image=p["images"]["chambre"], ld=ld)
