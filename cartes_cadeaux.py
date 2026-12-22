"""Cartes cadeaux — préparées le 22/12/2026. DÉSACTIVÉES tant que CARTES_CADEAUX=1 n'est pas réglé dans Railway.

- Alex émet une carte depuis l'admin : montant, de la part de, pour, message. Code unique (MHM-XXXX-XXXX, sans lettres
  ambiguës) et page imprimable /carte-cadeau/<jeton> à offrir.
- Le client saisit le code dans le champ « code promo » au paiement : le montant est déduit du total (livraison comprise),
  dans la limite du solde. Le solde est réservé à la création de la commande, consommé au paiement, et rendu si la
  commande n'est pas payée sous 24 h (ou annulée).
- Suivi : solde, utilisations (commande, montant, date), annulation par l'admin, export CSV.
- Pas de vente en ligne de cartes pour l'instant : le traitement comptable (TVA à l'utilisation pour un bon polyvalent)
  et la durée de validité sont à valider par Alex ou son comptable avant de l'ouvrir.
"""
import csv
import io
import os
import re
import secrets
import time

from flask import Blueprint, Response, abort, jsonify, request

import commandes as db

bp = Blueprint("cartes_cadeaux", __name__)
ALPHA = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_OK = re.compile(r"^MHM-[A-Z2-9]{4}-[A-Z2-9]{4}$")
RESERVE_H = 24


def actif():
    return os.getenv("CARTES_CADEAUX") == "1"


def validite_mois():
    return int(os.getenv("CARTE_VALIDITE_MOIS", "12"))


def _init():
    with db._lock, db._db() as c:
        c.executescript("""
create table if not exists cartes (code text primary key, jeton text unique, montant integer, solde integer, de text, pour text,
    message text, email text, statut text, cree real, expire real, source text, note text);
create table if not exists cartes_usages (id integer primary key autoincrement, code text, commande text, montant integer, statut text, quand real);
""")


def norm(code):
    c = re.sub(r"[^A-Za-z0-9]", "", str(code or "")).upper()
    return f"MHM-{c[3:7]}-{c[7:11]}" if c.startswith("MHM") and len(c) == 11 else str(code or "").strip().upper()


def est_code(code):
    return bool(CODE_OK.match(norm(code)))


def _liberer_perimees():
    with db._db() as c:
        rs = [dict(r) for r in c.execute("select * from cartes_usages where statut='reserve' and quand < ?", (time.time() - RESERVE_H * 3600,))]
    for u in rs:
        o = db.get(u["commande"])
        if not o or o["statut"] in ("attente_paiement", "erreur", "annulee"):
            liberer(u["commande"])


def lire(code):
    _init()
    _liberer_perimees()
    with db._db() as c:
        r = c.execute("select * from cartes where code=?", (norm(code),)).fetchone()
    return dict(r) if r else None


def utilisable(code):
    """(carte, message d'erreur)."""
    if not actif():
        return None, "Les cartes cadeaux ne sont pas encore acceptées."
    k = lire(code)
    if not k:
        return None, "Cette carte cadeau n'existe pas."
    if k["statut"] == "annulee":
        return None, "Cette carte cadeau a été annulée."
    if k["expire"] and time.time() > k["expire"]:
        return None, "Cette carte cadeau a expiré."
    if k["solde"] <= 0:
        return None, "Cette carte cadeau est entièrement utilisée."
    return k, None


def deduction(code, du):
    """Montant déduit d'un total `du` (centimes), sans rien réserver."""
    k, err = utilisable(code)
    return (0, err) if err else (min(int(du), int(k["solde"])), None)


