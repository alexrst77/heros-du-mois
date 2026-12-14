# -*- coding: utf-8 -*-
"""Comptes clients (facultatifs : la commande en invité reste la voie par défaut).

- Connexion sans mot de passe : lien magique envoyé par e-mail (30 min, usage unique), ou « Continuer avec Google »
  (Google Identity Services ; actif seulement si GOOGLE_CLIENT_ID est réglé dans Railway).
- Session : cookie HttpOnly aléatoire (90 jours) ; seul son empreinte SHA-256 est stockée.
- Mon compte : héros enregistrés (configuration de l'éditeur, sans aucune photo) et commandes (même e-mail ou passées connecté).
- Suppression du compte à la demande (les commandes et factures restent : obligations légales)."""
import os, re, json, time, secrets, hashlib, urllib.request, urllib.parse
from flask import Blueprint, request, jsonify, redirect, make_response, abort
import commandes as db

bp = Blueprint("comptes", __name__)
COOKIE = "mhm_session"
DUREE = 90 * 86400
LIEN_MIN = 30
MAX_HEROS = 12
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[a-z]{2,}$", re.I)

SCHEMA = """
create table if not exists clients (id text primary key, email text unique, nom text, google_sub text, cree real, vu real, adresse text);
create table if not exists sessions (empreinte text primary key, client_id text, expire real);
create table if not exists liens (empreinte text primary key, email text, expire real, utilise real, suite text);
create table if not exists heros (id text primary key, client_id text, nom text, etat text, apercu text, cree real, maj real);
create table if not exists heros_importes (origine text primary key, quand real);
"""
with db._db() as _c:
    _c.executescript(SCHEMA)


def _h(t):
    return hashlib.sha256(t.encode()).hexdigest()


def _row(r):
    return dict(r) if r else None


def google_id():
    return os.getenv("GOOGLE_CLIENT_ID", "").strip()


# ------------------------------------------------------------------ clients et sessions
def client_par_email(email, creer=True, nom=None):
    email = email.strip().lower()
    with db._lock, db._db() as c:
        r = c.execute("select * from clients where email=?", (email,)).fetchone()
        if r or not creer:
            return _row(r)
        cid = secrets.token_hex(8)
        c.execute("insert into clients (id, email, nom, cree, vu) values (?,?,?,?,?)", (cid, email, (nom or "")[:80], time.time(), time.time()))
        return _row(c.execute("select * from clients where id=?", (cid,)).fetchone())


def ouvrir_session(resp, client_id):
    t = secrets.token_urlsafe(32)
    with db._lock, db._db() as c:
        c.execute("insert into sessions values (?,?,?)", (_h(t), client_id, time.time() + DUREE))
        c.execute("update clients set vu=? where id=?", (time.time(), client_id))
        c.execute("delete from sessions where expire < ?", (time.time(),))
    resp.set_cookie(COOKIE, t, max_age=DUREE, httponly=True, samesite="Lax", secure=request.is_secure or request.headers.get("X-Forwarded-Proto") == "https")
    return resp


def client_courant():
    """Client connecté (ou None). Jamais d'erreur : un cookie invalide vaut « invité »."""
    t = request.cookies.get(COOKIE)
    if not t or len(t) > 100:
        return None
    with db._db() as c:
        r = c.execute("select c.* from sessions s join clients c on c.id=s.client_id where s.empreinte=? and s.expire>?", (_h(t), time.time())).fetchone()
    return _row(r)


# ------------------------------------------------------------------ lien magique
def _suite_ok(s):
    return s if isinstance(s, str) and re.match(r"^/(creer|compte)(\?[\w=&%-]*)?$", s or "") else "/compte"


