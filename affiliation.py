"""Partenaires (affiliation et parrainage) — préparé le 22/12/2026, AUCUN paiement automatique.

Principe (simple et vérifiable) :
- Chaque partenaire a un code unique (ex. MILO10) et un lien /p/<code>. Le lien compte le clic, puis ouvre le site avec le
  code promo pré-rempli. La vente est attribuée au partenaire seulement si la commande payée porte son code : le client voit
  le code, rien n'est suivi à son insu (pas de cookie publicitaire).
- Remise client (0 à 50 %) et taux de commission configurables par partenaire, depuis l'admin.
- Commission calculée sur le montant payé HORS livraison, à la confirmation du paiement, « en attente ».
  Alex la valide (ou la refuse) après le délai de sécurité ; une commande annulée annule la commission. « Payée » est
  seulement un marquage, fait à la main par Alex après un virement qu'il décide lui-même.
- Clics : comptés seulement avec l'accord du visiteur (suivi.accord) ; les ventes, liées au code promo, n'en dépendent pas.
- Anti-abus : clics dédupliqués (empreinte anonyme par jour, sans IP stockée), pas de commission si l'acheteur est le
  partenaire lui-même, codes réservés, partenaire désactivable, tableau de bord partenaire en lecture seule sans données clients.
"""
import csv
import hashlib
import io
import os
import re
import secrets
import time

from flask import Blueprint, Response, abort, jsonify, redirect, request

import commandes as db

bp = Blueprint("affiliation", __name__)
CODE_OK = re.compile(r"^[A-Z0-9]{3,20}$")
DELAI_VALIDATION_JOURS = int(os.getenv("AFFIL_DELAI_JOURS", "30"))      # au plus tôt, après rétractation et réception


def _init():
    with db._lock, db._db() as c:
        c.executescript("""
create table if not exists affilies (id text primary key, nom text, email text, code text unique, taux real, remise integer,
    actif integer, jeton text, cree real, notes text);
create table if not exists affil_clics (id integer primary key autoincrement, affilie_id text, quand real, empreinte text, page text);
create table if not exists affil_ventes (commande text primary key, affilie_id text, code text, base integer, commission integer,
    statut text, motif text, cree real, maj real);
""")


def _admin():
    import boutique as B
    if not B.admin_ok():
        abort(403)


def actifs():
    """{CODE: remise %} des partenaires actifs (lu par paiement.promos)."""
    try:
        _init()
        with db._db() as c:
            return {r["code"]: int(r["remise"] or 0) for r in c.execute("select code, remise from affilies where actif=1")}
    except Exception:
        return {}


def par_code(code):
    _init()
    with db._db() as c:
        r = c.execute("select * from affilies where code=?", (str(code or "").upper(),)).fetchone()
    return dict(r) if r else None


# ------------------------------------------------------------------ lien partenaire
def noter_clic(code, page="/"):
    """Compte le clic d'un visiteur ayant accepté la mesure (une fois par jour et par partenaire)."""
    import suivi
    a = par_code(code) if suivi.accord() else None
    if not a or not a["actif"]:
        return
    jour = time.strftime("%Y-%m-%d")
    brut = f"{request.headers.get('X-Forwarded-For', request.remote_addr or '')}|{request.headers.get('User-Agent', '')}|{jour}|{a['id']}"
    emp = hashlib.sha256((os.getenv("SECRET_KEY", "mhm") + brut).encode()).hexdigest()[:24]      # anonyme, change chaque jour
    with db._lock, db._db() as c:
        if not c.execute("select 1 from affil_clics where affilie_id=? and empreinte=?", (a["id"], emp)).fetchone():
            c.execute("insert into affil_clics (affilie_id, quand, empreinte, page) values (?,?,?,?)", (a["id"], time.time(), emp, page[:80]))


@bp.get("/p/<code>")
def lien(code):
    a = par_code(code)
    if not a or not a["actif"]:
        return redirect("/", 302)
    page = request.args.get("vers") or "/"
    if not page.startswith("/") or page.startswith("//"):
        page = "/"
    noter_clic(code, page)
    sep = "&" if "?" in page else "?"
    return redirect(f"{page}{sep}promo={a['code']}", 302)


# ------------------------------------------------------------------ ventes
def apres_paiement(oid):
    """Commande payée : si elle porte un code partenaire, la commission est créée « en attente »."""
    import boutique as B
    import paiement
    try:
        o = db.get(oid)
        if not o:
            return
        code = (B.load_book(o["origine"] or oid)[0].get("code_promo") or "").upper()
        a = par_code(code) if code else None
        if not a:
            return
        with db._db() as c:
            if c.execute("select 1 from affil_ventes where commande=?", (oid,)).fetchone():
                return
        port = 0
        try:                                          # livraison exclue de la base de commission
            import json
            lignes = json.loads((B.STORE / (o["origine"] or oid) / "livre.json").read_text(encoding="utf-8")).get("lignes") or []
            port = sum(int(l[1]) * int(l[2]) for l in lignes if len(l) > 3 and l[3] == "port")
        except Exception:
            pass
        base = max(0, int(o["montant"] or 0) - port)
        statut, motif = "en_attente", None
        if (o.get("email") or "").strip().lower() == (a["email"] or "").strip().lower():
            statut, motif = "refusee", "achat du partenaire lui-même"
        com = round(base * float(a["taux"] or 0) / 100)
        with db._lock, db._db() as c:
            c.execute("insert or ignore into affil_ventes values (?,?,?,?,?,?,?,?,?)", (oid, a["id"], code, base, com, statut, motif, time.time(), time.time()))
        B.log(f"commande {oid} : vente partenaire {a['nom']} ({code}), commission {com / 100:.2f} € {statut}")
    except Exception as e:
        print("affiliation : vente non notée", oid, e)