def reserver(code, commande, du):
    """Réserve le montant sur la carte pour cette commande (atomique). Renvoie le montant réservé."""
    code = norm(code)
    with db._lock, db._db() as c:
        k = c.execute("select * from cartes where code=?", (code,)).fetchone()
        if not k or k["statut"] == "annulee" or (k["expire"] and time.time() > k["expire"]) or k["solde"] <= 0:
            return 0
        m = min(int(du), int(k["solde"]))
        c.execute("update cartes set solde=solde-? where code=? and solde>=?", (m, code, m))
        c.execute("insert into cartes_usages (code, commande, montant, statut, quand) values (?,?,?,?,?)", (code, commande, m, "reserve", time.time()))
    return m


def consommer(commande):
    with db._lock, db._db() as c:
        c.execute("update cartes_usages set statut='utilise', quand=? where commande=? and statut='reserve'", (time.time(), commande))
        for r in c.execute("select distinct code from cartes_usages where commande=?", (commande,)).fetchall():
            c.execute("update cartes set statut='epuisee' where code=? and solde<=0 and statut='active'", (r["code"],))


def liberer(commande):
    with db._lock, db._db() as c:
        for u in c.execute("select * from cartes_usages where commande=? and statut='reserve'", (commande,)).fetchall():
            c.execute("update cartes set solde=solde+? where code=?", (u["montant"], u["code"]))
            c.execute("update cartes_usages set statut='libere', quand=? where id=?", (time.time(), u["id"]))


# ------------------------------------------------------------------ public
@bp.get("/api/carte-cadeau")
def api_solde():
    """Vérification d'une carte (code complet obligatoire ; limité pour éviter de deviner des codes)."""
    import boutique as B
    if not B.limite(f"carte:{request.headers.get('X-Forwarded-For', request.remote_addr)}", 20, 3600):
        return jsonify(erreur="Trop d'essais, réessayez plus tard."), 429
    k, err = utilisable(request.args.get("code"))
    if err:
        return jsonify(erreur=err), 404
    return jsonify(code=k["code"], solde=k["solde"], expire=k["expire"])


@bp.get("/carte-cadeau/<jeton>")
def page_carte(jeton):
    """Carte à offrir (imprimable). Accessible seulement avec le lien secret donné à l'acheteur."""
    _init()
    with db._db() as c:
        k = c.execute("select * from cartes where jeton=?", (jeton,)).fetchone()
    if not k:
        abort(404)
    from html import escape
    e = lambda x: f"{x / 100:.2f} €".replace(".", ",").replace(",00", "")
    exp = time.strftime("%d/%m/%Y", time.localtime(k["expire"])) if k["expire"] else ""
    html = f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>Carte cadeau – Mon Héros du Mois</title><link rel="stylesheet" href="/static/theme.css">