def creer_lien(email, suite=None, minutes=LIEN_MIN):
    """Lien de connexion à usage unique ; renvoie (site, url)."""
    t = secrets.token_urlsafe(32)
    with db._lock, db._db() as c:
        c.execute("insert into liens values (?,?,?,?,?)", (_h(t), email, time.time() + minutes * 60, None, _suite_ok(suite)))
        c.execute("delete from liens where expire < ?", (time.time() - 86400,))
    site = (os.getenv("PUBLIC_URL") or request.host_url).rstrip("/")
    return site, f"{site}/compte/connexion?t={urllib.parse.quote(t)}"


@bp.post("/admin/api/lien-connexion")
def admin_lien_connexion():
    """Admin : lien de connexion à copier et transmettre soi-même (e-mail non reçu). Valable 24 h, usage unique."""
    import boutique as B
    if not B.admin_ok():
        abort(403)
    email = str((request.get_json(force=True, silent=True) or {}).get("email", "")).strip().lower()[:190]
    if not EMAIL.match(email):
        return jsonify(erreur="Adresse e-mail invalide."), 400
    _, url = creer_lien(email, None, minutes=24 * 60)
    return jsonify(url=url)


def mail_connexion(email, suite=None, minutes=LIEN_MIN):
    """E-mail avec un lien de connexion à usage unique (valable `minutes`). Renvoie True si l'e-mail est parti."""
    import boutique as B
    site, url = creer_lien(email, suite, minutes=minutes)
    duree = f"{minutes // 60} heures" if minutes >= 120 else f"{minutes} minutes"
    texte = (f"Bonjour,\n\nPour vous connecter à votre compte Mon Héros du Mois et suivre vos commandes, ouvrez ce lien (valable {duree}) :\n{url}\n\n"
             "Vous n'avez rien demandé ? Ignorez simplement ce message.\n\nL'équipe Mon Héros du Mois")
    html = f"""<!doctype html><html><body style="margin:0;background:#FBF5EA;font-family:Georgia,serif;color:#1F2557">
<div style="max-width:520px;margin:0 auto;padding:28px 18px;text-align:center">
 <p style="text-align:center;margin:0 0 10px"><img src="{site}/static/marque/logo-mail.png" alt="Mon Héros du Mois" width="220" style="width:220px;max-width:70%;height:auto;border:0"></p>
 <h1 style="font-size:24px;margin:0 0 16px">Votre lien de connexion</h1>
 <p style="font:15px/1.5 system-ui,sans-serif;margin:0 0 22px">Touchez le bouton pour retrouver vos héros et vos commandes.<br>Il est valable {duree}.</p>
 <a href="{url}" style="display:inline-block;background:#FFC94A;color:#1F2557;font:800 16px system-ui,sans-serif;padding:14px 26px;border-radius:999px;text-decoration:none">Me connecter</a>
 <p style="font:13px system-ui,sans-serif;color:#6B6F8E;margin:24px 0 0">Vous n'avez rien demandé ? Ignorez simplement ce message.</p>
</div></body></html>"""
    try:
        return bool(B.send_mail("🔑 Votre lien de connexion Mon Héros du Mois", texte, to=email, html=html))
    except Exception as e:
        B.log(f"lien de connexion pour {email} : envoi impossible : {e}")
        return False