def annuler_si_besoin():
    """Commandes annulées : la commission liée est annulée (appelé à chaque lecture du tableau)."""
    _init()
    with db._db() as c:
        rows = [dict(r) for r in c.execute("select commande from affil_ventes where statut in ('en_attente','validee')")]
    for r in rows:
        o = db.get(r["commande"])
        if not o or o["statut"] in ("annulee", "remboursee"):
            with db._lock, db._db() as c:
                c.execute("update affil_ventes set statut='annulee', motif='commande annulée ou remboursée', maj=? where commande=?", (time.time(), r["commande"]))


def stats(affilie_id=None, depuis=None):
    _init()
    annuler_si_besoin()
    q, args = "select * from affilies", ()
    if affilie_id:
        q, args = q + " where id=?", (affilie_id,)
    out = []
    with db._db() as c:
        for a in [dict(r) for r in c.execute(q + " order by cree", args)]:
            cl = c.execute("select count(*) from affil_clics where affilie_id=? and quand>=?", (a["id"], depuis or 0)).fetchone()[0]
            vs = [dict(r) for r in c.execute("select * from affil_ventes where affilie_id=? and cree>=? order by cree desc", (a["id"], depuis or 0))]
            som = lambda st: sum(v["commission"] for v in vs if v["statut"] == st)
            out.append(dict(a, clics=cl, ventes=len([v for v in vs if v["statut"] not in ("annulee", "refusee")]),
                            ca=sum(v["base"] for v in vs if v["statut"] not in ("annulee", "refusee")),
                            en_attente=som("en_attente"), validee=som("validee"), payee=som("payee"),
                            conversion=round(100 * len([v for v in vs if v["statut"] not in ("annulee", "refusee")]) / cl, 1) if cl else None,
                            lignes=vs))
    return out


# ------------------------------------------------------------------ admin
@bp.get("/admin/api/affilies")
def admin_liste():
    _admin()
    return jsonify(affilies=stats(), delai=DELAI_VALIDATION_JOURS)


@bp.post("/admin/api/affilies")
def admin_creer():
    _admin()
    _init()
    d = request.get_json(force=True, silent=True) or {}
    nom = str(d.get("nom") or "").strip()[:80]
    code = re.sub(r"\s+", "", str(d.get("code") or "")).upper()[:20]
    try:
        taux = float(d.get("taux") if d.get("taux") not in (None, "") else -1)
        remise = int(d.get("remise") or 0)
    except (TypeError, ValueError):
        return jsonify(erreur="Taux ou remise invalide."), 400
    if not nom or not CODE_OK.match(code):
        return jsonify(erreur="Nom obligatoire ; code de 3 à 20 lettres ou chiffres, sans espace."), 400
    if not (0 <= taux <= 50) or not (0 <= remise <= 50):
        return jsonify(erreur="Commission et remise : entre 0 et 50 %."), 400
    import paiement
    if code in {k for k in paiement.promos_env()}:
        return jsonify(erreur="Ce code existe déjà comme code promo du site."), 400
    aid = secrets.token_hex(5)
    try:
        with db._lock, db._db() as c:
            c.execute("insert into affilies values (?,?,?,?,?,?,?,?,?,?)", (aid, nom, str(d.get("email") or "").strip().lower()[:190], code, taux, remise, 1,
                                                                            secrets.token_urlsafe(18), time.time(), str(d.get("notes") or "")[:300]))
    except Exception:
        return jsonify(erreur="Ce code est déjà pris."), 400
    return jsonify(ok=True, id=aid)