<style>body{{background:var(--ciel)}}.carte{{max-width:560px;margin:30px auto;background:var(--papier);border:2px solid var(--encre);border-radius:26px;box-shadow:10px 10px 0 var(--luciole);padding:30px 26px;text-align:center}}
.carte img{{width:220px}}.m{{font:400 56px/1 var(--titre);margin:16px 0}}.code{{font:800 24px/1 ui-monospace,monospace;letter-spacing:2px;background:#fff;border:1px dashed var(--encre);border-radius:12px;padding:12px;display:inline-block}}
.msg{{font-size:18px;margin:18px 0;white-space:pre-line}}@media print{{.pas{{display:none}}body{{background:#fff}}}}</style></head>
<body><div class="carte"><img src="/static/marque/logo-h.webp" alt="Mon Héros du Mois">
<p style="font-weight:800;letter-spacing:1px;text-transform:uppercase;margin:12px 0 0">Carte cadeau</p>
{f"<p>Pour <b>{escape(k['pour'])}</b></p>" if k['pour'] else ''}<p class="m">{e(k['montant'])}</p>
{f"<p class='msg'>{escape(k['message'])}</p>" if k['message'] else ''}{f"<p>De la part de <b>{escape(k['de'])}</b></p>" if k['de'] else ''}
<p>Pour créer son livre personnalisé sur <b>monherosdumois.fr</b>, saisissez ce code au moment du paiement :</p><p class="code">{escape(k['code'])}</p>
<p style="font-size:14px;color:var(--encre-2)">{('Valable jusqu’au ' + exp + '. ') if exp else ''}Utilisable en une ou plusieurs fois.</p>
<p class="pas"><button class="btn" onclick="print()">Imprimer</button></p></div></body></html>"""
    r = Response(html, mimetype="text/html")
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    r.headers["Cache-Control"] = "private, no-store"
    return r


# ------------------------------------------------------------------ admin
def _admin():
    import boutique as B
    if not B.admin_ok():
        abort(403)


def creer(montant, de="", pour="", message="", email="", source="admin", note=""):
    _init()
    for _ in range(20):
        code = "MHM-" + "".join(secrets.choice(ALPHA) for _ in range(4)) + "-" + "".join(secrets.choice(ALPHA) for _ in range(4))
        try:
            with db._lock, db._db() as c:
                c.execute("insert into cartes values (?,?,?,?,?,?,?,?,?,?,?,?,?)", (code, secrets.token_urlsafe(16), montant, montant, de[:60], pour[:60], message[:400],
                                                                                   email[:190], "active", time.time(), time.time() + validite_mois() * 30.44 * 86400, source, note[:200]))
            return lire(code)
        except Exception:
            continue
    raise RuntimeError("code non généré")


@bp.get("/admin/api/cartes")
def admin_liste():
    _admin()
    _init()
    _liberer_perimees()
    with db._db() as c:
        ks = [dict(r) for r in c.execute("select * from cartes order by cree desc limit 500")]
        for k in ks:
            k["usages"] = [dict(u) for u in c.execute("select commande, montant, statut, quand from cartes_usages where code=? order by quand", (k["code"],))]
    return jsonify(actif=actif(), validite_mois=validite_mois(), cartes=ks)


@bp.post("/admin/api/cartes")
def admin_creer():
    _admin()
    d = request.get_json(force=True, silent=True) or {}
    try:
        m = round(float(str(d.get("montant") or "0").replace(",", ".")) * 100)
    except ValueError:
        return jsonify(erreur="Montant invalide."), 400
    if not 500 <= m <= 50000:
        return jsonify(erreur="Montant entre 5 € et 500 €."), 400
    k = creer(m, str(d.get("de") or ""), str(d.get("pour") or ""), str(d.get("message") or ""), str(d.get("email") or ""), "admin", str(d.get("note") or ""))
    import boutique as B
    return jsonify(ok=True, code=k["code"], lien=f"{B.base_url()}/carte-cadeau/{k['jeton']}")


@bp.post("/admin/api/cartes/<code>/annuler")
def admin_annuler(code):
    _admin()
    _init()
    with db._lock, db._db() as c:
        c.execute("update cartes set statut='annulee' where code=?", (norm(code),))
    return jsonify(ok=True)


@bp.get("/admin/api/cartes.csv")
def admin_csv():
    _admin()
    _init()
    f = io.StringIO()
    w = csv.writer(f, delimiter=";")
    w.writerow(["code", "cree", "montant_eur", "solde_eur", "statut", "pour", "de", "expire", "utilisations"])
    with db._db() as c:
        for k in c.execute("select * from cartes order by cree"):
            us = c.execute("select commande, montant, statut from cartes_usages where code=?", (k["code"],)).fetchall()
            w.writerow([k["code"], time.strftime("%Y-%m-%d", time.localtime(k["cree"])), f"{k['montant'] / 100:.2f}".replace(".", ","),
                        f"{k['solde'] / 100:.2f}".replace(".", ","), k["statut"], k["pour"], k["de"],
                        time.strftime("%Y-%m-%d", time.localtime(k["expire"])) if k["expire"] else "",
                        " | ".join(f"{u['commande']} {u['montant'] / 100:.2f} {u['statut']}" for u in us)])
    return Response("\ufeff" + f.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=cartes-cadeaux.csv"})