def changer_email(origine, nouveau):
    """E-mail mal saisi à la commande : corrigé sur tous les livres de la commande et sur l'espace client (fusionné si la bonne
    adresse a déjà un compte). Les anciens e-mails ne sont pas renvoyés ici : Alex choisit lesquels renvoyer."""
    nouveau = nouveau.strip().lower()
    with db._db() as c:
        rows = [dict(r) for r in c.execute("select id, email, client_id from commandes where id=? or origine=?", (origine, origine))]
    if not rows:
        raise RuntimeError("commande introuvable")
    ancien = (rows[0]["email"] or "").strip().lower()
    for r in rows:
        db.update(r["id"], email=nouveau)
    with db._lock, db._db() as c:
        vieux = c.execute("select * from clients where email=?", (ancien,)).fetchone() if ancien else None
        bon = c.execute("select * from clients where email=?", (nouveau,)).fetchone()
        if vieux and not bon:
            c.execute("update clients set email=? where id=?", (nouveau, vieux["id"]))
        elif vieux and bon and vieux["id"] != bon["id"]:
            c.execute("update commandes set client_id=? where id=? or origine=?", (bon["id"], origine, origine))
            for h in c.execute("select id, nom from heros where client_id=?", (vieux["id"],)).fetchall():
                if not c.execute("select 1 from heros where client_id=? and lower(nom)=lower(?)", (bon["id"], h["nom"])).fetchone():
                    c.execute("update heros set client_id=? where id=?", (bon["id"], h["id"]))
            if not c.execute("select 1 from commandes where client_id=? and not (id=? or origine=?)", (vieux["id"], origine, origine)).fetchone():
                for t in ("sessions", "heros"):
                    c.execute(f"delete from {t} where client_id=?", (vieux["id"],))
                c.execute("delete from clients where id=?", (vieux["id"],))
    compte_depuis_commande(origine)
    return ancien


@bp.post("/admin/api/client-email")
def admin_client_email():
    """Admin, depuis le compte client : e-mail corrigé sur TOUTES ses commandes et son espace (un seul clic)."""
    import boutique as B
    if not B.admin_ok():
        abort(403)
    d = request.get_json(force=True, silent=True) or {}
    ancien = str(d.get("ancien") or "").strip().lower()[:190]
    nouveau = str(d.get("nouveau") or "").strip().lower()[:190]
    if not EMAIL.match(nouveau):
        return jsonify(erreur="Adresse e-mail invalide."), 400
    with db._db() as c:
        cl = c.execute("select id from clients where email=?", (ancien,)).fetchone()
        origines = sorted({r["o"] for r in c.execute("select coalesce(nullif(origine,''), id) o from commandes where lower(email)=? or client_id=?",
                                                      (ancien, cl["id"] if cl else "-"))})
    for o in origines:
        changer_email(o, nouveau)
    with db._lock, db._db() as c:                         # compte sans commande : l'adresse est corrigée quand même
        if not c.execute("select 1 from clients where email=?", (nouveau,)).fetchone():
            c.execute("update clients set email=? where email=?", (nouveau, ancien))
    B.log(f"client {ancien} → {nouveau} : e-mail corrigé sur {len(origines)} commande(s)")
    return jsonify(ok=True, email=nouveau, commandes=len(origines))


@bp.post("/admin/api/client-lien-mail")
def admin_client_lien_mail():
    """Admin : envoie au client, par e-mail, un lien de connexion valable 24 h."""
    import boutique as B
    if not B.admin_ok():
        abort(403)
    email = str((request.get_json(force=True, silent=True) or {}).get("email") or "").strip().lower()[:190]
    if not EMAIL.match(email):
        return jsonify(erreur="Adresse e-mail invalide."), 400
    if not mail_connexion(email, minutes=24 * 60):
        return jsonify(erreur="L'e-mail n'a pas pu partir (voir le journal)."), 502
    return jsonify(ok=True, envoye_a=email)


@bp.post("/api/compte/lien")
def envoyer_lien():
    import boutique as B
    d = request.get_json(force=True, silent=True) or {}
    email = str(d.get("email", "")).strip().lower()[:190]
    if not EMAIL.match(email):
        return jsonify(erreur="Adresse e-mail invalide."), 400
    if not B.mail_configure():
        return jsonify(erreur="L'envoi d'e-mails n'est pas encore configuré : réessayez plus tard ou continuez en invité."), 503
    with db._db() as c:                                   # anti-abus : 4 liens par adresse et par heure
        n = c.execute("select count(*) from liens where email=? and expire > ?", (email, time.time() + LIEN_MIN * 60 - 3600)).fetchone()[0]
    if n >= 4:
        return jsonify(erreur="Plusieurs liens ont déjà été envoyés : regardez vos e-mails (et les indésirables), ou réessayez dans une heure."), 429
    ok = mail_connexion(email, d.get("suite"))
    if not ok:
        return jsonify(erreur="L'e-mail n'a pas pu partir. Réessayez dans un instant."), 502
    return jsonify(ok=True)