@bp.post("/admin/api/affilies/<aid>/<action>")
def admin_action(aid, action):
    _admin()
    _init()
    d = request.get_json(force=True, silent=True) or {}
    with db._lock, db._db() as c:
        if action in ("activer", "desactiver"):
            c.execute("update affilies set actif=? where id=?", (1 if action == "activer" else 0, aid))
        elif action == "reglages":
            try:
                taux, remise = float(d.get("taux")), int(d.get("remise"))
            except (TypeError, ValueError):
                return jsonify(erreur="Valeurs invalides."), 400
            if not (0 <= taux <= 50 and 0 <= remise <= 50):
                return jsonify(erreur="Entre 0 et 50 %."), 400
            c.execute("update affilies set taux=?, remise=? where id=?", (taux, remise, aid))
        elif action in ("valider", "refuser", "payee"):
            cmd = str(d.get("commande") or "")
            v = c.execute("select * from affil_ventes where commande=? and affilie_id=?", (cmd, aid)).fetchone()
            if not v:
                return jsonify(erreur="Vente introuvable."), 404
            if action == "valider":
                if v["statut"] != "en_attente":
                    return jsonify(erreur="Seule une commission en attente se valide."), 400
                if time.time() - v["cree"] < DELAI_VALIDATION_JOURS * 86400 and not d.get("forcer"):
                    return jsonify(erreur=f"Délai de sécurité : validation possible {DELAI_VALIDATION_JOURS} jours après la vente."), 400
            if action == "payee" and v["statut"] != "validee":
                return jsonify(erreur="Seule une commission validée peut être marquée payée."), 400
            st = {"valider": "validee", "refuser": "refusee", "payee": "payee"}[action]
            c.execute("update affil_ventes set statut=?, motif=?, maj=? where commande=?", (st, str(d.get("motif") or "")[:200] or None, time.time(), cmd))
        else:
            abort(404)
    return jsonify(ok=True)


def _csv(rows, cols):
    f = io.StringIO()
    w = csv.writer(f, delimiter=";")
    w.writerow(cols)
    for r in rows:
        w.writerow([r.get(k, "") for k in cols])
    return Response("\ufeff" + f.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=partenaires.csv"})


@bp.get("/admin/api/affilies.csv")
def admin_csv():
    _admin()
    rows = []
    for a in stats():
        for v in a["lignes"]:
            rows.append({"partenaire": a["nom"], "code": a["code"], "commande": v["commande"], "date": time.strftime("%Y-%m-%d", time.localtime(v["cree"])),
                         "montant_hors_livraison_eur": f"{v['base'] / 100:.2f}".replace(".", ","), "taux_pct": a["taux"],
                         "commission_eur": f"{v['commission'] / 100:.2f}".replace(".", ","), "statut": v["statut"], "motif": v.get("motif") or ""})
        if not a["lignes"]:
            rows.append({"partenaire": a["nom"], "code": a["code"], "commande": "", "date": "", "montant_hors_livraison_eur": "", "taux_pct": a["taux"],
                         "commission_eur": "", "statut": f"{a['clics']} clic(s), aucune vente", "motif": ""})
    return _csv(rows, ["partenaire", "code", "commande", "date", "montant_hors_livraison_eur", "taux_pct", "commission_eur", "statut", "motif"])


# ------------------------------------------------------------------ tableau de bord partenaire (lecture seule)
@bp.get("/partenaire/<jeton>")
def tableau_partenaire(jeton):
    _init()
    with db._db() as c:
        a = c.execute("select * from affilies where jeton=?", (jeton,)).fetchone()
    if not a:
        abort(404)
    s = stats(a["id"])[0]
    from html import escape
    import boutique as B
    e = lambda x: f"{x / 100:.2f} €".replace(".", ",")
    lignes = "".join(f"<tr><td>{time.strftime('%d/%m/%Y', time.localtime(v['cree']))}</td><td>{e(v['base'])}</td><td>{e(v['commission'])}</td><td>{escape(v['statut'].replace('_', ' '))}</td></tr>"
                     for v in s["lignes"]) or "<tr><td colspan='4'>Aucune vente pour l'instant.</td></tr>"
    html = f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>Espace partenaire – Mon Héros du Mois</title><link rel="stylesheet" href="/static/theme.css">
<style>body{{background:var(--ciel)}}main{{max-width:760px;margin:0 auto;padding:24px 16px}}table{{width:100%;border-collapse:collapse;background:#fff;border-radius:12px;overflow:hidden}}
td,th{{padding:10px;border-bottom:1px solid var(--trait);text-align:left;font-size:15px}}.k{{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin:18px 0}}
.k div{{background:#fff;border:1px solid var(--trait);border-radius:14px;padding:14px}}.k b{{display:block;font-size:24px}}code{{background:#fff;padding:3px 8px;border-radius:6px}}</style></head>
<body><main><h1 style="font:400 32px var(--titre)">Bonjour {escape(a['nom'])}</h1>
<p>Votre lien : <code>{escape(B.base_url())}/p/{escape(a['code'])}</code> · votre code : <code>{escape(a['code'])}</code>{f" ({a['remise']} % de remise pour vos contacts)" if a['remise'] else ''}</p>
<div class="k"><div>Clics mesurés<b>{s['clics']}</b></div><div>Ventes<b>{s['ventes']}</b></div><div>En attente<b>{e(s['en_attente'])}</b></div><div>Validées<b>{e(s['validee'])}</b></div><div>Payées<b>{e(s['payee'])}</b></div></div>
<p style="font-size:14px">Commission : {a['taux']:g} % du montant payé hors livraison. Elle est validée par Mon Héros du Mois au plus tôt {DELAI_VALIDATION_JOURS} jours après la vente ; une commande annulée ou remboursée n'ouvre pas droit à commission.</p>
<table><tr><th>Date</th><th>Montant (hors livraison)</th><th>Commission</th><th>Statut</th></tr>{lignes}</table></main></body></html>"""
    r = Response(html, mimetype="text/html")
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    r.headers["Cache-Control"] = "private, no-store"
    return r
