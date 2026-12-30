"""Tableau de bord commercial (admin) + export CSV pour Milo — 22/12/2026.

Toutes les valeurs viennent des tables du site. Ce qui est estimé est marqué « estimé » :
- visiteurs : parcours anonymes mesurés par le site (mesure interne, seulement les visiteurs qui l'ont acceptée) ;
- coût IA : dépenses réelles enregistrées (budget.py), converties en euros au taux EUR_PAR_USD (estimé) ;
- coût de fabrication : devis Lulu/Printful enregistrés à l'envoi quand ils existent, sinon non compté (signalé) ;
- marge estimée : encaissé – coût IA – fabrication connue (hors frais Stripe et TVA, non déduits).
"""
import csv
import io
import os
import re
import time

from flask import Blueprint, Response, abort, jsonify, request

import commandes as db

bp = Blueprint("pilotage", __name__)
PAYEES = ("payee", "generation", "a_verifier", "erreur", "envoyee_impression", "expediee", "attente_fete", "housse_a_commander")

# Depuis cette date (30/12/2026), le créateur pas à pas envoie ses étapes au suivi des visiteurs : ses brouillons sont déjà dans
# « parcours ». Les brouillons plus anciens restent comptés à part, sinon ils seraient perdus ; les récents, sinon comptés deux fois.
LIAISON_CREATEUR = 1798646511


def _admin():
    import boutique as B
    if not B.admin_ok():
        abort(403)


def _eur_usd():
    try:
        return float(os.getenv("EUR_PAR_USD", "0.92"))
    except ValueError:
        return 0.92


def _montant_txt(t):
    m = re.search(r"(\d+[.,]\d+)", str(t or ""))
    return float(m.group(1).replace(",", ".")) if m else None


def calculer(jours=30, maintenant=None):
    import budget
    fin = maintenant or time.time()
    debut = fin - jours * 86400
    with db._db() as c:
        vis = [dict(r) for r in c.execute("select etape, apercu, source, mobile, commande, premiere from parcours where derniere >= ?", (debut,))]
        try:
            ap = [dict(r) for r in c.execute("select statut, cout, produit from apercus where cree >= ?", (debut,))]
        except Exception:
            ap = []
        try:
            proj = [dict(r) for r in c.execute("select statut, etape from projets where cree >= ? and cree < ?", (debut, LIAISON_CREATEUR))]
        except Exception:
            proj = []
        try:
            aff = [dict(r) for r in c.execute("select a.nom, a.code, count(v.commande) n, coalesce(sum(v.base),0) ca, coalesce(sum(v.commission),0) com "
                                               "from affilies a left join affil_ventes v on v.affilie_id=a.id and v.cree>=? and v.statut not in ('annulee','refusee') "
                                               "group by a.id", (debut,))]
        except Exception:
            aff = []
    tous = db.lister(100000)
    origines = {}
    for x in tous:
        origines.setdefault(x["origine"] or x["id"], []).append(x)
    tetes = [o for o in tous if (o["origine"] or o["id"]) == o["id"] and o["cree"] >= debut and not (o["formule"] or "").startswith("essai")]
    payees = [o for o in tetes if o["statut"] in PAYEES or any(x["statut"] in PAYEES for x in origines.get(o["id"], []))]
    abandons = [o for o in tetes if o["statut"] == "attente_paiement" and fin - o["cree"] > 2 * 3600]
    ca = sum(o["montant"] or 0 for o in payees)
    # coûts IA réels (dollars) sur la période, toutes étapes (aperçus compris)
    ia_usd = 0.0
    try:
        with budget._db() as b:
            r = b.execute("select coalesce(sum(coalesce(reel, 0)), 0) from appels_api where cree >= ?", (debut,)).fetchone()
            ia_usd = float(r[0] or 0)
    except Exception:
        ia_usd = float(sum(a.get("cout") or 0 for a in ap))
    fab = 0.0
    fab_connue = 0
    for o in payees:
        cs = [_montant_txt(x.get("lulu_cout")) for x in origines.get(o["id"], []) if x.get("lulu_cout")]
        cs = [v for v in cs if v]
        if cs:
            fab += sum(cs); fab_connue += 1
    par_produit = {}
    for o in tetes:
        p = par_produit.setdefault(o["formule"], {"commandes": 0, "payees": 0, "ca": 0})
        p["commandes"] += 1
        if o in payees:
            p["payees"] += 1; p["ca"] += o["montant"] or 0
    sources = {}
    for v in vis:
        s = sources.setdefault(v["source"] or "direct", {"visiteurs": 0, "paiement": 0, "paye": 0})
        s["visiteurs"] += 1
        if v["etape"] >= 5:
            s["paiement"] += 1
        o = db.get(v["commande"]) if v["commande"] else None
        if o and (o["statut"] in PAYEES):
            s["paye"] += 1
    ia_eur = ia_usd * _eur_usd()
    return {
        "periode_jours": jours, "debut": debut, "fin": fin,
        "visiteurs": len(vis), "visiteurs_mobile": sum(1 for v in vis if v["mobile"]),
        "creations_commencees": sum(1 for v in vis if v["etape"] >= 1) + sum(1 for p in proj),
        "creations_terminees": sum(1 for v in vis if v["etape"] >= 3) + sum(1 for p in proj if p["etape"] == "recap" or p["statut"] != "brouillon"),
        "apercus_demandes": len(ap), "apercus_prets": sum(1 for a in ap if a["statut"] == "pret"),
        "paiements_lances": len(tetes), "paniers_abandonnes": len(abandons), "commandes_payees": len(payees),
        "chiffre_affaires": ca, "panier_moyen": round(ca / len(payees)) if payees else 0,
        "cout_ia_usd": round(ia_usd, 2), "cout_ia_eur_estime": round(ia_eur, 2),
        "cout_fabrication_eur_connu": round(fab, 2), "commandes_avec_cout_fabrication": fab_connue,
        "marge_estimee_eur": round(ca / 100 - ia_eur - fab, 2),
        "conversion_visiteur_commande_pct": round(100 * sum(s["paye"] for s in sources.values()) / len(vis), 2) if vis else None,
        "par_produit": par_produit, "sources": sources, "partenaires": aff,
        "notes": ["Visiteurs, créations et sources : mesure interne, seulement les visiteurs qui l'ont acceptée (depuis le 30/12/2026 ; avant, tous étaient comptés). Les commandes et le chiffre d'affaires sont toujours complets.",
                  "Conversion : visiteurs mesurés ayant payé, sur visiteurs mesurés.",
                  f"Coût IA en euros estimé au taux {_eur_usd()} € pour 1 $ (variable EUR_PAR_USD).",
                  "Marge estimée hors frais Stripe et hors TVA ; fabrication comptée seulement quand le devis de l'imprimeur est enregistré."],
    }