@bp.get("/compte/connexion")
def connexion_lien():
    t = request.args.get("t", "")
    with db._lock, db._db() as c:
        r = c.execute("select * from liens where empreinte=?", (_h(t),)).fetchone()
        if not r or r["utilise"] or r["expire"] < time.time():
            return redirect("/compte?lien=expire")
        c.execute("update liens set utilise=? where empreinte=?", (time.time(), _h(t)))
    cl = client_par_email(r["email"])
    return ouvrir_session(make_response(redirect(_suite_ok(r["suite"]))), cl["id"])


# ------------------------------------------------------------------ Google
def verifier_google(credential):
    """Jeton d'identité Google vérifié par Google (tokeninfo) : audience = notre client, e-mail vérifié."""
    cid = google_id()
    if not cid or not credential or len(credential) > 5000:
        return None
    try:
        with urllib.request.urlopen("https://oauth2.googleapis.com/tokeninfo?id_token=" + urllib.parse.quote(credential), timeout=10) as r:
            info = json.loads(r.read().decode())
    except Exception:
        return None
    if info.get("aud") != cid or info.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        return None
    if str(info.get("email_verified")).lower() != "true" or not info.get("email") or int(info.get("exp", 0)) < time.time():
        return None
    return info


@bp.post("/api/compte/google")
def connexion_google():
    d = request.get_json(force=True, silent=True) or {}
    info = verifier_google(str(d.get("credential", "")))
    if not info:
        return jsonify(erreur="Connexion Google refusée. Réessayez, ou recevez un lien par e-mail."), 401
    cl = client_par_email(info["email"], nom=info.get("name"))
    with db._lock, db._db() as c:
        c.execute("update clients set google_sub=coalesce(google_sub, ?), nom=coalesce(nullif(nom,''), ?) where id=?", (info.get("sub"), (info.get("name") or "")[:80], cl["id"]))
    return ouvrir_session(make_response(jsonify(ok=True, suite=_suite_ok(d.get("suite")))), cl["id"])


@bp.post("/api/compte/deconnexion")
def deconnexion():
    t = request.cookies.get(COOKIE)
    if t:
        with db._lock, db._db() as c:
            c.execute("delete from sessions where empreinte=?", (_h(t),))
    resp = make_response(jsonify(ok=True)); resp.delete_cookie(COOKIE)
    return resp


VUE_ADMIN = "mhm_vue_admin"


@bp.get("/admin/voir-compte")
def admin_voir_compte():
    """Admin : ouvre l'espace du client dans ce navigateur (2 h, sans compter comme une visite du client)."""
    import boutique as B
    if not B.admin_ok():
        abort(403)
    email = str(request.args.get("email") or "").strip().lower()[:190]
    if not EMAIL.match(email):
        abort(400)
    cl = client_par_email(email)
    t = secrets.token_urlsafe(32)
    with db._lock, db._db() as c:
        c.execute("insert into sessions values (?,?,?)", (_h(t), cl["id"], time.time() + 7200))
    sec = request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"
    resp = redirect("/compte")
    resp.set_cookie(COOKIE, t, max_age=7200, httponly=True, samesite="Lax", secure=sec)
    resp.set_cookie(VUE_ADMIN, "1", max_age=7200, samesite="Lax", secure=sec)
    return resp


@bp.get("/compte/quitter-vue-admin")
def quitter_vue_admin():
    t = request.cookies.get(COOKIE)
    if t and request.cookies.get(VUE_ADMIN):
        with db._lock, db._db() as c:
            c.execute("delete from sessions where empreinte=?", (_h(t),))
    resp = redirect("/")
    resp.delete_cookie(COOKIE); resp.delete_cookie(VUE_ADMIN)
    return resp


