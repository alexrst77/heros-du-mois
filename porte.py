# -*- coding: utf-8 -*-
"""« Sa porte magique » : housse de porte illustrée avec le prénom de l'enfant (aperçu, pas encore en vente).

Ce qui existe : la page /porte-magique (20 décors originaux, prénom posé en calque dans une zone prévue par décor,
essai sur la photo de sa propre porte, entièrement dans le navigateur) et une liste « Prévenez-moi » (e-mail seulement).
Ce qui n'existe pas encore, volontairement : prix, paiement, commande fabricant. Rien n'est vendu tant que le fabricant,
l'échantillon physique et les fichiers haute définition ne sont pas validés (voir porte-magique/STATUT dans LISEZ-MOI).
La page n'est pas indexée par Google tant que PORTE_EN_VENTE n'est pas à 1."""
import json, os, re, time, threading
from pathlib import Path
from flask import Blueprint, request, jsonify, Response, abort
import commandes as db

bp = Blueprint("porte", __name__)
RACINE = Path(__file__).resolve().parent
DECORS = RACINE / "static" / "porte" / "decors.json"
DOSSIER = db.DATA / "porte"
ATTENTE = DOSSIER / "attente.jsonl"
_lock = threading.Lock()
_vus = {}                                   # adresse IP -> horodatages récents (limite simple anti-abus)
EMAIL = re.compile(r"^[^@\s<>\"']{1,64}@[^@\s<>\"']{1,190}\.[a-zA-Z]{2,24}$")
MAX_PAR_HEURE = 5


def en_vente():
    return os.getenv("PORTE_EN_VENTE", "") == "1"


def decors():
    return json.loads(DECORS.read_text(encoding="utf-8"))


def _limite(ip):
    now = time.time()
    l = [t for t in _vus.get(ip, []) if now - t < 3600]
    if len(l) >= MAX_PAR_HEURE:
        _vus[ip] = l
        return True
    _vus[ip] = l + [now]
    return False


def inscrits():
    try:
        return [json.loads(x) for x in ATTENTE.read_text(encoding="utf-8").splitlines() if x.strip()]
    except OSError:
        return []


@bp.get("/porte-magique")
def page():
    import seo
    html = (RACINE / "static" / "porte.html").read_text(encoding="utf-8")
    robots = "index,follow" if en_vente() else "noindex"
    html = html.replace("__ROBOTS__", robots).replace("__PIED__", seo.pied())
    return Response(html, mimetype="text/html")


@bp.get("/api/porte/decors")
def api_decors():
    return jsonify(decors())


@bp.post("/api/porte/attente")
def attente():
    d = request.get_json(silent=True) or {}
    email = str(d.get("email") or "").strip().lower()
    if not EMAIL.match(email):
        return jsonify(erreur="Adresse e-mail invalide."), 400
    if not d.get("accord"):
        return jsonify(erreur="Merci d'accepter d'être prévenu par e-mail."), 400
    ids = {p["id"] for p in decors()["produits"]}
    decor = d.get("decor") if d.get("decor") in ids else None
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
    if _limite(ip):
        return jsonify(erreur="Trop de demandes, réessayez plus tard."), 429
    with _lock:
        if any(x["email"] == email for x in inscrits()):
            return jsonify(ok=True, deja=True)
        DOSSIER.mkdir(parents=True, exist_ok=True)
        with ATTENTE.open("a", encoding="utf-8") as f:     # ni prénom ni photo : uniquement l'e-mail et le décor préféré
            f.write(json.dumps({"email": email, "decor": decor, "cree": time.strftime("%Y-%m-%d %H:%M")}, ensure_ascii=False) + "\n")
    return jsonify(ok=True)


@bp.get("/api/porte/attente")
def liste_attente():
    import boutique
    if not boutique.admin_ok():
        abort(404)
    l = inscrits()
    par_decor = {}
    for x in l:
        par_decor[x["decor"] or "aucun"] = par_decor.get(x["decor"] or "aucun", 0) + 1
    return jsonify(total=len(l), par_decor=par_decor, inscrits=l)


@bp.delete("/api/porte/attente")
def oubli():
    """Droit à l'effacement : retire une adresse de la liste (depuis l'admin)."""
    import boutique
    if not boutique.admin_ok():
        abort(404)
    email = str((request.get_json(silent=True) or {}).get("email") or "").strip().lower()
    with _lock:
        l = [x for x in inscrits() if x["email"] != email]
        DOSSIER.mkdir(parents=True, exist_ok=True)
        ATTENTE.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in l), encoding="utf-8")
    return jsonify(ok=True, total=len(l))