@bp.get("/admin/api/pilotage")
def api():
    _admin()
    try:
        j = max(1, min(400, int(request.args.get("jours") or 30)))
    except ValueError:
        j = 30
    return jsonify(calculer(j))


@bp.get("/admin/api/pilotage.csv")
def csv_jours():
    """Un jour par ligne sur la période : export exploitable dans un tableur (séparateur « ; », virgule décimale)."""
    _admin()
    try:
        j = max(1, min(400, int(request.args.get("jours") or 30)))
    except ValueError:
        j = 30
    fin = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d")) + 86400
    f = io.StringIO()
    w = csv.writer(f, delimiter=";")
    cols = ["jour", "visiteurs", "creations_commencees", "creations_terminees", "apercus_demandes", "paiements_lances", "paniers_abandonnes",
            "commandes_payees", "chiffre_affaires_eur", "panier_moyen_eur", "cout_ia_eur_estime", "cout_fabrication_eur_connu", "marge_estimee_eur"]
    w.writerow(cols)
    eur = lambda c: f"{c / 100:.2f}".replace(".", ",")
    num = lambda x: f"{x:.2f}".replace(".", ",")
    for i in range(j, 0, -1):
        d = calculer(1, maintenant=fin - (i - 1) * 86400)
        w.writerow([time.strftime("%Y-%m-%d", time.localtime(d["debut"])), d["visiteurs"], d["creations_commencees"], d["creations_terminees"],
                    d["apercus_demandes"], d["paiements_lances"], d["paniers_abandonnes"], d["commandes_payees"], eur(d["chiffre_affaires"]),
                    eur(d["panier_moyen"]), num(d["cout_ia_eur_estime"]), num(d["cout_fabrication_eur_connu"]), num(d["marge_estimee_eur"])])
    return Response("\ufeff" + f.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename=pilotage-{j}j.csv"})