# ------------------------------------------------------------------ mon compte
STATUTS = {"payee": "En création", "generation": "En création", "a_verifier": "Relecture par notre équipe", "erreur": "Relecture par notre équipe",
           "attente_fete": "Programmé pour sa fête", "envoyee_impression": "En impression", "expediee": "Expédié", "annulee": "Annulée",
           "housse_a_commander": "En fabrication"}


def _ebooks(origine):
    try:
        import boutique
        return boutique.liens_ebook(origine)
    except Exception:
        return []


def _avis_lien(origine):
    """Lien « Donner mon avis » : commande expédiée, avis pas encore donné."""
    try:
        import avis
        return avis.lien(origine, "") if avis.peut_noter(origine) and not avis.deja(origine) else None
    except Exception:
        return None


def commandes_de(cl):
    import paiement
    out, tous = [], db.lister(100000)
    groupes = {}
    for x in tous:
        groupes.setdefault(x["origine"] or x["id"], []).append(x)
    for o in tous:
        if (o["origine"] or o["id"]) != o["id"] or (o["formule"] or "").startswith("essai") or o["statut"] == "attente_paiement":
            continue
        if (o.get("email") or "").strip().lower() != cl["email"] and o.get("client_id") != cl["id"]:
            continue
        g = groupes.get(o["id"]) or [o]
        etats = {x["statut"] for x in g}
        statut = ("Livré" if etats <= {"expediee"} and all(x.get("livree_le") for x in g) else "Expédié" if etats <= {"expediee"} else "En impression" if etats & {"envoyee_impression", "expediee"} else
                  STATUTS.get(o["statut"], "En cours"))
        out.append({"id": o["id"], "cree": o["cree"], "montant": o["montant"],
                    "quoi": (paiement.FORMULES.get(o["formule"]) or {}).get("nom") or o["formule"],
                    "titres": [x["titre"] for x in g if x.get("titre")][:12], "statut": statut,
                    "suivi": sorted({u for x in g for u in (x.get("suivi") or []) if isinstance(u, str) and u.startswith("http")}),
                    "ebooks": _ebooks(o["id"]), "avis": _avis_lien(o["id"])})
    return sorted(out, key=lambda x: -x["cree"])


@bp.get("/api/compte")
def mon_compte():
    cl = client_courant()
    base = {"google": google_id() or None}
    if not cl:
        return jsonify(connecte=False, **base)
    with db._db() as c:
        hs = [dict(r) for r in c.execute("select id, nom, apercu, maj from heros where client_id=? order by maj desc", (cl["id"],))]
    resp = jsonify(connecte=True, email=cl["email"], nom=cl.get("nom") or "", adresse=json.loads(cl["adresse"]) if cl.get("adresse") else None,
                   heros=hs, commandes=commandes_de(cl), nouveautes=_nouveautes(cl["email"]), livres=livres_de(cl), **base)
    t = request.cookies.get(COOKIE)                       # session prolongée à chaque visite : on reste connecté tant qu'on revient
    if request.cookies.get(VUE_ADMIN):                    # vue admin : ni prolongée, ni comptée comme visite du client
        return resp
    with db._lock, db._db() as c:
        c.execute("update sessions set expire=? where empreinte=?", (time.time() + DUREE, _h(t)))
        c.execute("update clients set vu=? where id=?", (time.time(), cl["id"]))
    resp.set_cookie(COOKIE, t, max_age=DUREE, httponly=True, samesite="Lax", secure=request.is_secure or request.headers.get("X-Forwarded-Proto") == "https")
    return resp


def livres_de(cl):
    """Parcours « Créer son livre » : brouillons, livres en création, livres prêts (versions), commandes reliées."""
    import parcours
    ETAT = {"brouillon": "Brouillon", "attente_paiement": "Paiement non finalisé", "generation": "En création", "pret": "Disponible"}
    with db._db() as c:
        rows = [dict(r) for r in c.execute("select * from projets where client_id=? or lower(coalesce(email,''))=? order by maj desc limit 50",
                                           (cl["id"], cl["email"].lower()))]
    out = []
    for p in rows:
        d = json.loads(p["donnees"] or "{}")
        with db._db() as c:
            v = c.execute("select max(numero) from versions where projet_id=?", (p["id"],)).fetchone()[0] or (1 if p["statut"] == "pret" else 0)
        out.append({"id": p["id"], "statut": ETAT.get(p["statut"], p["statut"]), "prenom": (d.get("heros") or {}).get("prenom") or "",
                    "titre": p.get("titre"), "maj": p["maj"], "version": v, "papier": len(parcours.commandes_papier(p["id"])),
                    "lien": f"/creer?projet={p['id']}&j={p['jeton']}" if p["statut"] == "brouillon" else f"/mon-livre/{p['id']}?j={p['jeton']}"})
    return out


def _nouveautes(email):
    """Reçoit-il nos nouveautés ? Oui s'il l'a accepté, ou s'il a déjà commandé sans s'y opposer ; jamais s'il s'est désinscrit."""
    import campagnes
    e = (email or "").lower()
    return e in campagnes.audience("tous")


@bp.get("/api/compte/heros/<hid>")
def lire_heros(hid):
    cl = client_courant() or abort(401)
    with db._db() as c:
        r = c.execute("select * from heros where id=? and client_id=?", (hid, cl["id"])).fetchone()
    if not r:
        abort(404)
    return jsonify(id=r["id"], nom=r["nom"], etat=json.loads(r["etat"]))


ETAT_CLES = ("enfant", "doudou", "animaux", "fratrie", "histoire", "calendrier", "coloriage")


@bp.post("/api/compte/heros")
def enregistrer_heros():
    """Enregistre (ou met à jour, même prénom) la configuration de l'éditeur. Aucune donnée de paiement ni d'adresse."""
    cl = client_courant()
    if not cl:
        return jsonify(erreur="Connectez-vous pour enregistrer vos héros."), 401
    d = request.get_json(force=True, silent=True) or {}
    etat = {k: d["etat"][k] for k in ETAT_CLES if isinstance(d.get("etat"), dict) and k in d["etat"]}
    nom = re.sub(r"\s+", " ", str(((etat.get("enfant") or {}).get("prenom")) or "")).strip()[:30]
    if not nom:
        return jsonify(erreur="Indiquez d'abord le prénom de l'enfant."), 400
    blob = json.dumps(etat, ensure_ascii=False)
    apercu = str(d.get("apercu") or "")
    if not apercu.startswith("data:image/") or len(apercu) > 120_000:
        apercu = ""
    if len(blob) > 60_000:
        return jsonify(erreur="Configuration trop volumineuse."), 400
    with db._lock, db._db() as c:
        r = c.execute("select id from heros where client_id=? and lower(nom)=lower(?)", (cl["id"], nom)).fetchone()
        if r:
            c.execute("update heros set etat=?, apercu=coalesce(nullif(?,''), apercu), maj=? where id=?", (blob, apercu, time.time(), r["id"]))
            hid = r["id"]
        else:
            if c.execute("select count(*) from heros where client_id=?", (cl["id"],)).fetchone()[0] >= MAX_HEROS:
                return jsonify(erreur=f"{MAX_HEROS} héros au maximum : supprimez-en un dans « Mon compte »."), 400
            hid = secrets.token_hex(6)
            c.execute("insert into heros values (?,?,?,?,?,?,?)", (hid, cl["id"], nom, blob, apercu, time.time(), time.time()))
    return jsonify(ok=True, id=hid, nom=nom)


@bp.delete("/api/compte/heros/<hid>")
def supprimer_heros(hid):
    cl = client_courant() or abort(401)
    with db._lock, db._db() as c:
        c.execute("delete from heros where id=? and client_id=?", (hid, cl["id"]))
    return jsonify(ok=True)


@bp.delete("/api/compte")
def supprimer_compte():
    """Droit à l'effacement : compte, sessions et héros enregistrés. Les commandes et factures restent (obligations comptables)."""
    cl = client_courant() or abort(401)
    with db._lock, db._db() as c:
        for t in ("heros", "sessions"):
            c.execute(f"delete from {t} where client_id=?", (cl["id"],))
        c.execute("delete from clients where id=?", (cl["id"],))
    resp = make_response(jsonify(ok=True)); resp.delete_cookie(COOKIE)
    return resp


def purger_inactifs(ans=3):
    """Comptes sans connexion depuis 3 ans : supprimés avec leurs héros et sessions (les commandes restent)."""
    limite = time.time() - ans * 365 * 86400
    with db._lock, db._db() as c:
        ids = [r["id"] for r in c.execute("select id from clients where coalesce(vu, cree) < ?", (limite,))]
        for cid in ids:
            for t in ("heros", "sessions"):
                c.execute(f"delete from {t} where client_id=?", (cid,))
            c.execute("delete from clients where id=?", (cid,))
    return len(ids)


def noter_commande(oid, adresse):
    """Commande passée connecté : rattachée au compte, et l'adresse est gardée pour pré-remplir la prochaine."""
    cl = client_courant()
    if not cl:
        return
    db.update(oid, client_id=cl["id"])
    with db._lock, db._db() as c:
        c.execute("update clients set adresse=? where id=?", (json.dumps(adresse, ensure_ascii=False), cl["id"]))


def compte_depuis_commande(oid):
    """Commande payée : l'espace client est créé (ou retrouvé) avec l'e-mail de la commande, et la commande y est rattachée.
    Pas de mot de passe : le client se connecte avec le lien envoyé par e-mail. Aucun e-mail n'est envoyé ici."""
    o = db.get(oid)
    if not o or not EMAIL.match((o.get("email") or "").strip()) or (o.get("formule") or "").startswith("essai"):
        return None
    a = o.get("adresse") or {}
    cl = client_par_email(o["email"], creer=True, nom=a.get("nom"))
    with db._lock, db._db() as c:
        if not cl.get("nom") and a.get("nom"):
            c.execute("update clients set nom=? where id=?", (a["nom"][:80], cl["id"]))
        if a.get("adresse1"):                              # dernière adresse de livraison : pré-remplit la prochaine commande
            c.execute("update clients set adresse=? where id=?", (json.dumps(a, ensure_ascii=False), cl["id"]))
        c.execute("update commandes set client_id=? where (id=? or origine=?) and (client_id is null or client_id='')", (cl["id"], oid, oid))
    try:
        heros_depuis_commande(cl["id"], o.get("origine") or oid)
    except Exception as e:
        print("héros non importés pour", oid, e)
    return cl


def _apercu_png(path):
    """Petite vignette (data:image) de l'avatar peint à la commande, comme celles enregistrées depuis l'éditeur."""
    import base64, io
    from PIL import Image
    try:
        im = Image.open(path); im.thumbnail((180, 180))
        b = io.BytesIO(); im.save(b, "PNG", optimize=True)
        u = "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()
        return u if len(u) <= 120_000 else ""
    except Exception:
        return ""


def _etat_depuis_form(form):
    """Formulaire de commande -> configuration de l'éditeur (mêmes clés que « Enregistrer ce héros »)."""
    av = form.get("avatar") or {}
    enfant = {k: v for k, v in (av.get("enfant") or {}).items() if isinstance(v, str)}
    enfant.update({k: form[k] for k in ("prenom", "age", "naissance") if form.get(k)})
    d = av.get("doudou")
    doudou = dict({k: v for k, v in d.items() if k != "problemes"}, actif=True) if d else {"actif": False}
    animaux = [{k: v for k, v in a.items() if isinstance(v, str)} for a in (av.get("animaux") or [])]
    fratrie = [dict({k: v for k, v in f.items() if isinstance(v, str)}, prenom=f.get("nom") or "") for f in (av.get("fratrie") or [])]
    histoire = {k: form[k] for k in ("theme", "univers", "heros_livre", "passions", "precision") if form.get(k)}
    etat = {"enfant": enfant, "doudou": doudou, "animaux": animaux, "fratrie": fratrie}
    if histoire:
        etat["histoire"] = histoire
    return etat


def heros_depuis_commande(client_id, origine):
    """Les enfants d'une commande deviennent des héros du compte (une seule fois par commande : un héros supprimé ne revient pas)."""
    import boutique as B
    with db._db() as c:
        if c.execute("select 1 from heros_importes where origine=?", (origine,)).fetchone():
            return 0
    folder = B.STORE / origine
    try:
        d = json.loads((folder / "livre.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    livres = [(d.get("form") or {}, folder, d.get("apercus") or {})]
    for e in (d.get("enfants") or {}).values():
        livres.append((e.get("form") or {}, folder / e.get("dossier", ""), e.get("apercus") or {}))
    n = 0
    with db._lock, db._db() as c:
        for form, dossier, apercus in livres:
            nom = re.sub(r"\s+", " ", str(form.get("prenom") or "")).strip()[:30]
            if not nom or c.execute("select 1 from heros where client_id=? and lower(nom)=lower(?)", (client_id, nom)).fetchone():
                continue
            if c.execute("select count(*) from heros where client_id=?", (client_id,)).fetchone()[0] >= MAX_HEROS:
                break
            ap = _apercu_png(dossier / apercus["enfant"]) if apercus.get("enfant") else ""
            c.execute("insert into heros values (?,?,?,?,?,?,?)", (secrets.token_hex(6), client_id, nom,
                      json.dumps(_etat_depuis_form(form), ensure_ascii=False), ap, time.time(), time.time()))
            n += 1
        c.execute("insert or ignore into heros_importes values (?,?)", (origine, time.time()))
    return n


def heros_manquants():
    """Rattrapage au démarrage : héros des commandes déjà rattachées à un compte."""
    with db._db() as c:
        rows = c.execute("select id, client_id from commandes where (origine=id or origine is null) and client_id is not null and client_id!='' "
                         "and statut not in ('attente_paiement','annulee') and formule not like 'essai%' "
                         "and id not in (select origine from heros_importes)").fetchall()
    n = 0
    for r in rows:
        try:
            n += heros_depuis_commande(r["client_id"], r["id"])
        except Exception as e:
            print("héros non importés pour", r["id"], e)
    return n


def comptes_manquants():
    """Rattrapage (au démarrage, sans effet s'il n'y a rien à faire) : un espace client pour chaque commande déjà payée."""
    n = 0
    with db._db() as c:
        rows = c.execute("select id from commandes where (origine=id or origine is null) and statut not in ('attente_paiement','annulee') "
                         "and (client_id is null or client_id='') and email is not null and email!='' and formule not like 'essai%'").fetchall()
    for r in rows:
        try:
            if compte_depuis_commande(r["id"]):
                n += 1
        except Exception as e:
            print("compte client non créé pour", r["id"], e)
    return n


@bp.get("/compte")
def page_compte():
    from pathlib import Path
    from html import escape
    base = (os.getenv("PUBLIC_URL") or request.host_url).rstrip("/")     # adresse officielle, sans ?suite=… : une seule page pour Google
    html = (Path(__file__).parent / "static" / "compte.html").read_text(encoding="utf-8")
    html = html.replace('<meta name="robots" content="noindex">', f'<meta name="robots" content="noindex">\n<link rel="canonical" href="{escape(base)}/compte">', 1)
    return html, 200, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
