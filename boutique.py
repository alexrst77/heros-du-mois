# -*- coding: utf-8 -*-
"""Commande -> paiement (Stripe) -> fabrication du livre -> relecture -> impression (Lulu) -> suivi.
Abonnements : mensuel (Stripe facture chaque mois, un livre à chaque facture payée) ou livres de fête (6 livres, chacun lancé
35 jours avant une fête choisie par la famille, anniversaire compris ; payés en 12 mensualités).
Aucun appel OpenAI avant le paiement. Aucune impression sans ton accord (sauf AUTO_IMPRESSION=1)."""
import os, re, json, time, uuid, shutil, secrets, threading, traceback
from pathlib import Path
from xml.sax.saxutils import escape
from flask import Blueprint, request, jsonify, send_file, abort, redirect, Response
import commandes as db, paiement, lulu
import budget, procede, fabrication
import moteur_livre as M
import calendrier, coloriage
import printful, objets, legal, factures, comptes, apercu, recueil
EXTRAS = {"calendrier": calendrier, "coloriage": coloriage}      # produits Lulu qui ne sont pas des livres (même colis que les livres)
OBJETS = {k: objets for k in objets.KINDS}                         # objets Printful (gourde, tasse, sac) : leur propre colis
NON_LIVRES = {**EXTRAS, **OBJETS}
NOMS_EXTRAS = {"calendrier": "le calendrier", "coloriage": "le cahier de coloriage", **objets.NOMS}


def produit_de(folder):
    """Module du produit fabriqué dans ce dossier (calendrier, coloriage, objet), ou None pour un livre."""
    if (Path(folder) / "objet.json").exists() or (Path(folder) / "objet_instantane.json").exists():
        return objets
    return next((m for k, m in EXTRAS.items() if (Path(folder) / f"{k}.json").exists()), None)


def pages_extra(formule, folder):
    return calendrier.PAGES if formule == "calendrier" else coloriage.pages_impression(folder)

bp = Blueprint("boutique", __name__)
A = None                      # module app (injecté par setup)
STORE = db.DATA / "commandes"; STORE.mkdir(exist_ok=True)
MOIS = 30 * 86400
THEMES = ["La peur du noir", "La rentrée à l'école", "Apprendre à partager", "Oser se faire des amis", "La confiance en soi",
          "Gérer la colère", "Une aventure pour rire", "La patience", "Prendre soin de la nature", "Dire la vérité",
          "Essayer quelque chose de nouveau", "Aider les autres"]
import univers as U
UNIVERS = U.NOMS                                  # univers hors fêtes (rotation de l'abonnement)
PAYS = {"FR", "BE", "LU", "CH", "MC", "RE"}
PAYS_SANS_OBJETS = {"RE"}         # La Réunion : livres, calendrier et cahier (Lulu) ; objets Printful pas encore vérifiés
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[a-z]{2,}$", re.I)


def setup(app_module):
    global A
    A = app_module
    threading.Thread(target=_scheduler, daemon=True).start()
    threading.Thread(target=_resume, daemon=True).start()


def _resume():
    """Après un redémarrage du serveur (mise à jour en ligne), les livres payés dont la fabrication a été coupée repartent seuls."""
    time.sleep(10)
    for o in db.lister(500):
        if o["statut"] in ("payee", "generation") and not A.JOBS.get(o["job_id"] or ""):
            if (o.get("tentatives") or 0) >= 3:            # garde-fou : jamais de boucle de relances qui coûte
                db.update(o["id"], statut="erreur", erreur="Fabrication interrompue 3 fois : relance-la à la main depuis l'admin")
                continue
            folder = A.OUT / (o["job_id"] or o["id"])
            if folder.exists() and procede.verrou_libre(folder):
                n = budget.orphelines_vers_incertain(procede.livre_id(folder))
                if n:                                  # appel coupé en plein vol : jamais renvoyé à l'aveugle
                    db.update(o["id"], statut="erreur", erreur=f"{n} appel(s) API au résultat incertain après redémarrage : "
                              "vérifie l'usage OpenAI et règle-les dans l'admin avant de relancer")
                    continue
            log(f"commande {o['id']} : fabrication interrompue, relance")
            try:
                start_book(o["id"], auto=True, reprise=True)   # reprend là où elle s'était arrêtée (rien n'est payé deux fois)
            except Exception:
                traceback.print_exc()


def auto_print():
    return os.getenv("AUTO_IMPRESSION", "") == "1"


def base_url():
    return (os.getenv("PUBLIC_URL") or request.host_url).rstrip("/")


def log(msg):
    print(time.strftime("[%d/%m %H:%M] "), msg, flush=True)


# ------------------------------------------------------------------ port réel (La Réunion)
_PORT_CACHE = {}


def port_reel(formule, cal=False, colo=False):
    """Port Lulu réel (économique, TTC) du colis vers La Réunion, en centimes, sans marge. Devis mis en cache 12 h."""
    import math
    f = paiement.FORMULES[formule]
    n = 0 if paiement.numerique(formule) or formule in EXTRAS else f["livres"]
    cal = cal or formule == "calendrier"; colo = colo or formule == "coloriage"
    cle = (formule, n, cal, colo)
    hit = _PORT_CACHE.get(cle)
    if hit and time.time() - hit[1] < 12 * 3600:
        return hit[0]
    lignes = []
    if n:
        lignes.append((recueil.nb_pages(n), recueil.POD, 1) if paiement.grand(formule) else (24, lulu.POD_PACKAGE, n))
    if cal:
        lignes.append((calendrier.PAGES, calendrier.POD, 1))
    if colo:
        lignes.append((2 * (len(coloriage.ORDRE) + 2), coloriage.POD, 1))
    if not lignes:
        return 0
    if not lulu.configured():
        raise PortError("Livraison à La Réunion : devis de l'imprimeur indisponible (Lulu non branché).")
    addr = {"nom": "Devis", "adresse1": "1 rue de Paris", "code_postal": "97400", "ville": "Saint-Denis", "pays": "RE", "telephone": "0262000000"}
    try:
        d = lulu.cost_lignes(lignes, addr, CONTACT, "MAIL")
        if (d.get("devise") or "EUR") != "EUR":
            raise ValueError(f"devise {d.get('devise')}")
        v = int(math.ceil(round(float(d["port_ttc"]) * 100, 4)))
    except Exception as e:
        log(f"port La Réunion indisponible ({cle}) : {e}")
        raise PortError("Le calcul de la livraison vers La Réunion n'a pas abouti. Réessayez dans un instant.")
    _PORT_CACHE[cle] = (v, time.time())
    return v


class PortError(Exception):
    pass


paiement.PORT_REEL = port_reel


@bp.get("/api/port")
def api_port():
    """Port d'une commande vers un pays au port réel (La Réunion) : affiché avant le paiement."""
    pays = (request.args.get("pays") or "FR").upper()
    formule = request.args.get("formule") or "livre"
    if formule not in paiement.FORMULES:
        abort(400)
    try:
        v = paiement.frais_port(formule, pays, physique=request.args.get("phys") == "1",
                                calendrier=request.args.get("cal") == "1", coloriage=request.args.get("colo") == "1")
    except PortError as e:
        return jsonify(erreur=str(e)), 503
    return jsonify(port=v)


# ------------------------------------------------------------------ commande
def parse_address(a):
    a = {k: str((a or {}).get(k, "")).strip()[:120] for k in ("nom", "adresse1", "adresse2", "code_postal", "ville", "pays", "telephone")}
    a["pays"] = (a["pays"] or "FR").upper()
    miss = [k for k in ("nom", "adresse1", "code_postal", "ville", "telephone") if not a[k]]
    if miss:
        return None, "Adresse de livraison incomplète : " + ", ".join(miss).replace("_", " ")
    if a["pays"] not in PAYS:
        return None, "Livraison possible en France, à La Réunion, en Belgique, au Luxembourg, en Suisse et à Monaco."
    if len(re.sub(r"\D", "", a["telephone"])) < 9:
        return None, "Numéro de téléphone invalide (demandé par le transporteur)."
    return a, None


@bp.post("/api/apercu")
def apercu_lancer():
    rep, code = apercu.lancer(A, request.get_json(force=True, silent=True) or {}, apercu.visiteur(request))
    return jsonify(rep), code


@bp.post("/api/apercu/portrait")
def apercu_portrait():
    rep, code = apercu.prechauffer(A, request.get_json(force=True, silent=True) or {}, apercu.visiteur(request))
    return jsonify(rep), code


@bp.get("/api/apercu/restants")
def apercu_restants():
    cl = comptes.client_courant()
    return jsonify(restants=apercu.restants(("c:" + cl["id"]) if cl else ("v:" + apercu.visiteur(request)), prenom=request.args.get("prenom")),
                   max=apercu.MAX_VISITEUR, connecte=bool(cl))


@bp.get("/api/apercu/<pid>")
def apercu_etat(pid):
    e = apercu.etat(pid[:32])
    return jsonify(e) if e else (jsonify(erreur="introuvable"), 404)


@bp.get("/api/apercu/<pid>/image.jpg")
def apercu_image(pid):
    f = apercu.DOSSIER / re.sub(r"[^a-f0-9]", "", pid)[:32] / "apercu.jpg"
    if not f.exists():
        abort(404)
    return send_file(f, mimetype="image/jpeg", max_age=86400)


@bp.get("/api/promo")
def promo_check():
    import cartes_cadeaux as CC
    if CC.est_code(request.args.get("code")):
        if not limite(f"carte:{request.headers.get('X-Forwarded-For', request.remote_addr)}", 20, 3600):
            return jsonify(erreur="Trop d'essais, réessayez plus tard."), 429
        k, err = CC.utilisable(request.args.get("code"))
        return (jsonify(code=k["code"], pourcent=0, carte=True, solde=k["solde"]) if k else (jsonify(erreur=err), 404))
    p = paiement.promo_valide(request.args.get("code"))
    return (jsonify(code=p[0], pourcent=p[1]) if p else (jsonify(erreur="Ce code promo n'existe pas."), 404))


_LIMITES = {}


def limite(cle, n, fenetre):
    """Limiteur simple en mémoire : au plus n appels par clé et par fenêtre (secondes). True si l'appel est permis."""
    t = time.time()
    L = [x for x in _LIMITES.get(cle, []) if t - x < fenetre]
    if len(L) >= n:
        _LIMITES[cle] = L
        return False
    L.append(t)
    _LIMITES[cle] = L
    if len(_LIMITES) > 5000:
        for k in list(_LIMITES)[:1000]:
            _LIMITES.pop(k, None)
    return True


def commande_en_double(data, fenetre=15 * 60):
    """Même panier envoyé deux fois (double clic, retour arrière, deux onglets) : on renvoie le paiement déjà ouvert
    au lieu de créer une seconde commande. Renvoie (oid, url) ou None."""
    import hashlib
    cle = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
    with db._lock, db._db() as c:
        c.execute("create table if not exists commandes_idem (cle text primary key, oid text, quand real)")
        c.execute("delete from commandes_idem where quand < ?", (time.time() - 86400,))
        r = c.execute("select oid, quand from commandes_idem where cle=?", (cle,)).fetchone()
    if r and time.time() - r["quand"] < fenetre:
        o = db.get(r["oid"])
        if o and o["statut"] == "attente_paiement":
            if not paiement.configured():
                return r["oid"], None, cle
            if o.get("stripe_session"):
                try:
                    s = paiement.session(o["stripe_session"])
                    if s.get("status") == "open":
                        return r["oid"], s["url"], cle
                except Exception as e:
                    log(f"commande {r['oid']} : session Stripe non relue ({e})")
    return None, None, cle


def noter_idem(cle, oid):
    with db._lock, db._db() as c:
        c.execute("create table if not exists commandes_idem (cle text primary key, oid text, quand real)")
        c.execute("insert or replace into commandes_idem values (?,?,?)", (cle, oid, time.time()))


@bp.post("/api/commandes")
def order_create():
    data = request.get_json(force=True, silent=True) or {}
    import housses
    if not housses.COMMANDES_OUVERTES and isinstance(data, dict) and isinstance(data.get("commande"), dict) and data["commande"].get("formule") == "housse":
        return housses.refus_suspendu()           # housses suspendues : refus aussi par la commande générale, avant toute écriture
    deja, url_deja, cle_idem = commande_en_double(data)
    if deja:
        log(f"commande {deja} : panier renvoyé en double, paiement existant réutilisé")
        return jsonify(id=deja, url=url_deja or f"/creer?commande={deja}&test=1", deja=True)
    form, err = A.parse_book(data)
    if err:
        return jsonify(erreur=err), 400
    form.pop("demo", None); form.pop("code", None)
    c = data.get("commande") or {}
    formule = c.get("formule")
    if formule not in paiement.FORMULES:
        return jsonify(erreur="Choisis une formule."), 400
    email = str(c.get("email", "")).strip()[:190]
    if not EMAIL.match(email):
        return jsonify(erreur="Adresse e-mail invalide."), 400
    num = paiement.numerique(formule)
    physique = not num or bool((c.get("calendrier") or {}).get("actif") if isinstance(c.get("calendrier"), dict) else False) \
        or bool((c.get("coloriage") or {}).get("actif") if isinstance(c.get("coloriage"), dict) else False) or bool(c.get("objets"))
    if physique:
        addr, err = parse_address(c.get("adresse"))
        if err:
            return jsonify(erreur=err), 400
    else:                                         # e-book seul : rien à livrer, pas d'adresse demandée
        a0 = c.get("adresse") if isinstance(c.get("adresse"), dict) else {}
        addr = {"nom": re.sub(r"\s+", " ", str(a0.get("nom") or "")).strip()[:80], "pays": "FR"}
    if c.get("cgv") is not True:
        return jsonify(erreur="Merci d'accepter les conditions générales de vente."), 400
    if c.get("sans_nouveautes") is True:          # opposition à la prospection dès la commande
        with db._lock, db._db() as cx:
            cx.execute("insert or replace into desinscrits values (?,?)", (email.lower(), time.time()))
    ebook = num or paiement.ebook_ajoute(formule, c.get("ebook"))
    if ebook and c.get("renonce_retractation") is not True:      # contenu numérique : demande expresse + renonciation (art. L221-28 13°)
        return jsonify(erreur="Pour l'e-book, cochez la case : vous demandez sa création immédiate et renoncez au droit de rétractation."), 400
    if ebook:
        form["ebook"] = True
    fetes = [x for x in (form.get("fetes") or "").split(",") if x in U.PAR_CLE and U.PAR_CLE[x].get("fete")]
    form["fetes"] = ",".join(fetes)
    if formule == "fetes" and len(fetes) != 6:
        return jsonify(erreur="Choisissez 6 fêtes pour la formule « 6 livres de fête »."), 400
    k = c.get("cadeau") if isinstance(c.get("cadeau"), dict) else None   # livre offert : de la part de, petit mot
    form["formule"] = formule
    if k and k.get("actif"):
        clean = lambda v, n: re.sub(r"\s+", " ", str(v or "")).strip()[:n]
        form["cadeau_de"], form["cadeau_message"] = clean(k.get("de"), 40), clean(k.get("message"), 160)
    if "anniversaire" in fetes and not re.match(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$", form.get("anniversaire") or ""):
        if formule == "fetes":
            return jsonify(erreur="Indiquez la date d'anniversaire de l'enfant, ou choisissez une autre fête."), 400
        fetes.remove("anniversaire"); form["fetes"] = ",".join(fetes)         # date facultative : pas de livre d'anniversaire
    cal = c.get("calendrier") if isinstance(c.get("calendrier"), dict) else {}
    avec_cal = formule == "calendrier" or bool(cal.get("actif"))           # calendrier seul, ou ajouté aux livres
    if avec_cal:
        import datetime
        debut = str(cal.get("debut") or calendrier.debut_par_defaut())
        if debut not in calendrier.debuts_possibles():
            return jsonify(erreur="Choisissez le premier mois du calendrier."), 400
        form["calendrier"] = {"debut": debut, "dates": calendrier.nettoyer_dates(cal.get("dates")), "pays": addr["pays"],
                              "commande_le": datetime.date.today().isoformat()}
    colo = c.get("coloriage") if isinstance(c.get("coloriage"), dict) else {}
    avec_colo = formule == "coloriage" or bool(colo.get("actif"))          # cahier de coloriage seul, ou ajouté
    if avec_colo:
        pages = [x for x in (colo.get("pages") or []) if isinstance(x, str)]
        if formule == "coloriage" and len([x for x in dict.fromkeys(pages) if x in coloriage.PAR_CLE]) < coloriage.NB_PAGES:
            return jsonify(erreur=f"Choisissez les {coloriage.NB_PAGES} coloriages du cahier (ou complétez au hasard)."), 400
        form["coloriage"] = {"pages": coloriage.choisir(pages)}
    objs = paiement.objets_valides([x for x in (c.get("objets") or []) if isinstance(x, str)], formule)   # gourde, tasse, sac (en ajout)
    if (objs or formule in paiement.OBJETS) and (addr or {}).get("pays") in PAYS_SANS_OBJETS:
        return jsonify(erreur="La gourde, la tasse et le sac ne sont pas encore livrés à La Réunion. Les livres, le calendrier et le cahier de coloriage, oui : retirez l'objet pour continuer."), 400
    if objs:
        form["objets"] = objs

    autres = c.get("autres") if isinstance(c.get("autres"), list) else []        # un livre pour chaque autre enfant (même commande)
    multi = bool(paiement.FORMULES[formule].get("multi"))
    if multi != bool(autres) or (multi and paiement.FORMULES[formule]["livres"] != len(autres) + 1) or len(autres) > 11:
        return jsonify(erreur="Le nombre de livres ne correspond pas aux enfants de la commande. Rechargez la page et réessayez."), 400
    enfants = []
    for i, a in enumerate(autres):
        if not isinstance(a, dict):
            return jsonify(erreur="Livre d'un autre enfant illisible."), 400
        fa, err = A.parse_book(a)
        if err:
            return jsonify(erreur=f"Livre {i + 2} : {err}"), 400
        for x in ("demo", "code", "suite", "calendrier", "coloriage", "objets"):
            fa.pop(x, None)
        fa["fetes"] = ""
        enfants.append((fa, a))

    for n_livre, (fx, _x) in enumerate([(form, data)] + enfants, start=1):      # chaque compagnon doit avoir un nom (sinon le livre bloque)
        av = fx.get("avatar") or {}
        if isinstance(av.get("doudou"), dict) and not (av["doudou"].get("nom") or "").strip():
            av["doudou"]["nom"] = "Doudou"
            av["problemes"] = [x for x in av.get("problemes") or [] if not x.startswith("doudou : nom")]
        manque = _avatar_noms(av)
        if manque:
            qui = f"Livre {n_livre} ({fx.get('prenom')}) : " if enfants else ""
            return jsonify(erreur=f"{qui}indiquez le nom de chaque compagnon ({', '.join(l for _, l in manque)}), dans l'étape « Ses compagnons »."), 400
    oid = uuid.uuid4().hex[:12]
    folder = STORE / oid; folder.mkdir(parents=True)
    guides = A.save_avatar_pngs(data.get("avatar_png") or {}, folder)
    previews = A.save_previews(data.get("apercus") or {}, folder)
    if c.get("apercu"):                      # aperçu de couverture vu avant le paiement : il devient la couverture du livre 1
        try:
            p = apercu.pour_commande(c.get("apercu"), A.generator.build_config(form), form.get("univers"))
            if p:
                form["couverture_apercu"] = p
        except Exception as e:
            log(f"aperçu {c.get('apercu')} non repris : {e}")
    import cartes_cadeaux as CC
    carte = None
    if CC.est_code(c.get("code_promo")):            # carte cadeau saisie dans le champ du code promo
        k, err = CC.utilisable(c.get("code_promo"))
        if err:
            return jsonify(erreur=err), 400
        carte, c = k["code"], dict(c, code_promo=None)
    promo = paiement.promo_valide(c.get("code_promo"))
    if c.get("code_promo") and not promo:
        return jsonify(erreur="Ce code promo n'existe pas."), 400
    promo = promo[0] if promo else None
    if promo:
        form["code_promo"] = promo
    try:
        lignes = paiement.lignes(formule, addr.get("pays"), calendrier=avec_cal, coloriage=avec_colo, objets=objs, promo=promo, ebook=ebook)   # pour la facture
    except PortError as e:
        shutil.rmtree(folder, ignore_errors=True)
        return jsonify(erreur=str(e)), 503
    livre = {"form": form, "guides": {k: p.name for k, p in guides.items()}, "apercus": {k: p.name for k, p in previews.items()}, "lignes": lignes}
    if enfants:
        livre["enfants"] = {}
        for k, (fa, a) in enumerate(enfants, start=2):
            for x in ("formule", "cadeau_de", "cadeau_message", "ebook", "code_promo"):      # réglages de la commande, communs à tous les livres
                if x in form:
                    fa[x] = form[x]
            sous = folder / f"enfant{k}"; sous.mkdir()
            g = A.save_avatar_pngs(a.get("avatar_png") or {}, sous)
            pv = A.save_previews(a.get("apercus") or {}, sous)
            if a.get("apercu"):
                try:
                    pa = apercu.pour_commande(a.get("apercu"), A.generator.build_config(fa), fa.get("univers"))
                    if pa:
                        fa["couverture_apercu"] = pa
                except Exception as e:
                    log(f"aperçu {a.get('apercu')} (livre {k}) non repris : {e}")
            livre["enfants"][str(k)] = {"form": fa, "dossier": sous.name, "guides": {x: p.name for x, p in g.items()},
                                        "apercus": {x: p.name for x, p in pv.items()}}
    (folder / "livre.json").write_text(json.dumps(livre, ensure_ascii=False), encoding="utf-8")
    montant = paiement.total(formule, addr.get("pays"), calendrier=avec_cal, coloriage=avec_colo, objets=objs, promo=promo, ebook=ebook)
    db.create(id=oid, formule=formule, email=email, adresse=addr, statut="attente_paiement", montant=montant, origine=oid,
              numero=0 if formule in NON_LIVRES else 1)
    m_carte = CC.reserver(carte, oid, montant) if carte else 0
    if m_carte:                                     # montant encaissé = total moins la carte ; la carte figure dans le livre.json
        db.update(oid, montant=montant - m_carte)
        livre["carte_cadeau"] = {"code": carte, "montant": m_carte}
        (folder / "livre.json").write_text(json.dumps(livre, ensure_ascii=False), encoding="utf-8")
    if m_carte and m_carte >= montant:             # tout est réglé par la carte : pas de paiement Stripe
        noter_idem(cle_idem, oid)
        confirm_paid(oid)
        return jsonify(id=oid, url=f"/creer?commande={oid}&carte=1")
    try:
        import suivi
        suivi.noter_paiement(c.get("v"), oid)                   # parcours du visiteur : il est allé jusqu'au paiement
    except Exception as e:
        log(f"commande {oid} : parcours non noté : {e}")
    try:
        comptes.noter_commande(oid, addr)                       # connecté : commande rattachée au compte, adresse gardée
    except Exception as e:
        log(f"commande {oid} : rattachement au compte impossible : {e}")
    if not paiement.configured():
        noter_idem(cle_idem, oid)
        return jsonify(id=oid, url=f"/creer?commande={oid}&test=1")
    try:
        sid, url = paiement.checkout(oid, formule, email, base_url(), pays=addr.get("pays"), calendrier=paiement.avec_calendrier(formule, avec_cal),
                                     coloriage=avec_colo and formule != "coloriage", objets=objs, promo=promo,
                                     remise_cents=paiement.remise(formule, addr.get("pays"), calendrier=avec_cal, coloriage=avec_colo, objets=objs, promo=promo, ebook=ebook) + m_carte,
                                     ebook=ebook, remise_nom=f"Carte cadeau {carte}" if m_carte else None)
    except paiement.StripeError as e:
        db.update(oid, statut="erreur", erreur=str(e))
        if m_carte:
            CC.liberer(oid)
        return jsonify(erreur=str(e)), 502
    db.update(oid, stripe_session=sid)
    noter_idem(cle_idem, oid)
    return jsonify(id=oid, url=url)


def load_book(origin, numero=None):
    """Données du livre enregistrées à la commande (formulaire + références visuelles du navigateur).
    Commande pour plusieurs enfants : le livre n° `numero` (2, 3…) a son propre enfant, ses avatars et son histoire."""
    folder = STORE / origin
    d = json.loads((folder / "livre.json").read_text(encoding="utf-8"))
    e = (d.get("enfants") or {}).get(str(numero)) if numero else None
    if e:
        sous = folder / e["dossier"]
        guides = {k: sous / v for k, v in e["guides"].items() if (sous / v).exists()}
        previews = {k: sous / v for k, v in e["apercus"].items() if (sous / v).exists()}
        return e["form"], A.browser_refs(guides, previews)
    guides = {k: folder / v for k, v in d["guides"].items() if (folder / v).exists()}
    previews = {k: folder / v for k, v in d["apercus"].items() if (folder / v).exists()}
    return d["form"], A.browser_refs(guides, previews)


def enfant_du_livre(o):
    """(form, refs) si ce livre est celui d'un autre enfant de la commande, sinon None."""
    if not o or o["formule"] in NON_LIVRES or not paiement.FORMULES.get(o["formule"], {}).get("multi") or (o.get("numero") or 1) < 2:
        return None
    try:
        d = json.loads((STORE / o["origine"] / "livre.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return load_book(o["origine"], o["numero"]) if str(o["numero"]) in (d.get("enfants") or {}) else None


def form_du_livre(o):
    """Formulaire du livre de cette commande (le bon enfant si la commande en compte plusieurs)."""
    e = enfant_du_livre(o)
    return e[0] if e else load_book(o["origine"] or o["id"])[0]


REECRITURES = {}          # réécritures de texte en cours / terminées (par commande), affichées dans l'admin


def appliquer_textes(o, folder, book, pages):
    """Nouveaux textes d'un livre à relire : vérifiés (non vides, 7 lignes au plus), ancien texte gardé, PDF et impression refaits."""
    if not isinstance(pages, list) or len(pages) != len(book["pages"]):
        raise RuntimeError("pages illisibles")
    for i, t in enumerate(pages):
        t = procede.typo_fr(re.sub(r"\s+", " ", str(t or "")).strip())
        if not t:
            raise RuntimeError(f"page {i + 1} vide")
        if M.text_height(t) > M.TEXT_MAX:
            raise RuntimeError(f"page {i + 1} : trop long pour la page (7 lignes au plus), raccourcis-la")
        book["pages"][i]["text"] = t
    for i, pg in enumerate(book["pages"]):                       # voile de lecture harmonisé avec l'illustration
        sp = book["spreads"][i // 2]
        if pg and sp and (folder / sp).exists():
            pg.update(procede.teinte_image(folder / sp, "left" if i % 2 == 0 else "right"))
            pg.setdefault("theme", {}).update(source="couleur de l'image")
    n = 1
    while (folder / f"livre_avant_textes_{n}.json").exists():
        n += 1
    shutil.copy(folder / "livre.json", folder / f"livre_avant_textes_{n}.json")       # chaque version précédente est gardée
    (folder / "livre.json").write_text(json.dumps(book, ensure_ascii=False, indent=1), encoding="utf-8")
    pdf = folder / (o["pdf"] or "livre.pdf")
    rep = M.render(book, pdf, base=folder, work=folder / "rendu")
    shutil.rmtree(folder / "rendu", ignore_errors=True)
    if (folder / "impression_interieur.pdf").exists():
        procede.fabrication_files(book, folder, pdf, book.get("volumeNumber") or 1, form_du_livre(o).get("prenom") or "")
    return rep


def _reecrire(oid, consigne="", age=None):
    o = db.get(oid)
    folder = A.OUT / o["job_id"]
    livre = f"reecriture-{oid}-{int(time.time())}"
    budget.PLAFONDS[livre] = float(os.getenv("PLAFOND_REECRITURE_USD", "0.6"))
    jeton = budget.LIVRE.set(livre)
    try:
        f = form_du_livre(o)
        pages, plan = procede.reecrire(folder, consigne, age or f.get("age_reel") or None)
        book = json.loads((folder / "livre.json").read_text(encoding="utf-8"))
        appliquer_textes(o, folder, book, pages)
        cout = budget.depense(livre)["total"]
        REECRITURES[oid] = {"etat": "fait", "fin": time.time(), "plan": plan, "cout": round(cout, 3)}
        log(f"commande {oid} : texte réécrit par l'IA ({cout:.2f} $), PDF et fichiers d'impression refaits")
    except Exception as e:
        REECRITURES[oid] = {"etat": "erreur", "fin": time.time(), "erreur": str(e)[:300]}
        log(f"commande {oid} : réécriture impossible : {e}")
    finally:
        budget.LIVRE.reset(jeton)


def renommer_compagnon(o, ancien, nouveau):
    """Remplace un nom (mot entier, majuscule exacte) dans l'avatar du livre et, si le livre est écrit, dans ses textes."""
    import generator as G
    pat = re.compile(r"(?<![\w])" + re.escape(ancien) + r"(?![\w])", re.I)
    path = STORE / (o["origine"] or o["id"]) / "livre.json"
    dd = json.loads(path.read_text(encoding="utf-8"))
    e = (dd.get("enfants") or {}).get(str(o.get("numero") or 1)) if enfant_du_livre(o) else None
    av = (e["form"] if e else dd["form"]).get("avatar") or {}
    nd = 0
    for x in ([av.get("doudou")] if isinstance(av.get("doudou"), dict) else []) + list(av.get("animaux") or []) + list(av.get("fratrie") or []):
        if isinstance(x, dict) and G._fold(x.get("nom")) == G._fold(ancien):
            x["nom"] = nouveau; nd += 1
    if nd:
        tmp = path.with_suffix(".tmp"); tmp.write_text(json.dumps(dd, ensure_ascii=False), encoding="utf-8"); os.replace(tmp, path)
    np_ = 0
    folder = A.OUT / (o["job_id"] or "_")
    if o["job_id"] and (folder / "livre.json").exists():
        book = json.loads((folder / "livre.json").read_text(encoding="utf-8"))
        pages = [x["text"] for x in book["pages"]]
        new = [pat.sub(nouveau, t) for t in pages]
        np_ = sum(1 for a_, b_ in zip(pages, new) if a_ != b_)
        book["title"] = pat.sub(nouveau, book.get("title") or "")
        for k in ("backTitle", "backText"):
            book[k] = [pat.sub(nouveau, t) for t in book.get(k) or []]
        if isinstance(book.get("coverTitle"), dict):
            book["coverTitle"]["lines"] = [pat.sub(nouveau, t) for t in book["coverTitle"].get("lines") or []]
        if np_ or nd:
            appliquer_textes(o, folder, book, new)        # garde l'ancien texte, enregistre titre et pages, refait PDF et impression
        for f in ("instantane.json", "storyboard.json"):          # pour une réécriture ou une retouche ultérieure
            if (folder / f).exists():
                t = (folder / f).read_text(encoding="utf-8"); t2 = pat.sub(nouveau, t)
                if t2 != t:
                    (folder / f).write_text(t2, encoding="utf-8")
    return {"donnees": nd, "pages": np_}


def _avatar_noms(av):
    """Compagnons sans nom dans l'avatar enregistré : [(clé, libellé)]."""
    import generator as G
    out = []
    if not isinstance(av, dict):
        return out
    d = av.get("doudou")
    if isinstance(d, dict) and not (d.get("nom") or "").strip():
        out.append(("doudou", f"le doudou ({G._opt('doudou', 'type', d.get('type'))['fr'].lower()})"))
    for i, a in enumerate(av.get("animaux") or []):
        if isinstance(a, dict) and not (a.get("nom") or "").strip():
            out.append((f"animaux.{i}", f"animal {i + 1} ({G._opt('animal', 'type', a.get('type'))['fr'].lower()}, {G._opt('animal', 'couleur', a.get('couleur'))['fr'].lower()})"))
    for i, f in enumerate(av.get("fratrie") or []):
        if isinstance(f, dict) and not (f.get("nom") or f.get("prenom") or "").strip():
            out.append((f"fratrie.{i}", f"frère ou sœur {i + 1}"))
    return out


def noms_manquants(o):
    """Compagnons sans nom dans le livre de cette commande (le bon enfant pour une commande à plusieurs enfants)."""
    try:
        return [{"cle": k, "libelle": l} for k, l in _avatar_noms(form_du_livre(o).get("avatar"))]
    except Exception:
        return []


def completer_noms(o, noms):
    """Admin : donne leur nom aux compagnons qui n'en ont pas (nom demandé au client), dans les données du livre. Rien d'autre ne change."""
    import generator as G
    path = STORE / (o["origine"] or o["id"]) / "livre.json"
    d = json.loads(path.read_text(encoding="utf-8"))
    e = (d.get("enfants") or {}).get(str(o.get("numero") or 1)) if enfant_du_livre(o) else None
    form = e["form"] if e else d["form"]
    av = form.get("avatar") or {}
    for k, v in (noms or {}).items():
        v = G._name(str(v or ""))
        if not v:
            continue
        if k == "doudou" and isinstance(av.get("doudou"), dict):
            av["doudou"]["nom"] = v
        elif k.startswith(("animaux.", "fratrie.")):
            grp, i = k.split("."); i = int(i)
            if 0 <= i < len(av.get(grp) or []):
                av[grp][i]["nom"] = v
    if isinstance(av.get("problemes"), list):          # les signalements « nom non renseigné » corrigés disparaissent
        av["problemes"] = [x for x in av["problemes"] if "nom non renseigné" not in x and "prénom non renseigné" not in x
                           or any(x.startswith(l.split(" (")[0]) for _, l in _avatar_noms(av))]
    tmp = path.with_suffix(".tmp"); tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8"); os.replace(tmp, path)
    return noms_manquants(o)


def confirm_paid(oid, stripe_sub=None):
    """Paiement reçu (une seule fois, même avec un double webhook) : toutes les commandes du pack sont créées et lancées.
    Les livres sont fabriqués, relus, puis partent ensemble dans un seul colis."""
    if not db.transition(oid, "attente_paiement", "payee", stripe_sub=stripe_sub):
        return False
    o = db.get(oid)
    log(f"commande {oid} payée ({o['formule']})")
    try:
        import cartes_cadeaux
        cartes_cadeaux.consommer(oid)
    except Exception as e:
        log(f"commande {oid} : carte cadeau non consommée ({e})")
    try:
        import affiliation
        affiliation.apres_paiement(oid)             # code partenaire sur la commande : commission « en attente », à valider par Alex
    except Exception as e:
        log(f"commande {oid} : partenaire non noté ({e})")
    if o["formule"] == "relie":                   # livre relié du parcours : fichier déjà figé à la commande, déduction consommée
        import parcours
        parcours.apres_paiement_relie(oid)
    elif o["formule"] == "housse":                  # housse de porte : fichier composé, à commander chez le fournisseur (admin)
        import housses
        housses.apres_paiement(oid)
    elif o["formule"] == "imprime":                 # version imprimée d'un e-book : le livre existe déjà, validé, rien n'est recréé
        try:
            src = db.get(load_book(oid)[0].get("source_ebook") or "")
            db.update(oid, job_id=src["job_id"], pdf=src["pdf"], titre=src["titre"], volume_number=src.get("volume_number"), statut="a_verifier")
            log(f"commande {oid} : version imprimée du livre {src['id']}, prête à imprimer (aucune création)")
        except Exception as e:
            db.update(oid, statut="erreur", erreur=f"Version imprimée : livre d'origine introuvable ({e})")
    else:
        if o.get("projet_id"):                    # livre numérique du parcours « Créer son livre » : crédit pour le livre relié
            import parcours
            parcours.apres_paiement_numerique(oid)
        for b in creer_pack(oid):
            start_book(b, auto=True)
    try:
        comptes.compte_depuis_commande(oid)      # espace client créé automatiquement avec l'e-mail de la commande
    except Exception as e:
        log(f"commande {oid} : espace client non créé : {e}")
    threading.Thread(target=mail_confirmation, args=(oid,), daemon=True).start()
    threading.Thread(target=mail_alerte_commande, args=(oid,), daemon=True).start()
    return True


# ------------------------------------------------------------------ e-book
def jeton_ebook(oid):
    import hmac, hashlib, suivi
    return hmac.new(suivi._secret(), f"ebook:{oid}".encode(), hashlib.sha256).hexdigest()[:24]


def ebook_de(origine):
    """La commande comprend-elle l'e-book (seul ou en ajout) ?"""
    try:
        return bool(load_book(origine)[0].get("ebook"))
    except Exception:
        return False


def liens_ebook(origine, site=None):
    """[{titre, url}] des e-books prêts (livres validés) de la commande."""
    site = (site or os.getenv("PUBLIC_URL") or "").rstrip("/")
    if not ebook_de(origine):
        return []
    out = []
    for b in livres_du_pack(origine):
        if b.get("job_id") and b.get("pdf") and fabrication.est_finalise(A.OUT / b["job_id"]) and (A.OUT / b["job_id"] / b["pdf"]).exists():
            tete = db.get(origine) or {}
            imprimer = f"{site}/imprimer/{b['id']}?j={jeton_ebook(b['id'])}" if paiement.numerique(tete.get("formule")) else None
            if tete.get("projet_id"):                  # parcours « Créer son livre » : Mon livre (relecture, corrections, relié avec déduction)
                import parcours
                pj = parcours.get(tete["projet_id"])
                if pj:
                    imprimer = f"{site}/mon-livre/{pj['id']}?j={pj['jeton']}"
            out.append({"id": b["id"], "titre": b.get("titre") or "son livre", "url": f"{site}/telecharger/{b['id']}.pdf?j={jeton_ebook(b['id'])}",
                        "imprimer": imprimer})
    return out


@bp.get("/imprimer/<oid>")
def page_imprimer(oid):
    """Commander la version imprimée d'un e-book (lien depuis Mon compte et le mail)."""
    import hmac
    if not re.fullmatch(r"[a-f0-9]{12}(-\d{2})?", oid) or not hmac.compare_digest(request.args.get("j", ""), jeton_ebook(oid)):
        abort(404)
    return send_file(Path(__file__).parent / "static" / "imprimer.html", max_age=0)


@bp.get("/api/imprimer/<oid>")
def info_imprimer(oid):
    import hmac
    if not hmac.compare_digest(request.args.get("j", ""), jeton_ebook(oid)):
        abort(404)
    b = db.get(oid) or abort(404)
    f = paiement.FORMULES["imprime"]
    return jsonify(titre=b.get("titre"), prix=f["prix"], port=paiement.frais_port("livre", "FR"), supplement_pays=paiement.SUPPLEMENT_PAYS)


@bp.post("/api/imprimer/<oid>")
def commander_imprime(oid):
    """Crée la commande « version imprimée » (prix d'un livre + livraison) et ouvre le paiement."""
    import hmac
    d = request.get_json(force=True, silent=True) or {}
    if not hmac.compare_digest(str(d.get("j") or ""), jeton_ebook(oid)):
        abort(404)
    b = db.get(oid) or abort(404)
    if not b.get("job_id") or not fabrication.est_finalise(A.OUT / b["job_id"]):
        return jsonify(erreur="Ce livre n'est pas encore prêt."), 400
    addr, err = parse_address(d.get("adresse"))
    if err:
        return jsonify(erreur=err), 400
    if d.get("cgv") is not True:
        return jsonify(erreur="Merci d'accepter les conditions générales de vente."), 400
    form = dict(form_du_livre(b)); form.update(formule="imprime", source_ebook=oid)
    for k in ("ebook", "calendrier", "coloriage", "objets", "code_promo", "couverture_apercu"):
        form.pop(k, None)
    nid = uuid.uuid4().hex[:12]
    folder = STORE / nid; folder.mkdir(parents=True)
    lignes = [("Livre imprimé : version papier de son e-book « " + (b.get("titre") or "son livre") + " »", 1, paiement.FORMULES["imprime"]["prix_livre"], "livre")]
    try:
        port = paiement.frais_port("livre", addr["pays"])
    except PortError as e:
        return jsonify(erreur=str(e)), 503
    lignes.append(("Livraison", 1, port, "port"))
    (folder / "livre.json").write_text(json.dumps({"form": form, "guides": {}, "apercus": {}, "lignes": lignes}, ensure_ascii=False), encoding="utf-8")
    montant = sum(q * u for _, q, u, _ in lignes)
    db.create(id=nid, formule="imprime", email=b["email"], adresse=addr, statut="attente_paiement", montant=montant, origine=nid, numero=1)
    if not paiement.configured():
        return jsonify(id=nid, url=f"/creer?commande={nid}&test=1")
    try:
        sid, url = paiement.checkout(nid, "livre", b["email"], base_url(), pays=addr["pays"])
        sid_ok = sid
    except paiement.StripeError as e:
        db.update(nid, statut="erreur", erreur=str(e))
        return jsonify(erreur=str(e)), 502
    db.update(nid, stripe_session=sid_ok)
    return jsonify(id=nid, url=url)


@bp.get("/telecharger/<oid>.pdf")
def telecharger_ebook(oid):
    """Lien sécurisé de l'e-book (envoyé par mail et visible dans Mon compte)."""
    import hmac
    if not re.fullmatch(r"[a-f0-9]{12}(-\d{2})?", oid) or not hmac.compare_digest(request.args.get("j", ""), jeton_ebook(oid)):
        abort(404)
    b = db.get(oid) or abort(404)
    if not ebook_de(b["origine"] or oid) or not b.get("job_id") or not b.get("pdf") or not fabrication.est_finalise(A.OUT / b["job_id"]):
        abort(404)
    f = A.OUT / b["job_id"] / b["pdf"]
    if not f.exists():
        abort(410)
    nom = re.sub(r"[^\w\- ]+", "", (b.get("titre") or "Mon Héros du Mois"), flags=re.U).strip()[:80] or "livre"
    return send_file(f, mimetype="application/pdf", as_attachment=True, download_name=f"{nom}.pdf")


def livres_du_pack(origine):
    """Livres d'une même commande (hors essais et hors calendrier), dans l'ordre des numéros."""
    return sorted([x for x in db.lister(1000) if x["origine"] == origine and not (x["formule"] or "").startswith("essai")
                   and x["formule"] not in NON_LIVRES], key=lambda x: x["numero"] or 1)


def extras_du_pack(origine):
    """Calendrier, cahier de coloriage de la commande : ils partent dans le même colis que les livres."""
    return sorted([x for x in db.lister(1000) if x["origine"] == origine and x["formule"] in EXTRAS], key=lambda x: x["formule"])


calendriers_du_pack = extras_du_pack


def objets_du_pack(origine):
    """Gourde, tasse, sac de la commande : fabriqués par Printful, dans leur propre colis."""
    return sorted([x for x in db.lister(1000) if x["origine"] == origine and x["formule"] in OBJETS], key=lambda x: x["formule"])


def _creer_objets(oid, o, form, ids):
    for k in form.get("objets") or []:
        if k in OBJETS and k != o["formule"]:                    # objet seul : la commande elle-même est cet objet
            cid = f"{oid}-{k[:3]}"
            if not db.get(cid):
                db.create(id=cid, formule=k, email=o["email"], adresse=o["adresse"], statut="payee", montant=0, origine=oid, numero=0)
            ids.append(cid)
    return ids


def creer_pack(oid):
    """Crée les livres 2..N du pack (une fois) et attribue leurs numéros de collection dans l'ordre. Renvoie les ids à fabriquer."""
    o = db.get(oid)
    form, _ = load_book(oid)
    if o["formule"] in OBJETS:                                   # objet seul (gourde, tasse, sac) : la commande est l'objet
        return _creer_objets(oid, o, form, [oid])
    if o["formule"] in EXTRAS:                                   # calendrier ou cahier seul : la commande est le produit
        ids = [oid]
        for k in EXTRAS:                                         # … et l'autre produit éventuellement ajouté
            if form.get(k) and k != o["formule"]:
                cid = f"{oid}-{k[:3]}"
                if not db.get(cid):
                    db.create(id=cid, formule=k, email=o["email"], adresse=o["adresse"], statut="payee", montant=0, origine=oid, numero=0)
                ids.append(cid)
        return _creer_objets(oid, o, form, ids)
    f = paiement.FORMULES.get(o["formule"]) or {"livres": 1}
    n = f["livres"]
    form, _ = load_book(oid)
    fetes = [c for c in (form.get("fetes") or "").split(",") if c in U.PAR_CLE]
    if o["formule"] == "fetes" and fetes:                         # un livre par fête choisie, dans l'ordre du calendrier
        import datetime
        auj = datetime.date.today()
        def prochaine(c):
            try:
                ds = [d for d in U.dates_fete(c, anniv=form.get("anniversaire")) if d >= auj]
                return min(ds) if ds else datetime.date.max
            except Exception:
                return datetime.date.max
        fetes = sorted(fetes, key=prochaine)
        db.update(oid, univers=U.PAR_CLE[fetes[0]]["nom"])
    ids = [oid]
    existants = {x["numero"]: x["id"] for x in livres_du_pack(oid)}
    for k in range(2, n + 1):
        if k in existants:
            ids.append(existants[k]); continue
        cid = f"{oid}-{k:02d}"
        univers = U.PAR_CLE[fetes[k - 1]]["nom"] if o["formule"] == "fetes" and len(fetes) >= k else None
        db.create(id=cid, formule=o["formule"], email=o["email"], adresse=o["adresse"], statut="payee", montant=0,
                  origine=oid, numero=k, univers=univers)
        ids.append(cid)
    if f.get("multi"):                                           # un livre par enfant : chacun est le n° 1 de sa collection
        for cid in ids:
            if not db.get(cid).get("volume_number"):
                db.update(cid, volume_number=1)
    for cid in ids:                                              # numéros de collection 1, 2, 3… dans l'ordre du pack
        db.assign_volume(cid)
    for k in EXTRAS:                                             # calendrier / cahier ajouté aux livres : même colis
        if form.get(k):
            cid = f"{oid}-{k[:3]}"
            if not db.get(cid):
                db.create(id=cid, formule=k, email=o["email"], adresse=o["adresse"], statut="payee", montant=0, origine=oid, numero=0)
            ids.append(cid)
    return _creer_objets(oid, o, form, ids)


def check_fetes(s, jour=None):
    """Pack fêtes : lance le livre de chaque fête qui approche (une seule fois par fête et par an), dans la limite du pack."""
    if not s or s["formule"] != "fetes" or s["statut"] != "actif":
        return []
    form, _ = load_book(s["commande_origine"])
    cles = [c for c in (form.get("fetes") or "").split(",") if c in U.PAR_CLE]
    faites = json.loads(s.get("faites") or "[]")
    lances = []
    for k, nom, d in U.fetes_dues(cles, faites, jour=jour, anniv=form.get("anniversaire")):
        s = db.sub_get(s["id"])
        if (s["livres_restants"] or 0) <= 0:
            break
        faites.append(k)
        db.sub_update(s["id"], faites=json.dumps(faites))
        lances.append(next_book(s, univers=nom))
    return lances


_start_lock = threading.Lock()


def start_book(oid, auto=False, reprise=False):
    with _start_lock:                             # vérification + lancement d'un seul tenant (requêtes simultanées)
        return _start_book(oid, auto, reprise)


def _start_book(oid, auto=False, reprise=False):
    o = db.get(oid)
    if A.JOBS.get(o["job_id"] or "", {}).get("etat") in ("en_cours", "validation"):
        return False                              # double clic / double webhook : un seul travail par livre
    if o["job_id"] and fabrication.est_finalise(A.OUT / o["job_id"]):
        raise RuntimeError("livre finalisé : il est servi tel quel, jamais refabriqué (une modification = nouvelle version, à la main)")
    essai = o["formule"].split("_", 1)[1] if (o["formule"] or "").startswith("essai_") else None
    o = db.get(oid)
    form, refs = load_book(o["origine"])
    enfant = enfant_du_livre(o)
    if enfant:                                    # livre d'un autre enfant de la même commande : son avatar, son histoire, n° 1 de sa collection
        form, refs = enfant
        form = dict(form, numero="01")
    elif o["formule"] in NON_LIVRES:              # calendrier, coloriage, objets : mêmes avatars, leur propre chaîne
        form = dict(form, produit=o["formule"])
    elif o["origine"] != oid:                     # livre du mois suivant : nouveau thème, nouvel univers
        n = o["numero"]
        form = dict(form, numero=f"{n:02d}", theme=THEMES[(THEMES.index(form["theme"]) + n - 1) % len(THEMES)] if form.get("theme") in THEMES else THEMES[n % len(THEMES)],
                    univers=UNIVERS[(UNIVERS.index(form["univers"]) + n - 1) % len(UNIVERS)] if form.get("univers") in UNIVERS else UNIVERS[n % len(UNIVERS)])
        form.pop("precision", None)               # le mot du parent concernait le premier livre
        choix = (form.get("suite") or [])[n - 2] if 0 <= n - 2 < len(form.get("suite") or []) else {}
        if choix.get("theme"):                    # aventure choisie par le parent à la commande
            form["theme"] = choix["theme"]
        if choix.get("univers") in UNIVERS:
            form["univers"] = choix["univers"]
    else:
        form = dict(form, numero=f"{o['numero']:02d}")
    if (o["origine"] != oid and not enfant) or o["formule"] in NON_LIVRES or o.get("univers"):
        form.pop("couverture_apercu", None)      # l'aperçu ne vaut que pour le livre 1 (ou celui de son enfant), dans l'univers vu
    if o.get("univers") and o["formule"] not in NON_LIVRES:   # livre de fête : univers imposé
        form = dict(form, univers=o["univers"])
    if o["formule"] not in NON_LIVRES and U.cle_de(form.get("univers")) == "anniversaire" and not (form.get("parcours") or {}).get("age_fete"):   # il a un an de plus le jour J (sauf âge à fêter saisi tel quel)
        try:
            depuis = int((time.time() - db.get(o["origine"] or oid)["cree"]) // (365.25 * 86400))
            form = dict(form, age=str(int(form["age"]) + 1 + depuis))
            if str(form.get("naissance") or "").isdigit():      # année de naissance connue : l'âge exact du jour J
                import datetime
                form = dict(form, age=str(max(0, min(12, datetime.date.today().year + (1 if datetime.date.today().strftime("%m-%d") > (form.get("anniversaire") or "12-31") else 0) - int(form["naissance"])))))
        except (ValueError, TypeError, KeyError):
            pass
    if o["formule"] not in NON_LIVRES:
        form = dict(form, volume_number=db.assign_volume(oid))  # volumeNumber : attribué une fois, jamais changé
    job_id = o["job_id"] or oid
    if not reprise and (A.OUT / job_id).exists() and any((A.OUT / job_id).glob("*.png")):
        # « refaire » : l'ancien dossier est gardé à part, la nouvelle version a son propre dossier, le MÊME budget (la commande)
        n = 2
        while (A.OUT / f"{oid}-v{n}").exists(): n += 1
        job_id = f"{oid}-v{n}"
    folder = A.OUT / job_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".commande").write_text(oid)
    db.update(oid, statut="generation", job_id=job_id, erreur=None, tentatives=(o.get("tentatives") or 0) + 1 if reprise else 1)
    A.start_job(job_id, form, refs, auto=auto, on_end=lambda j, job: book_done(oid, job), reprise=reprise, essai=essai)
    return True


def book_done(oid, job):
    if job["etat"] != "termine":
        db.update(oid, statut="erreur", erreur="Fabrication : " + str(job.get("erreur", "inconnue")), cout=job.get("cout"))
        log(f"commande {oid} : erreur de fabrication {job.get('erreur')}")
        return
    db.update(oid, statut="a_verifier", pdf=job["pdf"], titre=job["titre"], controle=job.get("controle") or [], cout=job.get("cout"))
    for f in (A.OUT / job.get("_id", oid)).glob("*_brut.png"):      # place disque : on ne garde que les images finales
        f.unlink(missing_ok=True)
    for f in (A.OUT / job.get("_id", oid)).glob("*_essai*.png"):
        f.unlink(missing_ok=True)
    for x in ("rendu", "refs"):                                    # pages de rendu et copies de références : temporaires
        shutil.rmtree(A.OUT / (db.get(oid)["job_id"] or oid) / x, ignore_errors=True)
    log(f"commande {oid} : livre prêt « {job['titre']} », " + ("finalisé" if job.get("finalise") else "à relire"))
    if job.get("finalise"):
        _mail_pret_async(oid)
    if auto_print() and not job.get("controle") and not db.get(oid)["formule"].startswith("essai"):
        try:
            send_to_print(oid)
        except Exception as e:
            db.update(oid, erreur=f"Impression automatique : {e}")


@bp.get("/api/commandes/<oid>")
def order_status(oid):
    o = db.get(oid) or abort(404)
    sid = request.args.get("session_id")
    if o["statut"] == "attente_paiement" and sid and sid == o["stripe_session"] and paiement.configured():
        try:                                       # retour de Stripe : on vérifie directement (utile sans webhook en local)
            s = paiement.session(sid)
            if s.get("payment_status") in ("paid", "no_payment_required") or s.get("status") == "complete":
                confirm_paid(oid, s.get("subscription"))
                o = db.get(oid)
        except paiement.StripeError as e:
            log(f"vérification Stripe {oid} : {e}")
    try:
        f0 = load_book(o["origine"] or oid)[0]
        avec_cal = o["formule"] == "calendrier" or bool(f0.get("calendrier"))
        avec_colo = o["formule"] == "coloriage" or bool(f0.get("coloriage"))
        objs = f0.get("objets") or []
    except Exception:
        avec_cal = avec_colo = False; objs = []
    return jsonify(id=oid, statut=o["statut"], formule=o["formule"], job=o["job_id"], titre=o["titre"], calendrier=avec_cal, coloriage=avec_colo, objets=objs,
                   montant=o["montant"],
                   test=not paiement.configured())


@bp.post("/api/commandes/<oid>/paiement-test")
def order_test_payment(oid):
    """Paiement simulé : uniquement quand Stripe n'est pas configuré (essais en local)."""
    if paiement.configured():
        abort(403)
    db.get(oid) or abort(404)
    confirm_paid(oid)
    return jsonify(ok=True)


@bp.post("/api/stripe/webhook")
def stripe_webhook():
    try:
        ev = paiement.verify_webhook(request.get_data(), request.headers.get("Stripe-Signature"))
    except paiement.StripeError as e:
        return jsonify(erreur=str(e)), 400
    t, o = ev.get("type"), (ev.get("data") or {}).get("object") or {}
    try:
        if t in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
            oid = (o.get("metadata") or {}).get("commande") or o.get("client_reference_id")
            if oid and db.get(oid) and o.get("payment_status") in ("paid", "no_payment_required"):
                confirm_paid(oid, o.get("subscription"))
        elif t in ("checkout.session.expired", "checkout.session.async_payment_failed"):
            oid = (o.get("metadata") or {}).get("commande") or o.get("client_reference_id")
            if oid and (db.get(oid) or {}).get("formule") == "relie":       # paiement relié abandonné : la déduction redevient disponible
                import parcours
                parcours.liberer_credit(oid)
        elif t == "invoice.paid" and o.get("billing_reason") == "subscription_cycle":
            s = db.sub_find(stripe_sub=paiement.invoice_subscription(o))
            if s and s["formule"] == "fetes":                     # mensualité du pack : pas de livre, on compte
                n = (s.get("paiements") or 1) + 1
                db.sub_update(s["id"], paiements=n)
                if n >= 12:
                    paiement.stop_after_period(s["stripe_sub"])
            elif s and s["statut"] == "actif":
                next_book(s)
        elif t == "customer.subscription.deleted":
            s = db.sub_find(stripe_sub=o.get("id"))
            if s and not (s["formule"] == "fetes" and (s.get("paiements") or 0) >= 12):
                db.sub_update(s["id"], statut="arrete")         # pack fêtes payé en entier : les livres restants restent dus
    except Exception:
        traceback.print_exc()
        return jsonify(erreur="traitement"), 500
    return jsonify(ok=True)


def next_book(s, univers=None):
    """Livre suivant d'un abonnement (numéro +1), fabriqué sans validation du parent. `univers` : imposé (livre de fête)."""
    n = (s["numero"] or 0) + 1
    o = db.get(s["commande_origine"])
    oid = s["commande_origine"] if (s["formule"] == "fetes" and n == 1) else uuid.uuid4().hex[:12]   # 1er livre du pack = la commande
    if oid == s["commande_origine"]:
        db.update(oid, statut="payee", univers=univers, numero=1)
    else:
        db.create(id=oid, formule=s["formule"], email=o["email"], adresse=o["adresse"], statut="payee", montant=0,
                  abonnement_id=s["id"], origine=s["commande_origine"], numero=n, stripe_sub=s["stripe_sub"], univers=univers)
    left = s["livres_restants"] - 1 if s["livres_restants"] is not None else None
    db.sub_update(s["id"], numero=n, livres_restants=left,
                  prochain=(time.time() + MOIS) if s["prochain"] is not None and (left is None or left > 0) else None,
                  statut="termine" if left == 0 else s["statut"])
    log(f"abonnement {s['id']} : livre n°{n} (commande {oid}){' – ' + univers if univers else ''}")
    if left == 0 and s["formule"] == "mensuel" and s.get("stripe_sub") and paiement.configured():
        try:                                       # abonnement offert : dernier livre lancé, plus aucun prélèvement
            paiement.stop_after_period(s["stripe_sub"])
        except Exception:
            traceback.print_exc()
    start_book(oid, auto=True)
    return oid


def _scheduler():
    """Toutes les heures : livres des abonnements (mensuel sans Stripe, fêtes qui approchent) et suivi des impressions Lulu."""
    while True:
        time.sleep(int(os.getenv("SCHEDULER_SECONDS", "3600")))
        try:
            for s in db.due_subs():
                next_book(s)
            for s in db.subs("actif"):
                if s["formule"] == "fetes":
                    check_fetes(s)
            purge_old()
            try:
                import parcours
                parcours.purger_photos()           # photos privées : effacées après le délai annoncé
            except Exception:
                traceback.print_exc()
            try:
                import avis
                avis.demander_auto()               # une demande d'avis, 10 jours après l'expédition
            except Exception:
                traceback.print_exc()
            if lulu.configured():
                for o in db.lister(statut="envoyee_impression"):
                    refresh_print(o["id"])
        except Exception:
            traceback.print_exc()


def _taille(p):
    p = Path(p)
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0


def place_disque():
    """Ce qui occupe le disque (volume Railway), par catégorie, en Mo."""
    D = budget.DATA
    cats = {"livres et produits (output)": A.OUT, "sauvegardes (zip)": D / "sauvegardes", "commandes (avatars)": STORE,
            "portraits en cache": Path(A.generator.REF_DIR), "avatars en cache": Path(A.generator.CACHE)}
    out = {k: round(_taille(v) / 1e6, 1) for k, v in cats.items()}
    tmp = 0
    for d in A.OUT.iterdir() if A.OUT.exists() else []:
        if d.is_dir():
            tmp += sum(_taille(d / x) for x in ("rendu", "refs", "refusees")) + sum(f.stat().st_size for f in d.glob("*_brut.png"))
    out["dont fichiers temporaires effaçables"] = round(tmp / 1e6, 1)
    try:
        st = shutil.disk_usage(D)
        out["_disque"] = {"total_mo": round(st.total / 1e6), "libre_mo": round(st.free / 1e6), "utilise_mo": round(st.used / 1e6)}
    except OSError:
        pass
    return out


def nettoyer_disque():
    """Libère de la place SANS toucher à ce qui sert : pages de rendu intermédiaires, copies de références, images brutes,
    images refusées archivées, essais de plus de 3 jours, livres jamais commandés. Les livres, calendriers et cahiers, leurs
    images, PDF, aperçus, portraits et sauvegardes sont gardés."""
    libere = 0
    en_cours = {o["job_id"] for o in db.lister(1000) if A.JOBS.get(o["job_id"] or "", {}).get("etat") in ("en_cours", "validation")}
    essais_vieux = {o["job_id"] for o in db.lister(1000) if (o["formule"] or "").startswith("essai") and o["maj"] < time.time() - 3 * 86400}
    for d in (A.OUT.iterdir() if A.OUT.exists() else []):
        if not d.is_dir() or d.name in en_cours:
            continue
        if d.name in essais_vieux or (not (d / ".commande").exists() and d.stat().st_mtime < time.time() - 86400):
            libere += _taille(d); shutil.rmtree(d, ignore_errors=True); continue
        for x in ("rendu", "refs", "refusees", "_calibrage"):
            if (d / x).exists():
                libere += _taille(d / x); shutil.rmtree(d / x, ignore_errors=True)
        for f in list(d.glob("*_brut.png")) + list(d.glob("_vignette_admin_*.jpg")):
            libere += f.stat().st_size; f.unlink(missing_ok=True)
    return round(libere / 1e6, 1)


def purge_old(days=int(os.getenv("PURGE_JOURS", "30"))):
    """Livres expédiés depuis plus de `days` jours : fichiers effacés (données de l'enfant, place disque)."""
    limit = time.time() - days * 86400
    for o in db.lister(1000, statut="expediee"):
        if o["maj"] < limit and o["job_id"] and (A.OUT / o["job_id"]).exists():
            shutil.rmtree(A.OUT / o["job_id"], ignore_errors=True)
            db.update(o["id"], pdf=None)


# ------------------------------------------------------------------ impression
def est_calendrier(folder):
    """Produit Lulu autre qu'un livre (calendrier, cahier de coloriage)."""
    return produit_de(folder) in (calendrier, coloriage)


def build_cover(oid):
    """Couverture Lulu en une pièce (4e | tranche | 1re) aux dimensions données par Lulu pour 24 pages."""
    o = db.get(oid)
    folder = A.OUT / o["job_id"]
    mod = produit_de(folder)
    if mod is objets:
        raise RuntimeError("pas de couverture pour un objet Printful")
    if mod:                                       # calendrier / coloriage : couverture aux dimensions Lulu du produit
        dims = calendrier.dimensions_couverture() if mod is calendrier else coloriage.dimensions_couverture(coloriage.pages_impression(folder))
        info = mod.couverture_impression(folder, dims)
        info["dimensions_lulu"] = bool(dims)
        return info
    if (folder / "livre.json").exists() and not (folder / "histoire.json").exists():
        # livre du procédé actuel : couverture à plat recomposée par code à partir des fichiers enregistrés (aucun appel IA)
        book = json.loads((folder / "livre.json").read_text(encoding="utf-8"))
        form = form_du_livre(o)
        dims = fabrication.dimensions_couverture()
        info = fabrication.couverture_a_plat(book, folder / "impression_couverture.pdf", folder, book.get("volumeNumber") or o.get("volume_number") or 1,
                                             form.get("prenom") or "", dims)
        info["dimensions_lulu"] = bool(dims)
        return info
    story = json.loads((folder / "histoire.json").read_text(encoding="utf-8")) if (folder / "histoire.json").exists() else None
    if story is None:
        raise RuntimeError("histoire.json introuvable : livre démo ?")
    pages = 24
    if lulu.configured():
        w, h = lulu.cover_dimensions(pages)
        exact = True
    else:                                           # estimation (couverture rigide : ~0,75 po de rabat, tranche ~0,25 po)
        w, h = 2 * (A.layout.PAGE + 54) + 18, A.layout.PAGE + 108
        exact = False
    cover = folder / "image_00.png"
    amb = A.layout.procedural_ambiance(A.layout.load(cover), story.get("univers"), 99)
    info = A.layout.build_cover(story, cover, amb, folder / "impression_couverture.pdf", w, h)
    info["dimensions_lulu"] = exact
    return info


def _verifier_imprimable(b):
    """Un livre du pack est-il prêt pour l'imprimeur ? (finalisé, couverture au gabarit, numéro du dos validé)"""
    if b["statut"] not in ("a_verifier", "erreur") or not b["job_id"]:
        raise RuntimeError(f"livre n°{b['numero']} : statut {b['statut']}, pas prêt")
    folder = A.OUT / b["job_id"]
    if est_calendrier(folder):
        if not fabrication.est_finalise(folder):
            raise RuntimeError(f"{NOMS_EXTRAS.get(b['formule'], 'produit')} non finalisé (à relire) : valide-le avant l'impression.")
        info = build_cover(b["id"])
        if not info["pret_a_imprimer"]:
            raise RuntimeError(f"{NOMS_EXTRAS.get(b['formule'], 'produit').capitalize()} NON prêt à imprimer : " + " ".join(info["problemes"]))
    elif (folder / "livre.json").exists() and not (folder / "histoire.json").exists():
        if not fabrication.est_finalise(folder):
            raise RuntimeError(f"livre n°{b['numero']} non finalisé (à relire) : valide-le avant l'impression.")
        info = build_cover(b["id"])
        if not info["pret_a_imprimer"]:
            raise RuntimeError("Couverture NON prête à imprimer : " + " ".join(info["problemes"]))
    elif not (folder / "impression_interieur.pdf").exists():
        raise RuntimeError("impression_interieur.pdf introuvable")
    else:
        build_cover(b["id"])


# ------------------------------------------------------------------ grand livre A4 (plusieurs histoires en un livre)
def dossier_grand(origine):
    return A.OUT / f"{origine}-grand"


def jeton_grand(origine):
    import hmac, hashlib, suivi
    return hmac.new(suivi._secret(), f"grand:{origine}".encode(), hashlib.sha256).hexdigest()[:24]


def composer_grand(origine):
    """Recompose le grand livre A4 à partir des histoires VALIDÉES de la commande (aucun appel IA). Renvoie les infos du livre."""
    tete = db.get(origine)
    if not paiement.grand(tete["formule"]):
        raise RuntimeError("cette commande n'est pas un grand livre")
    n = paiement.FORMULES[tete["formule"]]["livres"]
    livres = livres_du_pack(origine)
    if len(livres) < n:
        raise RuntimeError(f"{len(livres)}/{n} histoires créées")
    faites = [b for b in livres if b.get("job_id") and fabrication.est_finalise(A.OUT / b["job_id"])]
    if len(faites) < n:
        raise RuntimeError(f"{len(faites)}/{n} histoires validées : le grand livre se compose quand chaque histoire est relue et validée")
    form, _ = load_book(origine)
    cadeau = {"de": form["cadeau_de"], "message": form.get("cadeau_message", "")} if form.get("cadeau_de") else None
    out = dossier_grand(origine)
    dossiers = [A.OUT / b["job_id"] for b in livres[:n]]
    info = recueil.composer(dossiers, out, form.get("prenom") or "", cadeau=cadeau)
    try:
        dims = recueil.dimensions(info["pages"])
    except Exception as e:
        log(f"grand livre {origine} : gabarit de couverture indisponible ({e})"); dims = None
    info["couverture"] = recueil.couverture(dossiers, out / "impression_couverture.pdf", form.get("prenom") or "", cadeau=cadeau, dims=dims, pages=info["pages"])
    recueil.apercu_png(out / info["pdf"], out / "apercu_couverture.png", 0)
    (out / "recueil.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    return info


@bp.get("/impression-grand/<origine>/<jeton>/<name>")
def print_file_grand(origine, jeton, name):
    """Fichiers du grand livre A4 téléchargés par Lulu (lien secret propre à la commande)."""
    if not re.fullmatch(r"[a-f0-9]{12}", origine) or not secrets.compare_digest(jeton_grand(origine), jeton) or name not in ("interieur.pdf", "couverture.pdf"):
        abort(404)
    p = dossier_grand(origine) / f"impression_{name}"
    return send_file(p, mimetype="application/pdf") if p.exists() else abort(404)


@bp.get("/admin/grand/<origine>/<name>")
def admin_file_grand(origine, name):
    if not admin_ok():
        abort(403)
    if not re.fullmatch(r"[a-f0-9]{12}", origine) or not re.match(r"^[\w\-. ]+\.(pdf|png|json)$", name):
        abort(404)
    p = dossier_grand(origine) / name
    return send_file(p) if p.exists() else abort(404)


def send_to_print(oid):
    """Envoie TOUTE la commande chez les imprimeurs : livres + calendrier + cahier chez Lulu (un seul colis), objets chez Printful
    (une seule commande, son propre colis). Refusé tant qu'un produit n'est pas prêt. Ce qui est déjà parti n'est jamais renvoyé."""
    o = db.get(oid)
    if (o["formule"] or "").startswith("essai"):
        raise RuntimeError("livre d'essai : pas d'impression")
    origine = o["origine"] or oid
    livres, cals, objs = livres_du_pack(origine), extras_du_pack(origine), objets_du_pack(origine)
    tete = db.get(origine)
    if paiement.numerique(tete["formule"]):                 # e-book : livré par lien, seul un calendrier ou un cahier ajouté part chez Lulu
        livres = []
        if not cals and not objs:
            raise RuntimeError("e-book : rien à imprimer, il est livré par lien de téléchargement (mail et Mon compte)")
    if (lulu.configured() and lulu.env() == "production" and not factures.paiement_reel(tete)
            and os.getenv("IMPRESSION_SANS_PAIEMENT") != "1"):
        raise RuntimeError("Commande payée en mode test (ou simulée) : pas d'impression réelle, elle te coûterait sans rien rapporter. "
                           "Archive-la ou supprime-la. (Pour forcer un tirage d'essai : variable IMPRESSION_SANS_PAIEMENT=1.)")
    attendus = 0 if paiement.numerique(tete["formule"]) else (paiement.FORMULES.get(tete["formule"]) or {"livres": len(livres)})["livres"]
    if len(livres) < attendus:
        raise RuntimeError(f"pack incomplet : {len(livres)}/{attendus} livres créés")
    parti = lambda b: b["statut"] in ("envoyee_impression", "expediee")
    lulu_items = livres + cals
    a_lulu = [b for b in lulu_items if not parti(b)] if not any(parti(b) for b in lulu_items) else []
    a_pf = [b for b in objs if not parti(b) and not b.get("printful_id")]
    tout = a_lulu + a_pf
    if not tout:
        raise RuntimeError("cette commande est déjà chez l'imprimeur")
    pas_prets = [b for b in tout if b["statut"] not in ("a_verifier", "erreur") or not b["job_id"]
                 or (((A.OUT / b["job_id"] / "livre.json").exists() or produit_de(A.OUT / b["job_id"]) is not None)
                     and not fabrication.est_finalise(A.OUT / b["job_id"]))]
    if pas_prets:
        raise RuntimeError("Non finalisé (à relire) : valide-le avant l'impression." if len(tout) == 1 else
                           f"{len(tout) - len(pas_prets)}/{len(tout)} prêts : le colis part quand tout est finalisé (validé)")
    if a_lulu and not lulu.configured():
        raise RuntimeError("Clés Lulu absentes (.env : LULU_CLIENT_KEY, LULU_CLIENT_SECRET).")
    if a_pf and not printful.configured():
        raise RuntimeError("PRINTFUL_API_KEY absent dans Railway : les objets ne peuvent pas partir chez Printful.")
    pub = os.getenv("PUBLIC_URL", "").rstrip("/")
    if not pub.startswith("https://"):
        raise RuntimeError("Les imprimeurs téléchargent les fichiers : renseigne PUBLIC_URL (adresse https publique du site).")
    grand = paiement.grand(tete["formule"])
    for b in a_lulu:
        if grand and b["formule"] not in EXTRAS:          # histoire du grand livre : imprimée dans le livre A4, pas seule
            continue
        _verifier_imprimable(b)
    if grand and any(b["formule"] not in EXTRAS for b in a_lulu):
        info = composer_grand(origine)
        bloque = info["problemes"] + info["couverture"]["problemes"]
        if bloque:
            raise RuntimeError("Grand livre NON prêt à imprimer : " + " ; ".join(bloque))
    job = {}
    if a_lulu:
        job = _envoyer_lulu(origine, tete, a_lulu, pub)
    if a_pf:
        pf = _envoyer_printful(origine, tete, a_pf, pub)
        job = job or {"id": pf.get("id"), "printful": True}
        job["printful_id"] = pf.get("id"); job["printful_statut"] = pf.get("status")
    return job


def _envoyer_lulu(origine, tete, tout, pub):
    livres = [b for b in tout if b["formule"] not in EXTRAS]
    cals = [b for b in tout if b["formule"] in EXTRAS]
    items = []
    grand = paiement.grand(tete["formule"]) and bool(livres)
    if grand:                                    # les histoires partent en UN grand livre A4
        info = json.loads((dossier_grand(origine) / "recueil.json").read_text(encoding="utf-8"))
        j = jeton_grand(origine)
        items.append({"id": f"{origine}-grand", "titre": info["titre"], "pod": recueil.POD,
                      "interieur": f"{pub}/impression-grand/{origine}/{j}/interieur.pdf", "couverture": f"{pub}/impression-grand/{origine}/{j}/couverture.pdf"})
    for b in tout:
        if grand and b["formule"] not in EXTRAS:
            continue
        jeton = b["jeton"] or secrets.token_urlsafe(24)
        db.update(b["id"], jeton=jeton)
        it = {"id": b["id"], "titre": b["titre"] or "Mon Héros du Mois",
              "interieur": f"{pub}/impression/{b['id']}/{jeton}/interieur.pdf", "couverture": f"{pub}/impression/{b['id']}/{jeton}/couverture.pdf"}
        if b["formule"] in EXTRAS:
            it["pod"] = EXTRAS[b["formule"]].POD
        if (b.get("quantite") or 1) > 1:              # livre relié en plusieurs exemplaires : même fichier, quantité Lulu
            it["quantite"] = int(b["quantite"])
        items.append(it)
    cost = lulu.cost_lignes(([(info["pages"], recueil.POD, 1)] if grand else [(24, lulu.POD_PACKAGE, sum(int(b.get("quantite") or 1) for b in livres))]) + [(pages_extra(b["formule"], A.OUT / b["job_id"]), EXTRAS[b["formule"]].POD, 1) for b in cals],
                            tete["adresse"], tete["email"])
    job = lulu.create_print_job(origine, items, tete["adresse"], tete["email"])
    st = (job.get("status") or {}).get("name")
    quoi = " + ".join(([f"grand livre A4 ({len(livres)} histoires)" if grand else f"{len(livres)} livre(s)"] if livres else []) + [NOMS_EXTRAS[b["formule"]] for b in cals])
    for b in tout:
        db.update(b["id"], statut="envoyee_impression", lulu_id=str(job.get("id")), lulu_statut=st,
                  lulu_cout=f"{cost['total_ttc']} {cost['devise']} (colis : {quoi})" if b is tout[0] else None, erreur=None)
    log(f"commande {origine} ({quoi}) envoyée à Lulu ({lulu.env()}) : travail {job.get('id')}, {cost['total_ttc']} {cost['devise']}")
    return job


def printful_confirme_auto():
    """PRINTFUL_CONFIRMER=1 : la commande Printful est confirmée (fabriquée, facturée) dès l'envoi. Sinon : brouillon."""
    return os.getenv("PRINTFUL_CONFIRMER", "") == "1"


def _envoyer_printful(origine, tete, objs, pub):
    items = []
    for b in objs:
        jeton = b["jeton"] or secrets.token_urlsafe(24)
        db.update(b["id"], jeton=jeton)
        items.append(objets.items_printful(A.OUT / b["job_id"], lambda n, b=b, j=jeton: f"{pub}/objet/{b['id']}/{j}/{n}"))
    pf = printful.creer_commande(f"mhdm-{origine}", tete["adresse"], tete["email"], items, confirmer=printful_confirme_auto())
    c = pf.get("costs") or {}
    quoi = " + ".join(NOMS_EXTRAS[b["formule"]] for b in objs)
    for b in objs:
        db.update(b["id"], statut="envoyee_impression", printful_id=str(pf.get("id")), printful_statut=pf.get("status"),
                  lulu_cout=f"{c.get('total')} {c.get('currency') or ''} (Printful : {quoi})" if b is objs[0] else None, erreur=None)
    log(f"commande {origine} ({quoi}) envoyée à Printful ({pf.get('status')}) : commande {pf.get('id')}, {c.get('total')} {c.get('currency')}")
    return pf


def verifier_fichiers_lulu(oid, attente=55):
    """Outil de validation de Lulu sur les fichiers RÉELS de ce livre ou de ce calendrier (aucune commande, aucun paiement).
    Calendrier accepté (intérieur et couverture) : noté une fois pour toutes pour ce code produit."""
    o = db.get(oid)
    folder = A.OUT / (o["job_id"] or "_")
    if not (folder / "impression_interieur.pdf").exists() or not (folder / "impression_couverture.pdf").exists():
        raise RuntimeError("fichiers d'impression absents")
    if not lulu.configured():
        raise RuntimeError("Clés Lulu absentes")
    pub = os.getenv("PUBLIC_URL", "").rstrip("/")
    if not pub.startswith("https://"):
        raise RuntimeError("Lulu doit télécharger les PDF : renseigne PUBLIC_URL (adresse https publique du site).")
    mod = produit_de(folder)
    cal = mod is not None
    if cal:
        build_cover(oid)
    jeton = o["jeton"] or secrets.token_urlsafe(24)
    db.update(oid, jeton=jeton)
    pod, pages = (mod.POD, pages_extra(o["formule"], folder)) if cal else (lulu.POD_PACKAGE, fabrication.PAGES_IMPRESSION)
    ids = {"interior": lulu.valider("interior", f"{pub}/impression/{oid}/{jeton}/interieur.pdf", pod).get("id"),
           "cover": lulu.valider("cover", f"{pub}/impression/{oid}/{jeton}/couverture.pdf", pod, pages).get("id")}
    res, t0 = {}, time.time()
    while time.time() - t0 < attente:
        time.sleep(5)
        for k, vid in ids.items():
            if res.get(k, {}).get("status") not in ("VALIDATED", "NORMALIZED", "ERROR"):
                res[k] = lulu.etat_validation(k, vid)
        if all(r.get("status") in ("VALIDATED", "NORMALIZED", "ERROR") for r in res.values()) and len(res) == 2:
            break
    ok = len(res) == 2 and all(r.get("status") in ("VALIDATED", "NORMALIZED") for r in res.values())
    if ok and cal:
        (budget.DATA / f"lulu_{o['formule']}_valide.json").write_text(json.dumps({"pod": mod.POD, "le": time.strftime("%Y-%m-%d %H:%M"),
                                                                             "commande": oid, "resultats": res}, ensure_ascii=False))
    out = {k: {"statut": r.get("status") or "en cours", "pages": r.get("page_count"), "erreurs": r.get("errors") or r.get("error")}
           for k, r in res.items()}
    return {"ok": ok, "calendrier": cal, "pod": pod, "resultats": out, "en_cours": not ok and any(v["statut"] == "en cours" for v in out.values())}


def refresh_print(oid):
    o = db.get(oid)
    if o.get("printful_id"):                          # objet Printful : statut et suivi de la commande Printful
        st = printful.commande(o["printful_id"])
        kw = dict(printful_statut=st["statut"], suivi=st["suivi"] or None)
        if st["statut"] == "fulfilled" or st["suivi"]:
            kw["statut"] = "expediee"
        elif st["statut"] in ("canceled", "failed", "archived"):
            kw.update(statut="erreur", erreur=f"Printful : {st['statut']}")
        for b in [x for x in objets_du_pack(o["origine"] or oid) if x.get("printful_id") == o["printful_id"]]:
            db.update(b["id"], **kw)
        return db.get(oid)
    st = lulu.status(o["lulu_id"])
    kw = dict(lulu_statut=st["statut"], suivi=st["suivi"] or None)
    if st["statut"] == "SHIPPED":
        kw["statut"] = "expediee"
    elif st["statut"] in ("REJECTED", "ERROR", "CANCELED"):
        kw.update(statut="erreur", erreur=f"Lulu : {st['statut']} {st.get('message') or ''}")
    r = db.update(oid, **kw)
    if st["statut"] == "SHIPPED" and o["statut"] != "expediee":        # colis parti : le client reçoit le lien de suivi (une fois)
        threading.Thread(target=mail_expedition, args=(o["origine"] or oid,), daemon=True).start()
    return r


@bp.get("/impression/<oid>/<jeton>/<name>")
def print_file(oid, jeton, name):
    """Fichiers téléchargés par Lulu (lien secret propre à chaque commande)."""
    o = db.get(oid)
    if not o or not o["jeton"] or not secrets.compare_digest(o["jeton"], jeton) or name not in ("interieur.pdf", "couverture.pdf"):
        abort(404)
    p = A.OUT / o["job_id"] / f"impression_{name}"
    return send_file(p, mimetype="application/pdf") if p.exists() else abort(404)


@bp.get("/objet/<oid>/<jeton>/<name>")
def objet_file(oid, jeton, name):
    """Fichiers d'impression téléchargés par Printful (lien secret propre à chaque objet)."""
    o = db.get(oid)
    if not o or not o["jeton"] or not secrets.compare_digest(o["jeton"], jeton) or not re.match(r"^impression_[a-z0-9_]+\.png$", name):
        abort(404)
    p = A.OUT / (o["job_id"] or "_") / name
    return send_file(p, mimetype="image/png") if p.exists() else abort(404)


# ------------------------------------------------------------------ administration
def admin_ok():
    code = os.getenv("ADMIN_CODE", "")
    given = request.args.get("code") or request.headers.get("X-Admin") or request.form.get("code") or ""
    if code:
        return secrets.compare_digest(code, given)
    if os.getenv("PUBLIC_URL") or os.getenv("RAILWAY_ENVIRONMENT"):
        return False                                       # site en ligne : ADMIN_CODE obligatoire
    return request.remote_addr in ("127.0.0.1", "::1")      # sans ADMIN_CODE : uniquement depuis ton ordinateur


@bp.get("/admin")
def admin():
    if not admin_ok():
        abort(403)
    return send_file(A.ROOT / "static" / "admin.html")


@bp.get("/admin/api/commandes")
def admin_list():
    if not admin_ok():
        abort(403)
    rows = db.lister()
    for r in rows:
        r.pop("jeton", None)
        r["fichiers"] = sorted([p.name for p in (A.OUT / (r["job_id"] or "_")).glob("*.pdf") if p.name != "apercu.pdf" or r["pdf"] == "apercu.pdf"],
                               key=lambda n: n.startswith("impression_")) + \
                        (["controle.json"] if (A.OUT / (r["job_id"] or "_") / "controle.json").exists() else []) + \
                        sorted(p.name for p in (A.OUT / (r["job_id"] or "_")).glob("planche_contact_*.jpg"))
        folder = A.OUT / (r["job_id"] or "_")
        r["finalise"] = folder.exists() and fabrication.est_finalise(folder)
        r["vignette"] = folder.exists() and bool(_couverture(folder))
        job = A.JOBS.get(r["job_id"] or "") or {}
        r["en_cours"] = job.get("etat") in ("en_cours", "validation")
        r["progression"], r["etape"] = job.get("progression"), job.get("etape")
        try:
            lid = procede.livre_id(folder) if folder.exists() else r["id"]
            r["budget"] = budget.depense(lid)
        except Exception:
            r["budget"] = None
        r["refusees"] = folder.exists() and any(json.loads(f.read_text(encoding="utf-8")).get("bloquants")
                                                for f in list(folder.glob("spread-*.json")) + list(folder.glob("cal-*.json")) + list(folder.glob("colo-*.json")) + list(folder.glob("obj-*.json")))
        try:
            import suivi
            r["pub"] = suivi.origine_commande(r["id"]) if (r["origine"] or r["id"]) == r["id"] else None
        except Exception:
            r["pub"] = None
        r["calendrier"] = r["formule"] == "calendrier"
        r["coloriage"] = r["formule"] == "coloriage"
        r["extra"] = r["formule"] in NON_LIVRES
        r["objet"] = r["formule"] if r["formule"] in OBJETS else None
        fa = factures.de_commande(r["id"]) if (r["origine"] or r["id"]) == r["id"] and r["montant"] else None
        r["facture"] = fa["numero"] if fa else None
        r["plafond"] = NON_LIVRES[r["formule"]].PLAFOND if r["formule"] in NON_LIVRES else budget.PLAFOND
        try:
            r["prenom"] = form_du_livre(r).get("prenom")
            if r["id"] in REECRITURES:
                r["reecriture"] = {k: v for k, v in REECRITURES[r["id"]].items() if k != "plan"}
            if r["statut"] == "erreur" and "non renseigné" in (r.get("erreur") or ""):
                r["noms_manquants"] = noms_manquants(r)
        except Exception:
            r["prenom"] = None
    packs = {}
    for r in rows:
        if not (r["formule"] or "").startswith("essai"):
            packs.setdefault(r["origine"] or r["id"], []).append(r)
    for r in rows:
        g = packs.get(r["origine"] or r["id"]) or [r]
        tete = next((x for x in g if x["id"] == (r["origine"] or r["id"])), r)
        r["pack_total"] = (paiement.FORMULES.get(tete["formule"]) or {"livres": len(g)})["livres"]
        r["pack_prets"] = sum(1 for x in g if x.get("finalise") and x["formule"] not in NON_LIVRES)
        r["pack_cal"] = sum(1 for x in g if x["formule"] in NON_LIVRES)
        r["pack_cal_prets"] = sum(1 for x in g if x["formule"] in NON_LIVRES and x.get("finalise"))
        r["pack_extras"] = [x["formule"] for x in g if x["formule"] in NON_LIVRES]
        r["pack_mail"] = tete.get("mail_pret")
    for r in rows:
        r["paiement_test"] = bool(r.get("montant")) and not factures.paiement_reel(r)
    a_facturer = sum(1 for r in rows if r.get("montant") and (r["origine"] or r["id"]) == r["id"] and not r.get("facture") and not r["paiement_test"]
                     and r["statut"] != "attente_paiement" and not (r["formule"] or "").startswith("essai"))
    return jsonify(plafond=budget.PLAFOND, commandes=rows, abonnements=db.subs(),
                   vendeur_manquants=legal.manquants(), a_facturer=a_facturer,
                   config={"stripe": "live" if paiement.live() else "test" if paiement.configured() else "simulé",
                           "lulu": lulu.env() if lulu.configured() else "non configuré", "pod": lulu.POD_PACKAGE,
                           "pod_calendrier": calendrier.POD, "calendrier_valide": calendrier.fichiers_valides(),
                           "pod_coloriage": coloriage.POD, "coloriage_valide": coloriage.fichiers_valides(),
                           "printful": printful.configured(), "printful_confirmer": printful_confirme_auto(),
                           "public_url": os.getenv("PUBLIC_URL", ""), "auto_impression": auto_print(),
                           "depense_jour": A.generator.spent_today(), "budget_jour": A.generator.BUDGET_JOUR})


def _couverture(folder):
    a = folder / "apercus" / "couverture.png"
    if a.exists():
        return a
    c = sorted(folder.glob("couverture-*.png"))
    if not c and (folder / "apercu_objet.jpg").exists():
        return folder / "apercu_objet.jpg"
    return c[0] if c else None


@bp.get("/admin/vignette/<oid>")
def admin_vignette(oid):
    """Petite image de la couverture pour l'admin (faite une fois, à partir du fichier du livre ; aucun appel IA)."""
    if not admin_ok():
        abort(403)
    o = db.get(oid) or abort(404)
    folder = A.OUT / (o["job_id"] or "_")
    src = _couverture(folder) if folder.exists() else None
    if not src:
        abort(404)
    v = folder / f"_vignette_admin_{src.stem}.jpg"
    if not v.exists():
        from PIL import Image
        im = Image.open(src).convert("RGB"); im.thumbnail((360, 360)); im.save(v, quality=86)
    return send_file(v, max_age=300)


@bp.get("/admin/fichier/<oid>/<name>")
def admin_file(oid, name):
    if not admin_ok():
        abort(403)
    o = db.get(oid) or abort(404)
    if not re.match(r"^[\w\-. ]+\.(pdf|json|png|jpg)$", name) or "/" in name:
        abort(404)
    p = A.OUT / (o["job_id"] or "_") / name
    return send_file(p) if p.exists() else abort(404)


@bp.get("/admin/archive/<oid>")
def admin_archive(oid):
    """Tout le dossier d'un livre (configuration, histoire, storyboard, portraits, images, contrôle) en un zip, pour la relecture."""
    if not admin_ok():
        abort(403)
    import zipfile, io
    o = db.get(oid) or abort(404)
    folder = A.OUT / (o["job_id"] or "_")
    if not folder.exists():
        abort(404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for p in sorted(folder.rglob("*")):                 # dont prompts/ et rendu/ (pages rendues, planches contact)
            if p.is_file() and not p.name.startswith("impression_"):
                z.write(p, f"livre_{oid}/{p.relative_to(folder)}")
        for p in (STORE / o["origine"]).glob("*"):
            z.write(p, f"livre_{oid}/commande/{p.name}")
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name=f"livre_{oid}.zip")


@bp.post("/admin/api/vignettes")
def admin_vignettes():
    """Génère en arrière-plan les vignettes illustrées manquantes des univers et des fêtes (OpenAI)."""
    if not admin_ok():
        abort(403)
    import vignettes
    todo = [u["cle"] for u in vignettes.manquantes()]
    if todo:
        threading.Thread(target=lambda: (lambda r: log(f"vignettes générées : {r}"))(vignettes.generer(log)), daemon=True).start()
    return jsonify(lancees=todo)


@bp.get("/admin/api/tarifs")
def admin_tarifs():
    if not admin_ok():
        abort(403)
    return jsonify(etat=budget.etat_tarifs(), tarifs=budget.tarifs())


@bp.post("/admin/api/lulu/comparer")
def admin_lulu_comparer():
    """Devis Lulu pour plusieurs fabrications (aucune commande, aucun paiement), avec l'adresse de la dernière commande."""
    if not admin_ok():
        abort(403)
    if not lulu.configured():
        return jsonify(erreur="Clés Lulu absentes"), 400
    o = next((x for x in db.lister(200) if x.get("adresse") and (x["adresse"] or {}).get("pays")), None)
    addr = (o or {}).get("adresse") or {"nom": "Test", "adresse1": "1 rue de la Mairie", "code_postal": "77000", "ville": "Melun",
                                         "pays": "FR", "telephone": "0600000000"}
    try:
        return jsonify(ok=True, ville=addr.get("ville"), options=lulu.comparer(24, addr, (o or {}).get("email") or CONTACT))
    except Exception as e:
        return jsonify(erreur=str(e)), 400


@bp.post("/admin/api/lulu/destination")
def admin_lulu_destination():
    """Devis Lulu pour livrer ailleurs (La Réunion, Antilles…) : rien n'est commandé ni payé, rien ne change sur le site."""
    if not admin_ok():
        abort(403)
    if not lulu.configured():
        return jsonify(erreur="Clés Lulu absentes"), 400
    d = request.get_json(force=True, silent=True) or {}
    pays = re.sub(r"[^A-Z]", "", str(d.get("pays") or "RE").upper())[:2] or "RE"
    cp = re.sub(r"[^0-9A-Za-z -]", "", str(d.get("code_postal") or "97400"))[:10]
    ville = str(d.get("ville") or "Saint-Denis")[:60]
    try:
        res = lulu.devis_destination(pays, cp, ville, CONTACT)
    except Exception as e:
        return jsonify(erreur=str(e)), 400
    res["objets"] = []                       # objets Printful : livraison possible vers ce pays ? (devis de port, aucune commande)
    if printful.configured():
        for k, o in objets.KINDS.items():
            try:
                v = printful.specs_ou_defaut(o["id"]).get("variante")
                r = printful.port(v, pays, cp) if v else []
                r = r.get("result", r) if isinstance(r, dict) else r
                res["objets"].append({"objet": o["titre"], "options": [{"nom": x.get("name"), "prix": x.get("rate"), "devise": x.get("currency"),
                                       "min": x.get("minDeliveryDays"), "max": x.get("maxDeliveryDays")} for x in (r or [])]})
            except Exception as e:
                res["objets"].append({"objet": o["titre"], "erreur": str(e)[:200]})
    try:
        return jsonify(ok=True, pays=pays, ville=ville, code_postal=cp, **res)
    except Exception as e:
        return jsonify(erreur=str(e)), 400


@bp.post("/admin/api/lulu/calendrier")
def admin_lulu_calendrier():
    """Test en bac à sable : quels codes de calendrier l'API Lulu accepte, et à quel prix (devis seulement)."""
    if not admin_ok():
        abort(403)
    if not lulu.configured():
        return jsonify(erreur="Clés Lulu absentes"), 400
    o = next((x for x in db.lister(200) if x.get("adresse") and (x["adresse"] or {}).get("pays")), None)
    addr = (o or {}).get("adresse") or {"nom": "Test", "adresse1": "1 rue de la Mairie", "code_postal": "77000", "ville": "Melun",
                                         "pays": "FR", "telephone": "0600000000"}
    res = lulu.tester_calendriers(addr, (o or {}).get("email") or CONTACT)
    log("test calendriers Lulu : " + json.dumps(res, ensure_ascii=False)[:2000])
    return jsonify(ok=True, resultats=res)


@bp.post("/admin/api/lulu/coloriage")
def admin_lulu_coloriage():
    """Test en bac à sable : quels codes de cahier de coloriage (Lettre US, spirale, N&B) l'API Lulu accepte, et à quel prix."""
    if not admin_ok():
        abort(403)
    if not lulu.configured():
        return jsonify(erreur="Clés Lulu absentes"), 400
    o = next((x for x in db.lister(200) if x.get("adresse") and (x["adresse"] or {}).get("pays")), None)
    addr = (o or {}).get("adresse") or {"nom": "Test", "adresse1": "1 rue de la Mairie", "code_postal": "77000", "ville": "Melun",
                                         "pays": "FR", "telephone": "0600000000"}
    res = lulu.tester_calendriers(addr, (o or {}).get("email") or CONTACT, codes=lulu.COLORIAGES, pages_list=(coloriage.pages_impression("_"),))
    log("test coloriage Lulu : " + json.dumps(res, ensure_ascii=False)[:2000])
    return jsonify(ok=True, resultats=res)


@bp.get("/admin/api/printful")
def admin_printful():
    """Connexion Printful + recherche dans le catalogue (lecture seule, aucune commande)."""
    if not admin_ok():
        abort(403)
    try:
        if request.args.get("produit"):
            info = printful.produit(request.args["produit"])
            if info["variantes"]:
                try:
                    info["port"] = printful.port(info["variantes"][0]["id"])
                except printful.PrintfulError as e:
                    info["port_erreur"] = str(e)
            return jsonify(ok=True, produit=info)
        mots = [m for m in (request.args.get("q") or "").split(",") if m.strip()] or None
        return jsonify(ok=True, etat=printful.etat(), produits=printful.chercher(mots))
    except printful.PrintfulError as e:
        return jsonify(erreur=str(e)), 400


@bp.get("/admin/api/disque")
def admin_disque():
    if not admin_ok():
        abort(403)
    return jsonify(place_disque())


@bp.post("/admin/api/disque/nettoyer")
def admin_disque_nettoyer():
    if not admin_ok():
        abort(403)
    mo = nettoyer_disque()
    log(f"nettoyage du disque : {mo} Mo libérés")
    return jsonify(ok=True, libere_mo=mo, place=place_disque())


@bp.post("/admin/api/tarifs/confirmer")
def admin_tarifs_confirmer():
    """Tu as vérifié les prix sur platform.openai.com/docs/pricing : tu les confirmes (ou tu les corriges ici)."""
    if not admin_ok():
        abort(403)
    body = request.get_json(force=True, silent=True) or {}
    t = budget.tarifs()
    for m, vals in (body.get("modeles") or {}).items():
        if m in t["modeles"]:
            for k in ("texte_entree", "image_entree", "sortie_image", "sortie"):
                if isinstance(vals.get(k), (int, float)) and vals[k] > 0:
                    t["modeles"][m][k] = float(vals[k])
    t["confirme_le"] = time.strftime("%Y-%m-%d %H:%M"); t["confirme_par"] = "admin"
    budget.enregistrer_tarifs(t)
    return jsonify(ok=True, etat=budget.etat_tarifs())


@bp.post("/admin/api/tarifs/calibrer")
def admin_tarifs_calibrer():
    """UN appel payant (~0,02 $, au plus 0,17 $), lancé seulement par toi : mesure les jetons d'une image de référence."""
    if not admin_ok():
        abort(403)
    if not budget.tarifs().get("confirme_le"):
        return jsonify(erreur="Confirme d'abord les tarifs"), 400
    try:
        return jsonify(ok=True, info=procede.calibrer(A.OUT / "_calibrage"), etat=budget.etat_tarifs())
    except Exception as e:
        return jsonify(erreur=str(e)), 400


@bp.post("/admin/api/appels/<int:aid>/regler")
def admin_regler_appel(aid):
    """Appel au résultat incertain : tu saisis le coût constaté sur le tableau de bord OpenAI (0 si rien n'a été facturé)."""
    if not admin_ok():
        abort(403)
    a = budget.appel_get(aid) or abort(404)
    if a["statut"] != "incertain":
        return jsonify(erreur=f"appel {aid} : statut {a['statut']}"), 400
    reel = float((request.get_json(force=True, silent=True) or {}).get("reel", -1))
    if reel < 0:
        return jsonify(erreur="coût réel manquant"), 400
    budget.regler_incertain(aid, reel)
    return jsonify(ok=True, depense=budget.depense(a["livre"]))


@bp.post("/admin/api/<oid>/<action>")
def admin_action(oid, action):
    if not admin_ok():
        abort(403)
    o = db.get(oid) or abort(404)
    try:
        if action == "couverture":
            return jsonify(ok=True, info=build_cover(oid))
        if action == "cout":
            n, ex = len(livres_du_pack(o["origine"] or oid)), extras_du_pack(o["origine"] or oid)
            lignes = [(24, lulu.POD_PACKAGE, n)] + [(pages_extra(b["formule"], A.OUT / (b["job_id"] or "_")), EXTRAS[b["formule"]].POD, 1) for b in ex]
            return jsonify(ok=True, info=dict(lulu.cost_lignes(lignes, o["adresse"], o["email"]), livres=n, calendriers=len(ex),
                                              extras=[NOMS_EXTRAS[b["formule"]] for b in ex]))
        if action == "verifier-lulu":
            return jsonify(ok=True, info=verifier_fichiers_lulu(oid))
        if action == "grand-livre":               # grand livre A4 : composé à partir des histoires validées (aucun appel IA)
            ori = o["origine"] or oid
            info = composer_grand(ori)
            return jsonify(ok=True, info=dict(info, lien=f"/admin/grand/{ori}/{info['pdf']}", interieur=f"/admin/grand/{ori}/impression_interieur.pdf",
                                              couv=f"/admin/grand/{ori}/impression_couverture.pdf", image=f"/admin/grand/{ori}/apercu_couverture.png"))
        if action == "grand-cout":
            ori = o["origine"] or oid
            n = paiement.FORMULES[db.get(ori)["formule"]]["livres"]
            ex = extras_du_pack(ori)
            lignes = [(recueil.nb_pages(n), recueil.POD, 1)] + [(pages_extra(b["formule"], A.OUT / (b["job_id"] or "_")), EXTRAS[b["formule"]].POD, 1) for b in ex]
            return jsonify(ok=True, info=dict(lulu.cost_lignes(lignes, o["adresse"], o["email"]), livres=1, calendriers=len(ex),
                                              extras=[f"grand livre A4 ({recueil.nb_pages(n)} pages)"] + [NOMS_EXTRAS[b["formule"]] for b in ex]))
        if action == "recomposer":                # calendrier : pages recomposées à partir des 13 images enregistrées (aucun appel IA)
            folder = A.OUT / (o["job_id"] or "_")
            mod = produit_de(folder)
            if not mod:
                raise RuntimeError("seulement pour un calendrier, un cahier de coloriage ou un objet")
            form, _ = load_book(o["origine"])
            fab = mod.recomposer(folder, form)
            return jsonify(ok=True, info={"pdf": fab["pdf"]})
        if action == "imprimer":
            job = send_to_print(oid)
            return jsonify(ok=True, info={"lulu": None if job.get("printful") else job.get("id"), "env": lulu.env(),
                                          "printful": job.get("printful_id"), "printful_statut": job.get("printful_statut")})
        if action == "facture":                    # facture de la commande (une seule, numérotée à la suite)
            ori = o["origine"] or oid
            f = factures.emettre(ori, _livre_json(ori))
            return jsonify(ok=True, info={"numero": f["numero"], "total": f["total"]})
        if action == "maquette-printful":          # photos du produit fini par l'outil de maquette Printful (aucune commande)
            folder = A.OUT / (o["job_id"] or "_")
            if o["formule"] not in OBJETS or not (folder / "objet.json").exists():
                raise RuntimeError("seulement pour un objet fabriqué")
            pub = os.getenv("PUBLIC_URL", "").rstrip("/")
            if not pub.startswith("https://"):
                raise RuntimeError("Printful télécharge le fichier : renseigne PUBLIC_URL (adresse https publique du site).")
            jeton = o["jeton"] or secrets.token_urlsafe(24)
            db.update(oid, jeton=jeton)
            pf, files = objets.fichiers_maquette(folder, lambda n: f"{pub}/objet/{oid}/{jeton}/{n}")
            imgs = printful.maquettes(pf["produit"], pf["variante"], files)
            (folder / "maquettes_printful.json").write_text(json.dumps({"le": time.strftime("%Y-%m-%d %H:%M"), "images": imgs}, ensure_ascii=False), encoding="utf-8")
            return jsonify(ok=True, info={"images": imgs})
        if action == "printful-confirmer":         # brouillon Printful -> vraie commande (fabriquée et facturée par Printful)
            if not o.get("printful_id"):
                raise RuntimeError("pas de commande Printful pour cet objet")
            r = printful.confirmer_commande(o["printful_id"])
            for b in [x for x in objets_du_pack(o["origine"] or oid) if x.get("printful_id") == o["printful_id"]]:
                db.update(b["id"], printful_statut=(r or {}).get("status") or "pending")
            log(f"commande Printful {o['printful_id']} confirmée")
            return jsonify(ok=True, info={"printful_statut": (r or {}).get("status")})
        if action == "suivi":
            return jsonify(ok=True, info=refresh_print(oid))
        if action in ("livre", "pas-livre"):     # colis reçu par le client (Lulu ne le signale pas : noté à la main)
            ori = o["origine"] or oid
            colis_ = [x for x in db.lister(100000) if x["origine"] == ori and x["statut"] in ("envoyee_impression", "expediee")
                      and (not o.get("lulu_id") or x.get("lulu_id") == o.get("lulu_id")) and (not o.get("printful_id") or x.get("printful_id") == o.get("printful_id"))]
            for x in colis_:
                db.update(x["id"], statut="expediee", livree_le=time.time() if action == "livre" else None)
            log(f"commande {ori} : colis " + ("livré" if action == "livre" else "remis « expédié »") + f" ({len(colis_)} produit(s))")
            return jsonify(ok=True, info={"n": len(colis_)})
        if action in ("textes", "textes-lire"):    # livre « à relire » : textes corrigés à la main, illustrations inchangées, aucun appel IA
            folder = A.OUT / (o["job_id"] or "_")
            if not (folder / "livre.json").exists():
                raise RuntimeError("livre introuvable")
            book = json.loads((folder / "livre.json").read_text(encoding="utf-8"))
            if action == "textes-lire":
                return jsonify(ok=True, titre=book.get("title"), pages=[x["text"] if x else "" for x in book["pages"]])
            if fabrication.est_finalise(folder):
                raise RuntimeError("livre déjà validé (figé) : les textes ne se modifient plus")
            pages = (request.get_json(force=True, silent=True) or {}).get("pages")
            rep = appliquer_textes(o, folder, book, pages)
            log(f"commande {oid} : textes modifiés à la main ({len(pages)} pages), PDF et fichiers d'impression refaits")
            return jsonify(ok=True, info={"pages": rep.get("pages"), "problemes": rep.get("problemes_rendu")})
        if action == "fonds":                     # fond du texte harmonisé avec chaque illustration (textes inchangés, aucun appel IA)
            folder = A.OUT / (o["job_id"] or "_")
            if fabrication.est_finalise(folder):
                raise RuntimeError("livre déjà validé (figé) : il ne se modifie plus")
            book = json.loads((folder / "livre.json").read_text(encoding="utf-8"))
            appliquer_textes(o, folder, book, [x["text"] for x in book["pages"]])
            return jsonify(ok=True)
        if action == "reecrire":                  # le texte est réécrit par l'IA (mêmes illustrations), puis le PDF refait
            folder = A.OUT / (o["job_id"] or "_")
            if fabrication.est_finalise(folder):
                raise RuntimeError("livre déjà validé (figé) : les textes ne se modifient plus")
            if not (folder / "instantane.json").exists() or not (folder / "livre.json").exists():
                raise RuntimeError("ce livre n'a pas ses fichiers de fabrication : réécriture impossible")
            if REECRITURES.get(oid, {}).get("etat") == "en_cours":
                raise RuntimeError("réécriture déjà en cours")
            d = request.get_json(force=True, silent=True) or {}
            consigne = re.sub(r"\s+", " ", str(d.get("consigne") or "")).strip()[:500]
            age = str(d.get("age") or "").strip()
            REECRITURES[oid] = {"etat": "en_cours", "debut": time.time()}
            threading.Thread(target=_reecrire, args=(oid, consigne, age if age.isdigit() and int(age) <= 12 else None), daemon=True).start()
            return jsonify(ok=True)
        if action == "renommer":                  # nom d'un compagnon corrigé : données du livre + textes déjà écrits (aucun appel IA)
            d = request.get_json(force=True, silent=True) or {}
            import generator as G
            ancien, nouveau = G._name(str(d.get("ancien") or "")), G._name(str(d.get("nouveau") or ""))
            if not ancien or not nouveau:
                raise RuntimeError("ancien et nouveau nom obligatoires")
            if A.JOBS.get(o["job_id"] or "", {}).get("etat") in ("en_cours", "validation"):
                raise RuntimeError("fabrication en cours : attends qu'elle soit finie, puis corrige le nom")
            folder = A.OUT / (o["job_id"] or "_")
            if o["job_id"] and fabrication.est_finalise(folder):
                raise RuntimeError("livre déjà validé (figé) : le nom ne se modifie plus")
            n = renommer_compagnon(o, ancien, nouveau)
            if not n["donnees"] and not n["pages"]:
                raise RuntimeError(f"« {ancien} » introuvable dans ce livre")
            log(f"commande {oid} : « {ancien} » renommé « {nouveau} » ({n})")
            return jsonify(ok=True, info=n)
        if action == "age":                       # âge / anniversaire réels de l'enfant (donnés par le client après la commande)
            d = request.get_json(force=True, silent=True) or {}
            path = STORE / (o["origine"] or o["id"]) / "livre.json"
            dd = json.loads(path.read_text(encoding="utf-8"))
            e = (dd.get("enfants") or {}).get(str(o.get("numero") or 1)) if enfant_du_livre(o) else None
            form = e["form"] if e else dd["form"]
            if str(d.get("age") or "").isdigit():
                form["age_reel"] = str(int(d["age"]))
            if re.fullmatch(r"(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", str(d.get("anniversaire") or "")):
                form["anniversaire"] = d["anniversaire"]
            if d.get("note"):
                form["note_age"] = re.sub(r"\s+", " ", str(d["note"])).strip()[:120]
            tmp = path.with_suffix(".tmp"); tmp.write_text(json.dumps(dd, ensure_ascii=False), encoding="utf-8"); os.replace(tmp, path)
            return jsonify(ok=True)
        if action == "noms":                      # compagnons sans nom : Alex donne le nom (demandé au client), puis relance
            manque = completer_noms(o, (request.get_json(force=True, silent=True) or {}).get("noms") or {})
            if not manque and o["statut"] == "erreur":
                db.update(oid, erreur=None)
            return jsonify(ok=True, manquants=manque)
        if action == "relancer":
            if o["statut"] not in ("erreur", "generation", "payee", "a_verifier"):
                raise RuntimeError("seulement avant l'envoi à l'impression")
            if A.JOBS.get(o["job_id"] or "", {}).get("etat") in ("en_cours", "validation"):
                raise RuntimeError("fabrication en cours : attends la fin avant de relancer")
            if o["job_id"] and fabrication.est_finalise(A.OUT / o["job_id"]):
                raise RuntimeError("livre finalisé : il n'est jamais refabriqué")
            # en erreur ou bloquée : on reprend là où elle s'est arrêtée ; « Refaire le livre » (à relire) repart de zéro
            start_book(oid, auto=True, reprise=o["statut"] != "a_verifier")
            return jsonify(ok=True)
        if action == "finaliser":                 # après relecture humaine d'un livre « à relire » : fige les fichiers, aucun appel IA
            folder = A.OUT / (o["job_id"] or "_")
            mod = produit_de(folder)
            man = (mod.finaliser_apres_relecture(folder) if mod else procede.finaliser_apres_relecture(folder))
            tete = db.get(o["origine"] or oid) or o
            if paiement.numerique(tete["formule"]) and o["formule"] not in NON_LIVRES:
                db.update(oid, statut="expediee")         # e-book : livré par lien dès la validation (mail + Mon compte)
            _mail_pret_async(oid)
            return jsonify(ok=True, info={"finalise_le": man["finalise_le"], "fichiers": len(man["fichiers"])})
        if action == "refaire-refusees":         # décision humaine : refaire les illustrations refusées, dans les 3 $ du livre
            folder = A.OUT / (o["job_id"] or "_")
            if o["statut"] not in ("erreur", "a_verifier") or not folder.exists():
                raise RuntimeError("seulement pour un livre en erreur ou à relire")
            if fabrication.est_finalise(folder):
                raise RuntimeError("livre finalisé : il n'est jamais refabriqué")
            if A.JOBS.get(o["job_id"] or "", {}).get("etat") in ("en_cours", "validation"):
                raise RuntimeError("fabrication en cours")
            arch = folder / "refusees" / time.strftime("%Y%m%d-%H%M%S"); n = 0
            for rp in list(folder.glob("spread-*.json")) + list(folder.glob("cal-*.json")) + list(folder.glob("colo-*.json")) + list(folder.glob("obj-*.json")):
                if json.loads(rp.read_text(encoding="utf-8")).get("bloquants"):
                    arch.mkdir(parents=True, exist_ok=True)
                    for f in (rp, rp.with_suffix(".png")):
                        if f.exists(): f.rename(arch / f.name)
                    n += 1
            if not n:
                raise RuntimeError("aucune illustration refusée à refaire")
            start_book(oid, auto=True, reprise=True)   # tout le reste (histoire, portraits, couverture, pages acceptées) est réutilisé
            return jsonify(ok=True, info={"refaites": n, "anciennes_gardees_dans": str(arch.relative_to(folder))})
        if action == "mail-pret":                 # envoi (ou renvoi) à la main du mail « livre prêt »
            if not mail_configure():
                raise RuntimeError("envoi de mails non configuré (BREVO_API_KEY absent dans Railway)")
            db.annuler_mail_pret(o["origine"] or oid)
            DERNIERE_ERREUR_MAIL.pop(oid, None)
            if not mail_livre_pret(oid):
                fin = fabrication.est_finalise(A.OUT / (o["job_id"] or "_"))
                raise RuntimeError("mail non envoyé : " + (DERNIERE_ERREUR_MAIL.get(oid) or ("livre non finalisé" if not fin else "les autres livres du pack ne sont pas encore validés, ou livre d'essai")))
            return jsonify(ok=True, info={"envoye_a": o["email"]})
        if action == "mail-expedition":           # renvoi à la main du mail « colis parti » avec le(s) lien(s) de suivi
            if not mail_configure():
                raise RuntimeError("envoi de mails non configuré (BREVO_API_KEY absent dans Railway)")
            ori = o["origine"] or oid
            if not any(x["statut"] == "expediee" for x in db.lister(100000) if (x["origine"] or x["id"]) == ori):
                raise RuntimeError("la commande n'est pas encore expédiée")
            if not mail_expedition(ori, force=True):
                raise RuntimeError("mail non envoyé (voir le journal)")
            return jsonify(ok=True, info={"envoye_a": db.get(ori)["email"]})
        if action in ("email", "mail-confirmation", "mail-connexion"):       # e-mail mal saisi : correction, puis renvois un par un
            ori = o["origine"] or oid
            if action == "email":
                nouveau = str((request.get_json(force=True, silent=True) or {}).get("email") or "").strip().lower()[:190]
                if not EMAIL.match(nouveau):
                    raise RuntimeError("adresse e-mail invalide")
                ancien = comptes.changer_email(ori, nouveau)
                log(f"commande {ori} : e-mail corrigé ({ancien} → {nouveau})")
                return jsonify(ok=True, info={"email": nouveau, "ancien": ancien})
            if not mail_configure():
                raise RuntimeError("envoi de mails non configuré (BREVO_API_KEY absent dans Railway)")
            tete = db.get(ori)
            if action == "mail-confirmation":
                if tete["statut"] == "attente_paiement":
                    raise RuntimeError("commande non payée : pas de confirmation à envoyer")
                if not mail_confirmation(ori):
                    raise RuntimeError("mail non envoyé (voir le journal)")
            else:
                if not comptes.mail_connexion(tete["email"], minutes=24 * 60):
                    raise RuntimeError("mail non envoyé (voir le journal)")
            return jsonify(ok=True, info={"envoye_a": tete["email"]})
        if action == "budget":
            folder = A.OUT / (o["job_id"] or "_")
            lid = procede.livre_id(folder) if folder.exists() else oid
            bj = folder / "budget.json"
            pl = NON_LIVRES[o["formule"]].PLAFOND if o["formule"] in NON_LIVRES else budget.PLAFOND
            return jsonify(ok=True, info={"livre": lid, "plafond": pl, "depense": budget.depense(lid), "appels": budget.appels(lid),
                                          "borne": json.loads(bj.read_text(encoding="utf-8")) if bj.exists() else None,
                                          "tarifs": budget.etat_tarifs()})
        if action == "valider-paiement-test" and not paiement.configured():
            confirm_paid(oid)
            return jsonify(ok=True)
        if action in ("test-calendrier", "test-coloriage", "test-gourde", "test-tasse", "test-sac"):
            # calendrier / cahier de TEST à partir des avatars de cette commande : vraie fabrication (coût IA réel), aucun paiement,
            # une commande à part (elle ne rejoint pas le colis du client) ; imprimable comme une vraie commande pour un exemplaire test
            import datetime
            k = action.split("-")[1]
            form, _ = load_book(o["origine"] or oid)
            tid = uuid.uuid4().hex[:12]
            shutil.copytree(STORE / (o["origine"] or oid), STORE / tid)
            d = json.loads((STORE / tid / "livre.json").read_text(encoding="utf-8"))
            for x in list(EXTRAS) + ["objets"]:
                d["form"].pop(x, None)
            d["form"].pop("cadeau_de", None); d["form"].pop("cadeau_message", None)
            if k == "calendrier":
                d["form"]["calendrier"] = {"debut": calendrier.debut_par_defaut(), "dates": [], "pays": (o["adresse"] or {}).get("pays", "FR"),
                                           "commande_le": datetime.date.today().isoformat()}
            elif k == "coloriage":
                d["form"]["coloriage"] = {"pages": coloriage.choisir([])}
            d["form"]["formule"] = k
            (STORE / tid / "livre.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            db.create(id=tid, formule=k, email=o["email"], adresse=o["adresse"], statut="payee", montant=0, origine=tid, numero=0)
            start_book(tid, auto=True)
            return jsonify(ok=True, info={"test": tid, "produit": k})
        if action in ("essai-brouillon", "essai-apercu") and o["formule"] in NON_LIVRES:
            raise RuntimeError("pas d'essai pour un calendrier, un cahier de coloriage ou un objet")
        if action in ("essai-brouillon", "essai-apercu"):
            # livre d'essai à partir de la même configuration, sans paiement ni impression
            tid = uuid.uuid4().hex[:12]
            db.create(id=tid, formule="essai_" + action.split("-")[1], email=o["email"], adresse=o["adresse"], statut="payee",
                      montant=0, origine=o["origine"], numero=o["numero"])
            start_book(tid, auto=True)
            return jsonify(ok=True, info={"essai": tid})
        if action == "mois-suivant":
            s = db.sub_get(o["abonnement_id"] or "") or abort(404)
            return jsonify(ok=True, info=next_book(s))
        if action == "arreter-abonnement":
            s = db.sub_get(o["abonnement_id"] or "") or abort(404)
            if s["stripe_sub"] and paiement.configured():
                paiement.cancel_subscription(s["stripe_sub"])
            db.sub_update(s["id"], statut="arrete", prochain=None)
            return jsonify(ok=True)
        if action == "effacer":                   # données de l'enfant (RGPD), après livraison
            if o["statut"] not in ("expediee", "annulee", "erreur"):
                raise RuntimeError("effacement possible une fois le livre expédié")
            shutil.rmtree(A.OUT / (o["job_id"] or "_"), ignore_errors=True)
            if not any(x["origine"] == o["origine"] and x["statut"] not in ("expediee", "annulee") and x["id"] != oid for x in db.lister(1000)):
                s = db.sub_get(o["abonnement_id"] or "")
                if not s or s["statut"] != "actif":
                    shutil.rmtree(STORE / o["origine"], ignore_errors=True)
            db.update(oid, statut="annulee" if o["statut"] != "expediee" else "expediee", pdf=None, erreur="données effacées")
            return jsonify(ok=True)
        if action == "supprimer":                 # suppression définitive (commande de test, doublon…) : ligne + fichiers
            if A.JOBS.get(o["job_id"] or "", {}).get("etat") in ("en_cours", "validation"):
                raise RuntimeError("fabrication en cours : attends la fin avant de supprimer")
            if o["job_id"]:
                shutil.rmtree(A.OUT / o["job_id"], ignore_errors=True)
                A.JOBS.pop(o["job_id"], None)
            db.supprimer(oid)
            ori = o["origine"]
            if ori and not any(x["origine"] == ori for x in db.lister(100000)):
                s = db.sub_get(o["abonnement_id"] or "")
                if not s or s["statut"] != "actif":
                    shutil.rmtree(STORE / ori, ignore_errors=True)
            return jsonify(ok=True)
        abort(404)
    except (RuntimeError, lulu.LuluError, paiement.StripeError, budget.BudgetLivreError, printful.PrintfulError, procede.ProcedeError, factures.FactureError) as e:
        return jsonify(erreur=str(e)), 400


# ------------------------------------------------------------------ pages légales, référencement
CHEMINS_LEGAUX = {"cgv": "/cgv", "mentions": "/mentions-legales", "confidentialite": "/confidentialite"}


DESCRIPTIONS_LEGALES = {
    "cgv": "Conditions de vente de Mon Héros du Mois : produits, prix, commande et paiement sécurisé, fabrication, livraison "
           "et réimpression en cas de défaut.",
    "mentions": "Mentions légales du site Mon Héros du Mois : éditeur, hébergeur, activité, usage de l'intelligence artificielle, "
                "propriété intellectuelle et contact.",
    "confidentialite": "Confidentialité : les données utilisées pour créer le livre de votre enfant, nos prestataires, leur durée "
                       "de conservation et vos droits. Aucune photo demandée."}


def _page_legale(nom):
    """Page légale, avec son adresse officielle (canonical absolue vers elle-même) et son résumé pour Google."""
    url = escape(base_url() + CHEMINS_LEGAUX[nom], {'"': "&quot;"})
    desc = escape(DESCRIPTIONS_LEGALES[nom], {'"': "&quot;"})
    html = legal.page(nom).replace("</head>", f'<meta name="description" content="{desc}">\n<link rel="canonical" href="{url}">\n</head>', 1)
    return Response(html, mimetype="text/html")


@bp.get("/cgv")
def cgv():
    return _page_legale("cgv")


@bp.get("/mentions-legales")
def mentions_legales():
    return _page_legale("mentions")


@bp.get("/confidentialite")
def confidentialite():
    return _page_legale("confidentialite")


@bp.get("/api/mesure")
def api_mesure():
    """Outils de mesure activés (identifiants publics réglés dans Railway). Vide = aucun outil, aucun bandeau."""
    return jsonify({k: os.getenv(v, "").strip() for k, v in (("ga4", "GA4_ID"), ("meta", "META_PIXEL_ID"), ("gads", "GOOGLE_ADS_ID"),
                                                            ("gads_achat", "GOOGLE_ADS_ACHAT"))})


@bp.get("/robots.txt")
def robots():
    return Response(f"User-agent: *\nDisallow: /admin\nDisallow: /api/\nDisallow: /impression/\nDisallow: /impression-grand/\nDisallow: /objet/\nDisallow: /telecharger/\nDisallow: /reprendre/\nDisallow: /rl\nDisallow: /stop-rappels\nDisallow: /p/\n"
                    f"Sitemap: {base_url()}/sitemap.xml\n", mimetype="text/plain")


# ------------------------------------------------------------------ IndexNow (Bing, Yandex…) : signaler les pages nouvelles ou modifiées
def cle_indexnow():
    import hashlib, suivi
    return os.getenv("INDEXNOW_KEY", "").strip() or hashlib.sha256(b"indexnow:" + suivi._secret()).hexdigest()[:32]


@bp.get("/<cle>.txt")
def fichier_indexnow(cle):
    if not re.fullmatch(r"[a-zA-Z0-9\-]{8,128}", cle) or cle != cle_indexnow():
        abort(404)
    return Response(cle, mimetype="text/plain")


def urls_du_site():
    import seo
    b = base_url()
    import housses
    hs = ["/housses-de-porte"] + [f"/housses-de-porte/{d['slug']}" for d in housses.catalogue()["decors"]] if housses.actif() else []
    return [b + u for u in ["/", "/creer"] + [f"/{k}" for k in seo.PAGES] + hs + ["/cgv", "/mentions-legales", "/confidentialite"]]


@bp.post("/admin/api/indexnow")
def admin_indexnow():
    """Envoie toutes les adresses du site à IndexNow (Bing et les moteurs partenaires) : elles sont explorées plus vite."""
    if not admin_ok():
        abort(403)
    from urllib.parse import urlparse
    import urllib.request
    b = base_url(); host = urlparse(b).hostname or ""
    if not host or host in ("localhost", "127.0.0.1") or host.endswith(".up.railway.app"):
        return jsonify(erreur="IndexNow ne sert que pour l'adresse publique du site (PUBLIC_URL)."), 400
    k = cle_indexnow(); urls = urls_du_site()
    corps = json.dumps({"host": host, "key": k, "keyLocation": f"{b}/{k}.txt", "urlList": urls}).encode()
    try:
        req = urllib.request.Request("https://api.indexnow.org/indexnow", data=corps, method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "MonHerosDuMois/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:
        return jsonify(erreur=f"IndexNow injoignable : {e}"), 502
    ok = code in (200, 202)
    log(f"IndexNow : {len(urls)} adresses envoyées, réponse {code}")
    return jsonify(ok=ok, code=code, n=len(urls), cle=f"{b}/{k}.txt"), (200 if ok else 400)


@bp.get("/admin/api/referencement")
def admin_referencement():
    if not admin_ok():
        abort(403)
    b = base_url()
    return jsonify(google=bool(os.getenv("GOOGLE_SITE_VERIFICATION", "").strip()), bing=bool(os.getenv("BING_SITE_VERIFICATION", "").strip()),
                   sitemap=f"{b}/sitemap.xml", site=b, pages=len(urls_du_site()))


@bp.get("/sitemap.xml")
def sitemap():
    b = base_url()
    import seo
    import housses
    hs = ([("/housses-de-porte", "0.8")] + [(f"/housses-de-porte/{d['slug']}", "0.6") for d in housses.catalogue()["decors"]]) if housses.actif() else []
    pages = [("/", "1.0"), ("/creer", "0.8")] + [(f"/{k}", "0.9") for k in seo.PAGES] + hs + [("/cgv", "0.2"), ("/mentions-legales", "0.1"), ("/confidentialite", "0.2")]
    x = "".join(f"<url><loc>{b}{u}</loc>" + (f"<lastmod>{seo.MAJ}</lastmod>" if u.strip("/") in seo.PAGES or u == "/" else "") + f"<priority>{p}</priority></url>" for u, p in pages)
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{x}</urlset>',
                    mimetype="application/xml")


# ------------------------------------------------------------------ mon entreprise, factures, rentabilité (admin)
@bp.route("/admin/api/vendeur", methods=["GET", "POST"])
def admin_vendeur():
    if not admin_ok():
        abort(403)
    if request.method == "POST":
        legal.enregistrer(request.get_json(force=True, silent=True) or {})
    d = legal.lire()
    return jsonify(vendeur=d, champs={k: {"libelle": v[0], "obligatoire": v[1]} for k, v in legal.CHAMPS.items()}, manquants=legal.manquants(d))


def _livre_json(oid):
    try:
        return json.loads((STORE / oid / "livre.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def facturables():
    """Commandes d'origine payées (pas d'essai, pas de test à 0 €), de la plus ancienne à la plus récente."""
    return sorted([o for o in db.lister(100000) if (o["origine"] or o["id"]) == o["id"] and o["montant"]
                   and o["statut"] not in ("attente_paiement",) and not (o["formule"] or "").startswith("essai")
                   and factures.paiement_reel(o)], key=lambda o: o["cree"])


@bp.get("/admin/api/factures")
def admin_factures():
    if not admin_ok():
        abort(403)
    fs = factures.lister()
    faites = {f["commande"] for f in fs}
    return jsonify(factures=[{k: f[k] for k in ("numero", "commande", "cree", "date_vente", "total", "regime", "client")} for f in fs][::-1],
                   a_faire=[{"id": o["id"], "cree": o["cree"], "montant": o["montant"], "email": o["email"], "nom": (o["adresse"] or {}).get("nom")}
                            for o in facturables() if o["id"] not in faites],
                   manquants=legal.manquants())


@bp.post("/admin/api/factures/manquantes")
def admin_factures_manquantes():
    if not admin_ok():
        abort(403)
    faites = {f["commande"] for f in factures.lister()}
    nouvelles = []
    try:
        for o in facturables():                     # dans l'ordre des ventes : la numérotation reste chronologique
            if o["id"] not in faites:
                nouvelles.append(factures.emettre(o["id"], _livre_json(o["id"]))["numero"])
    except factures.FactureError as e:
        return jsonify(erreur=str(e), emises=nouvelles), 400
    return jsonify(ok=True, emises=nouvelles)


@bp.get("/admin/facture/<numero>.pdf")
def admin_facture_pdf(numero):
    if not admin_ok():
        abort(403)
    f = factures.par_numero(numero) or abort(404)
    p = factures.chemin(numero)
    if not p.exists():
        factures.pdf(f)
    return send_file(p, mimetype="application/pdf", download_name=f"Facture-{numero}.pdf")


@bp.get("/admin/factures/recettes.csv")
def admin_recettes():
    if not admin_ok():
        abort(403)
    an = request.args.get("annee") or None
    return Response(factures.livre_recettes_csv(an), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=livre-des-recettes{'-' + an if an else ''}.csv"})


def _montant_txt(t):
    """« 61.20 EUR (colis : …) » -> 61.2 ; None si absent."""
    m = re.match(r"\s*([0-9]+(?:[.,][0-9]+)?)", t or "")
    return float(m.group(1).replace(",", ".")) if m else None


@bp.get("/admin/api/rentabilite")
def admin_rentabilite():
    """Rentabilité RÉELLE par commande payée : encaissé, IA réellement dépensée, devis Lulu et Printful enregistrés à l'envoi."""
    if not admin_ok():
        abort(403)
    tous = db.lister(100000)
    par_origine = {}
    for x in tous:
        par_origine.setdefault(x["origine"] or x["id"], []).append(x)
    out = []
    for o in facturables():
        g = par_origine.get(o["id"], [o])
        ia_usd = 0.0
        for x in g:
            try:
                folder = A.OUT / (x["job_id"] or "_")
                ia_usd += budget.depense(procede.livre_id(folder) if folder.exists() else x["id"])["regle"]
            except Exception:
                ia_usd += float(x.get("cout") or 0)
        lulu_c = [_montant_txt(x["lulu_cout"]) for x in g if x.get("lulu_cout") and "Printful" not in (x["lulu_cout"] or "")]
        pf_c = [_montant_txt(x["lulu_cout"]) for x in g if x.get("lulu_cout") and "Printful" in (x["lulu_cout"] or "")]
        out.append({"id": o["id"], "cree": o["cree"], "formule": o["formule"], "montant": o["montant"], "statut": o["statut"],
                    "ia_usd": round(ia_usd, 3), "lulu_eur": round(sum(c for c in lulu_c if c), 2) if lulu_c else None,
                    "printful_eur": round(sum(c for c in pf_c if c), 2) if pf_c else None,
                    "objets": sorted({x["formule"] for x in g if x["formule"] in OBJETS}), "envoye": any(x["statut"] in ("envoyee_impression", "expediee") for x in g)})
    return jsonify(commandes=out[::-1], tarifs=paiement.grille(), regime=legal.lire()["regime_tva"], taux_tva=legal.lire()["taux_tva"])


@bp.post("/admin/api/rgpd/purge")
def admin_rgpd_purge():
    """Efface les données des enfants et les fichiers des commandes expédiées depuis plus de N jours (30 par défaut).
    Les factures (nom, adresse, montants) restent : obligation légale de 10 ans."""
    if not admin_ok():
        abort(403)
    jours = max(7, int((request.get_json(force=True, silent=True) or {}).get("jours", 30)))
    limite = time.time() - jours * 86400
    faites = []
    for o in db.lister(100000):
        if o["statut"] == "expediee" and (o.get("maj") or 0) < limite and o["erreur"] != "données effacées":
            shutil.rmtree(A.OUT / (o["job_id"] or "_"), ignore_errors=True)
            db.update(o["id"], pdf=None, erreur="données effacées")
            faites.append(o["id"])
    for ori in {(db.get(i) or {}).get("origine") for i in faites}:
        if ori and all(x["erreur"] == "données effacées" or x["statut"] in ("expediee", "annulee") for x in db.lister(100000) if x["origine"] == ori):
            s = db.sub_get((db.get(ori) or {}).get("abonnement_id") or "")
            if not s or s["statut"] != "actif":
                shutil.rmtree(STORE / ori, ignore_errors=True)
    log(f"RGPD : données effacées pour {len(faites)} commande(s) expédiée(s) depuis plus de {jours} jours")
    comptes_effaces = comptes.purger_inactifs()                     # comptes sans connexion depuis 3 ans (politique de confidentialité)
    return jsonify(ok=True, effacees=len(faites), jours=jours, comptes=comptes_effaces)


# ---------------------------------------------------------------- formulaire de contact du site
CONTACT = os.getenv("CONTACT_EMAIL", "monherosdumois@gmail.com")
SUJETS = {"question": "Une question", "commande": "Ma commande", "cadeau": "Offrir un livre", "autre": "Autre"}


def mail_configure():
    return bool(os.getenv("BREVO_API_KEY") or os.getenv("SMTP_PASSWORD"))


def send_mail(subject, body, reply_to=None, to=None, html=None, images=None, image_urls=None):
    """Envoi + journal (destinataire, sujet, statut ; jamais le contenu), visible dans l'admin avec le suivi de réception."""
    import courriels
    four = "brevo" if os.getenv("BREVO_API_KEY") else "smtp" if os.getenv("SMTP_PASSWORD") else None
    try:
        r = _send_mail(subject, body, reply_to, to, html, images, image_urls)
    except Exception as e:
        if four:
            courriels.noter(to or CONTACT, subject, four, ok=False, erreur=str(e), contact=CONTACT)
        raise
    if four:
        ok, mid = (r if isinstance(r, tuple) else (bool(r), None))
        courriels.noter(to or CONTACT, subject, four, message_id=mid, ok=ok, contact=CONTACT)
        return ok
    return r if not isinstance(r, tuple) else r[0]


def _send_mail(subject, body, reply_to=None, to=None, html=None, images=None, image_urls=None):
    """Envoi d'un mail. Railway bloque le SMTP (ports 465/587) : on passe par l'API HTTPS de Brevo si BREVO_API_KEY est
    renseigné, sinon par SMTP (Gmail) si SMTP_PASSWORD l'est ; sinon rien. to : destinataire (par défaut toi).
    html + images {cid: chemin} (SMTP, images intégrées) ou image_urls {cid: url} (Brevo, images hébergées par le site)."""
    user = os.getenv("SMTP_USER", CONTACT)
    if os.getenv("BREVO_API_KEY"):
        import urllib.request, urllib.error
        if html:
            for cid, url in (image_urls or {}).items():
                html = html.replace(f"cid:{cid}", url)
        data = {"sender": {"name": "Mon Héros du Mois", "email": os.getenv("MAIL_FROM", user)}, "to": [{"email": to or CONTACT}],
                "subject": subject, "textContent": body}
        if html: data["htmlContent"] = html
        if reply_to: data["replyTo"] = {"email": reply_to}
        req = urllib.request.Request("https://api.brevo.com/v3/smtp/email", data=json.dumps(data).encode(), method="POST",
                                     headers={"api-key": os.getenv("BREVO_API_KEY"), "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                try:
                    mid = json.loads(r.read().decode() or "{}").get("messageId")
                except ValueError:
                    mid = None
                return 200 <= r.status < 300, mid
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Brevo {e.code} : {e.read().decode(errors='replace')[:300]}")
    pw = os.getenv("SMTP_PASSWORD")
    if not pw:
        return False
    import smtplib, mimetypes
    from email.message import EmailMessage
    m = EmailMessage(); m["Subject"] = subject; m["From"] = f"Mon Héros du Mois <{user}>"; m["To"] = to or CONTACT
    if reply_to: m["Reply-To"] = reply_to
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
        part = m.get_payload()[-1]
        for cid, path in (images or {}).items():
            typ = (mimetypes.guess_type(str(path))[0] or "image/jpeg").split("/")
            part.add_related(Path(path).read_bytes(), maintype=typ[0], subtype=typ[1], cid=f"<{cid}>")
    with smtplib.SMTP(os.getenv("SMTP_HOST", "smtp.gmail.com"), int(os.getenv("SMTP_PORT", "587")), timeout=20) as s:
        s.starttls(); s.login(user, pw); s.send_message(m)
    return True


def _jours_ouvres(t, n):
    import datetime
    d = datetime.date.fromtimestamp(t)
    while n > 0:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5: n -= 1
    return d


def _date_fr(d):
    mois = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    jours = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
    return f"{jours[d.weekday()]} {d.day} {mois[d.month - 1]}"


DERNIERE_ERREUR_MAIL = {}


def mail_livre_pret(oid):
    """Mail automatique au client quand TOUS les livres de sa commande sont validés : couvertures, titres, livraison estimée.
    Un seul mail par commande (même pour un pack de 12)."""
    o = db.get(oid)
    if not o:
        return False
    origine = o["origine"] or oid
    tete = db.get(origine) or o
    if (tete["formule"] or "").startswith("essai") or not tete.get("email"):
        return False
    livres, cals = livres_du_pack(origine), extras_du_pack(origine) + objets_du_pack(origine)
    attendus = (paiement.FORMULES.get(tete["formule"]) or {"livres": 1})["livres"]
    if len(livres) < attendus or not all(b["job_id"] and fabrication.est_finalise(A.OUT / b["job_id"]) for b in livres + cals):
        return False                                      # la commande n'est pas encore complète : le mail part avec le dernier
    if not mail_configure():
        log(f"commande {origine} : mail « livre prêt » non envoyé (envoi de mails non configuré)")
        return False
    if not db.marquer_mail_pret(origine):
        return False                                      # déjà envoyé
    try:
        from PIL import Image
        form, _ = load_book(origine)
        prenom = form.get("prenom") or "votre enfant"
        site = (os.getenv("PUBLIC_URL") or "https://heros-du-mois-production.up.railway.app").rstrip("/")
        now = time.time()
        d1 = max(_jours_ouvres(tete["cree"], 7), _jours_ouvres(now, 5)); d2 = max(_jours_ouvres(tete["cree"], 15), _jours_ouvres(now, 10))
        cadeau_de = form.get("cadeau_de")
        fiches, images, urls = [], {}, {}
        for i, b in enumerate(livres + cals):
            folder = A.OUT / b["job_id"]
            man = json.loads((folder / "final.json").read_text(encoding="utf-8"))
            src = folder / "apercus" / "couverture.png"
            if not src.exists() and (folder / "apercu_objet.jpg").exists():
                src = folder / "apercu_objet.jpg"
            img = folder / "_mail_couverture.jpg"
            if src.exists() and not img.exists():
                im = Image.open(src).convert("RGB"); im.thumbnail((640, 640)); im.save(img, quality=88)
            cid = f"couverture{i + 1}"
            if img.exists():
                images[cid] = img; urls[cid] = f"{site}/api/livres/{b['job_id']}/apercu/couverture.png"
            fiches.append({"titre": man.get("titre") or b.get("titre") or "son livre", "n": man.get("volumeNumber") or b.get("volume_number") or i + 1,
                           "cid": cid if img.exists() else None, "cal": b["formule"] in NON_LIVRES, "formule": b["formule"]})
        un = len(fiches) == 1
        deux_colis = any(b["formule"] in OBJETS for b in cals) and len(fiches) > sum(1 for b in cals if b["formule"] in OBJETS)
        colis = "en deux colis (les objets sont fabriqués par un autre atelier)" if deux_colis else "dans un seul colis"
        SOUS = {"calendrier": "Calendrier mural · 12 mois illustrés", "coloriage": "Cahier de coloriage · 30 pages de coloriages et de jeux",
                **{k: v["titre"] + " personnalisée" if k != "sac" else v["titre"] + " personnalisé" for k, v in objets.KINDS.items()}}
        EMO = {"calendrier": "📅", "coloriage": "🖍️", **{k: v["emoji"] for k, v in objets.KINDS.items()}}
        nl = len(livres)
        noms = ([("le livre" if nl == 1 else f"les {nl} livres")] if nl else []) + [NOMS_EXTRAS[b["formule"]] for b in cals]
        quoi = noms[0] if len(noms) == 1 else ", ".join(noms[:-1]) + " et " + noms[-1]
        liens = liens_ebook(origine, site)
        tout_num = paiement.numerique(tete["formule"]) and not cals            # e-book seul : rien à imprimer
        if tout_num:
            quoi = "l'e-book"
        titre_mail = (quoi[0].upper() + quoi[1:] + f" de {prenom} " + ("est prêt" if un else "sont prêts"))
        dl_txt = ("\n\nTéléchargez " + ("l'e-book" if len(liens) == 1 else "les e-books") + " (liens personnels, aussi dans « Mon compte ») :\n"
                  + "\n".join(f"– « {l['titre']} » : {l['url']}" for l in liens)) if liens else ""
        dl_html = ("<div style=\"background:#fff;border-radius:14px;padding:16px 18px;font:15px/1.5 system-ui,sans-serif;margin:0 0 14px;text-align:center\">"
                   "<p style=\"margin:0 0 10px\"><b>📥 " + ("Son e-book" if len(liens) == 1 else "Ses e-books") + " à télécharger</b></p>"
                   + "".join(f'<p style="margin:0 0 8px"><a href="{escape(l["url"])}" style="display:inline-block;background:#FFC23D;color:#24184D;font:800 15px system-ui,sans-serif;text-decoration:none;padding:11px 20px;border-radius:999px">« {escape(l["titre"])} » (PDF)</a></p>' for l in liens)
                   + "<p style=\"margin:6px 0 0;color:#6B6F8E;font-size:13px\">Liens personnels, à garder pour vous. Ils sont aussi dans « Mon compte ».</p>"
                   + (f'<p style="margin:10px 0 0;font-size:14px">Envie de le tenir entre vos mains ? <a href="{escape(liens[0]["imprimer"])}" style="color:#5A33C9;font-weight:700">Commander la version imprimée</a></p>' if liens[0].get("imprimer") else "")
                   + "</div>") if liens else ""
        texte = (f"Bonjour,\n\n{titre_mail} :\n" + "\n".join(f"– « {f['titre']} »" + ("" if f["cal"] else f" (livre n° {f['n']})") for f in fiches) + dl_txt +
                 ("" if tout_num else f"\n\n{'Il a été relu et part' if un else 'Ils ont été relus et partent'} maintenant à l'impression, {colis}. "
                  f"Livraison estimée entre le {_date_fr(d1)} et le {_date_fr(d2)}.") + "\n\nUne question ? Répondez simplement à ce mail.\n\n"
                 f"À très vite,\nL'équipe Mon Héros du Mois\n{site}")
        if un:
            f = fiches[0]
            visuels = (f'<img src="cid:{f["cid"]}" alt="" width="420" style="display:block;margin:0 auto 18px;width:100%;max-width:420px;border-radius:10px;'
                       f'box-shadow:0 8px 24px rgba(31,37,87,.25)">' if f["cid"] else "") + \
                      f'<p style="font-size:19px;text-align:center;margin:0 0 4px"><b>« {escape(f["titre"])} »</b></p>' \
                      f'<p style="font:14px system-ui,sans-serif;text-align:center;color:#6B6F8E;margin:0 0 22px">' \
                      f'{SOUS.get(f["formule"], "") if f["cal"] else "Livre n° " + str(f["n"]) + " de sa collection"}' \
                      f'{(" · offert par " + escape(cadeau_de)) if cadeau_de else ""}</p>'
        else:
            cases = "".join(f'<td style="width:50%;padding:6px;vertical-align:top;text-align:center">'
                            + (f'<img src="cid:{f["cid"]}" alt="" width="250" style="width:100%;max-width:250px;border-radius:8px;box-shadow:0 6px 16px rgba(31,37,87,.2)">' if f["cid"] else "")
                            + f'<div style="font:600 13px system-ui,sans-serif;margin-top:6px">{EMO.get(f["formule"], "") if f["cal"] else "n° " + str(f["n"]) + " ·"} {escape(f["titre"])}</div></td>'
                            + ("</tr><tr>" if i % 2 == 1 else "") for i, f in enumerate(fiches))
            visuels = (f'<table role="presentation" style="width:100%;border-collapse:collapse;margin:0 0 18px"><tr>{cases}</tr></table>'
                       + (f'<p style="font:14px system-ui,sans-serif;text-align:center;color:#6B6F8E;margin:0 0 22px">Offert par {escape(cadeau_de)}</p>' if cadeau_de else ""))
        impr_html = "" if tout_num else (f'<p style="margin:0 0 8px">🖨️ {"Il part" if un else "Ils partent"} maintenant à l\'impression, {colis}.</p>'
                                         f'<p style="margin:0">📦 Livraison estimée <b>entre le {_date_fr(d1)} et le {_date_fr(d2)}</b>.</p>')
        html = f"""<!doctype html><html><body style="margin:0;background:#FBF5EA;font-family:Georgia,serif;color:#1F2557">
<div style="max-width:560px;margin:0 auto;padding:28px 18px">
 <p style="text-align:center;margin:0 0 10px"><img src="{site}/static/marque/logo-mail.png" alt="Mon Héros du Mois" width="220" style="width:220px;max-width:70%;height:auto;border:0"></p>
 <h1 style="font-size:26px;text-align:center;margin:0 0 18px">{escape(titre_mail)}&nbsp;✨</h1>
 {visuels}
 {dl_html}
 <div style="background:#fff;border-radius:14px;padding:16px 18px;font:15px/1.5 system-ui,sans-serif">
  <p style="margin:0{' 0 8px' if not tout_num else ''}">✅ {escape(quoi[0].upper() + quoi[1:])} {'a été créé et relu' if un else 'ont été créés et relus'} avec soin.</p>
  {impr_html}
 </div>
 <p style="font:14px system-ui,sans-serif;color:#6B6F8E;text-align:center;margin:22px 0 0">Une question&nbsp;? Répondez simplement à ce mail.<br><a href="{site}" style="color:#3D6BD8">{site.replace('https://', '')}</a></p>
</div></body></html>"""
        ok = send_mail(f"📚 {titre_mail} !", texte, reply_to=CONTACT, to=tete["email"], html=html, images=images or None, image_urls=urls)
        if not ok:
            raise RuntimeError("le service d'envoi a refusé le mail")
        log(f"commande {origine} : mail « livre prêt » envoyé à {tete['email']} ({len(fiches)} livre(s))")
        return ok
    except Exception as e:
        db.annuler_mail_pret(origine)                 # pas envoyé : il pourra repartir à la prochaine validation
        DERNIERE_ERREUR_MAIL[oid] = f"{type(e).__name__}: {e}"
        log(f"commande {origine} : mail « livre prêt » impossible : {type(e).__name__}: {e}")
        return False


def mail_expedition(origine, force=False):
    """« Votre colis est parti » : livres de la commande, lien(s) de suivi du transporteur, espace client.
    Envoyé une seule fois automatiquement (quand Lulu passe à SHIPPED) ; force=True : renvoi à la main depuis l'admin."""
    with db._lock, db._db() as c:
        c.execute("create table if not exists mails_expedition (origine text primary key, envoye real)")
        if not force and c.execute("select 1 from mails_expedition where origine=?", (origine,)).fetchone():
            return False
    tete = db.get(origine)
    if not tete or not tete.get("email"):
        return False
    pack = [x for x in db.lister(100000) if (x["origine"] or x["id"]) == origine]
    suivis = sorted({u for x in pack for u in (x.get("suivi") or []) if isinstance(u, str) and u.startswith("http")})
    titres = [x["titre"] for x in sorted(pack, key=lambda x: x.get("numero") or 0) if x.get("titre")]
    try:
        prenom = load_book(origine)[0].get("prenom") or "" if len(titres) <= 1 else ""     # plusieurs livres (souvent plusieurs enfants) : « vos livres »
    except Exception:
        prenom = ""
    site = (os.getenv("PUBLIC_URL") or "https://www.monherosdumois.fr").rstrip("/")     # aussi hors requête (envoi automatique)
    eh = escape
    liste_t = "\n".join(f"– {t}" for t in titres)
    liens_t = "\n".join(f"Suivre le colis{' ' + str(i + 1) if len(suivis) > 1 else ''} : {u}" for i, u in enumerate(suivis)) or \
        "Le numéro de suivi n'est pas encore disponible : vous le retrouverez dans votre espace client."
    texte = (f"Bonjour,\n\nBonne nouvelle : {'le livre de ' + prenom + ' est parti' if prenom else 'vos livres sont partis' if len(titres) > 1 else 'votre commande est partie'} "
             f"de chez notre imprimeur !\n\n{liste_t}\n\n{liens_t}\n\nVous retrouvez aussi le suivi dans votre espace : {site}/compte\n\n"
             f"Une question ? Répondez simplement à ce mail.\n\nÀ très vite,\nL'équipe Mon Héros du Mois\n{site}")
    boutons = "".join(f'<p style="margin:0 0 10px"><a href="{eh(u)}" style="display:inline-block;background:#FFC94A;color:#1F2557;font:800 16px system-ui,sans-serif;'
                      f'padding:14px 26px;border-radius:999px;text-decoration:none">📦 Suivre le colis{" " + str(i + 1) if len(suivis) > 1 else ""}</a></p>'
                      for i, u in enumerate(suivis)) or '<p style="font:15px system-ui,sans-serif">Le numéro de suivi arrive bientôt : il sera dans votre espace client.</p>'
    html = f"""<!doctype html><html><body style="margin:0;background:#FBF5EA;font-family:Georgia,serif;color:#1F2557">
<div style="max-width:520px;margin:0 auto;padding:28px 18px;text-align:center">
 <p style="margin:0 0 10px"><img src="{site}/static/marque/logo-mail.png" alt="Mon Héros du Mois" width="220" style="width:220px;max-width:70%;height:auto;border:0"></p>
 <h1 style="font-size:24px;margin:0 0 14px">Votre colis est parti !</h1>
 <p style="font:15px/1.5 system-ui,sans-serif;margin:0 0 16px">{eh('Le livre de ' + prenom + ' a quitté' if prenom else 'Vos livres ont quitté' if len(titres) > 1 else 'Votre commande a quitté')} notre imprimeur :</p>
 <p style="font:15px/1.6 system-ui,sans-serif;margin:0 0 20px">{'<br>'.join('« ' + eh(t) + ' »' for t in titres)}</p>
 {boutons}
 <p style="font:14px system-ui,sans-serif;margin:16px 0 0"><a href="{site}/compte" style="color:#3D6BD8">Retrouver ma commande dans mon espace</a></p>
 <p style="font:13px system-ui,sans-serif;color:#6B6F8E;margin:22px 0 0">Une question&nbsp;? Répondez simplement à ce mail.</p>
</div></body></html>"""
    sujet = f"📦 Le livre de {prenom} est en route !" if prenom else "📦 Vos livres sont en route !" if len(titres) > 1 else "📦 Votre colis est en route !"
    ok = send_mail(sujet, texte, reply_to=CONTACT, to=tete["email"], html=html)
    if ok:
        with db._lock, db._db() as c:
            c.execute("insert or replace into mails_expedition values (?,?)", (origine, time.time()))
    log(f"commande {origine} : mail d'expédition {'envoyé' if ok else 'non envoyé'} à {tete['email']} ({len(suivis)} lien(s) de suivi)")
    return ok


def mail_alerte_commande(oid):
    """Mail à Alex à chaque commande payée (ALERTE_EMAIL dans Railway, sinon l'adresse de contact). Jamais pour un essai."""
    try:
        o = db.get(oid)
        if not o or (o["formule"] or "").startswith("essai") or not mail_configure():
            return False
        try:
            brut = json.loads((STORE / oid / "livre.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            brut = {}
        form = brut.get("form") or {}
        eu = lambda c: f"{c / 100:.2f}".replace(".", ",") + " €"
        lignes = [l for l in (brut.get("lignes") or []) if isinstance(l, (list, tuple)) and len(l) >= 3]
        detail = "\n".join(f"– {l[0]}{' × ' + str(l[1]) if int(l[1]) > 1 else ''} : {eu(int(l[1]) * int(l[2]))}" for l in lignes) or \
                 f"– {(paiement.FORMULES.get(o['formule']) or {}).get('nom') or o['formule']}"
        a = o.get("adresse") or {}
        reel = factures.paiement_reel(o)
        site = (os.getenv("PUBLIC_URL") or "https://www.monherosdumois.fr").rstrip("/")
        prenom = form.get("prenom") or "?"
        try:
            import suivi
            pub = suivi.origine_commande(oid)
        except Exception:
            pub = None
        texte = (f"Nouvelle commande payée{'' if reel else ' (PAIEMENT DE TEST)'} : {eu(o['montant'] or 0)}\n\n"
                 f"Pour : {prenom} · univers : {form.get('univers') or '—'}\n{detail}\n"
                 f"{'Code promo : ' + form['code_promo'] + chr(10) if form.get('code_promo') else ''}"
                 f"{'Cadeau de : ' + form['cadeau_de'] + chr(10) if form.get('cadeau_de') else ''}\n"
                 f"Client : {a.get('nom') or ''} · {o.get('email') or ''} · {a.get('ville') or ''} ({a.get('pays') or ''})\n"
                 f"{'Venue de : ' + pub + chr(10) if pub else ''}"
                 f"Référence : {oid.upper()}\n\nLa fabrication est lancée. Tu recevras le livre « à relire » dans l'admin :\n{site}/admin")
        ok = send_mail(f"🎉 Nouvelle commande : {eu(o['montant'] or 0)} pour {prenom}{'' if reel else ' (test)'}", texte,
                       reply_to=o.get("email") or None, to=os.getenv("ALERTE_EMAIL") or CONTACT)
        log(f"commande {oid} : alerte « nouvelle commande » {'envoyée' if ok else 'non envoyée'}")
        return ok
    except Exception as e:
        log(f"commande {oid} : alerte « nouvelle commande » impossible : {type(e).__name__}: {e}")
        return False


EBOOK_ACCORD = ("Contenu numérique (e-book) : vous avez demandé sa création dès le paiement et renoncé à votre droit de rétractation "
                "(article L221-28, 13° du Code de la consommation). Ce message en est la confirmation.")


def mail_confirmation(oid):
    """Mail au client juste après le paiement : récapitulatif (lignes payées), adresse, étapes et délai estimé. Une seule fois
    (appelé par confirm_paid, qui ne passe qu'une fois). Jamais pour un essai. Ne bloque jamais la fabrication."""
    try:
        o = db.get(oid)
        if not o or (o["formule"] or "").startswith("essai") or not o.get("email") or not mail_configure():
            return False
        if o["formule"] == "housse":
            import housses
            return housses.mail_confirmation(oid)
        try:
            brut = json.loads((STORE / oid / "livre.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            brut = {}
        form = brut.get("form") or {}
        prenom = form.get("prenom") or "votre enfant"
        site = (os.getenv("PUBLIC_URL") or "https://www.monherosdumois.fr").rstrip("/")
        lignes = [l for l in (brut.get("lignes") or []) if isinstance(l, (list, tuple)) and len(l) >= 3]
        if not lignes or sum(int(l[1]) * int(l[2]) for l in lignes) != (o["montant"] or 0):
            lignes = [((paiement.FORMULES.get(o["formule"]) or {}).get("nom") or "Votre commande Mon Héros du Mois", 1, o["montant"] or 0, "")]
        eu = lambda c: f"{c / 100:.2f}".replace(".", ",") + " €"
        a = o.get("adresse") or {}
        adr = ", ".join(x for x in (a.get("nom"), a.get("adresse1"), a.get("adresse2"), f"{a.get('code_postal') or ''} {a.get('ville') or ''}".strip()) if x)
        d1, d2 = _jours_ouvres(time.time(), 7), _jours_ouvres(time.time(), 15)
        ref = oid.upper()
        rows_txt = "\n".join(f"– {l[0]}{' × ' + str(l[1]) if int(l[1]) > 1 else ''} : {eu(int(l[1]) * int(l[2]))}" for l in lignes)
        texte = (f"Bonjour,\n\nMerci pour votre commande ! Le paiement est bien reçu.\n\nCommande n° {ref} pour {prenom} :\n{rows_txt}\n"
                 f"Total payé : {eu(o['montant'] or 0)}\n\nLivraison : {adr}\n\nEt maintenant ?\n"
                 f"1. Nous créons les illustrations de {prenom} (quelques minutes).\n2. Notre équipe relit chaque page avant l'impression.\n"
                 f"3. Vous recevez un mail dès que tout part à l'impression.\n\nLivraison estimée entre le {_date_fr(d1)} et le {_date_fr(d2)}.\n\n"
                 + (EBOOK_ACCORD + "\n\n" if form.get("ebook") else "") +
                 f"Une question ? Répondez simplement à ce mail.\n\nÀ très vite,\nL'équipe Mon Héros du Mois\n{site}")
        pj = None
        if o.get("projet_id"):
            import parcours
            pj = parcours.get(o["projet_id"])
        if pj and o["formule"] == "relie":            # livre relié d'un livre numérique : le fichier est déjà prêt et figé
            texte = texte.replace(f"1. Nous créons les illustrations de {prenom} (quelques minutes).\n2. Notre équipe relit chaque page avant l'impression.",
                                  "1. Votre version validée est enregistrée telle quelle pour l'impression.\n2. Notre équipe vérifie le fichier avant de l'envoyer à l'imprimeur.")
            html = None
        elif pj and paiement.numerique(o["formule"]):  # livre numérique du parcours : suivi réel sur « Mon livre », aucun délai promis
            lien_ml = f"{site}/mon-livre/{pj['id']}?j={pj['jeton']}"
            texte = (f"Bonjour,\n\nMerci ! Le paiement de votre livre numérique pour {prenom} est bien reçu ({eu(o['montant'] or 0)}).\n\n"
                     f"Commande n° {ref}.\n\nLa création commence maintenant. Suivez-la, puis lisez, corrigez et téléchargez le livre ici "
                     f"(lien personnel, à garder) :\n{lien_ml}\n\nNous vous écrivons dès qu'il est disponible. Vous pourrez ensuite, si vous le souhaitez, "
                     f"commander sa version reliée : le montant du livre numérique sera déduit.\n\n{EBOOK_ACCORD}\n\n"
                     f"Une question ? Répondez simplement à ce mail.\n\nÀ très vite,\nL'équipe Mon Héros du Mois\n{site}")
            ok = send_mail(f"✨ C'est parti : le livre de {prenom} est en création", texte, reply_to=CONTACT, to=o["email"])
            log(f"commande {oid} : mail de confirmation (parcours) {'envoyé' if ok else 'non envoyé'} à {o['email']}")
            return ok
        if paiement.numerique(o["formule"]) and not (form.get("calendrier") or form.get("coloriage") or form.get("objets")):
            texte = texte.replace(f"Livraison : {adr}\n\n", "").replace("2. Notre équipe relit chaque page avant l'impression.\n3. Vous recevez un mail dès que tout part à l'impression.",
                                  "2. Notre équipe relit chaque page.\n3. Vous recevez l'e-book par mail, sous 48 h, avec son lien de téléchargement.").replace(
                                  f"Livraison estimée entre le {_date_fr(d1)} et le {_date_fr(d2)}.\n\n", "")
        rows_html = "".join(f'<tr><td style="padding:6px 0">{escape(str(l[0]))}{" × " + str(l[1]) if int(l[1]) > 1 else ""}</td>'
                            f'<td style="padding:6px 0;text-align:right;white-space:nowrap">{eu(int(l[1]) * int(l[2]))}</td></tr>' for l in lignes)
        html = f"""<!doctype html><html><body style="margin:0;background:#FBF5EA;font-family:Georgia,serif;color:#1F2557">
<div style="max-width:560px;margin:0 auto;padding:28px 18px">
 <p style="text-align:center;margin:0 0 10px"><img src="{site}/static/marque/logo-mail.png" alt="Mon Héros du Mois" width="220" style="width:220px;max-width:70%;height:auto;border:0"></p>
 <h1 style="font-size:26px;text-align:center;margin:0 0 6px">Merci, c'est commandé&nbsp;✨</h1>
 <p style="font:15px system-ui,sans-serif;text-align:center;color:#6B6F8E;margin:0 0 20px">Commande n° {escape(ref)} · pour {escape(prenom)}</p>
 <div style="background:#fff;border-radius:14px;padding:16px 18px;font:15px/1.4 system-ui,sans-serif;margin:0 0 14px">
  <table role="presentation" style="width:100%;border-collapse:collapse">{rows_html}
   <tr><td style="padding:10px 0 0;border-top:1px solid #EFE6D2"><b>Total payé</b></td><td style="padding:10px 0 0;border-top:1px solid #EFE6D2;text-align:right"><b>{eu(o['montant'] or 0)}</b></td></tr></table>
  <p style="margin:12px 0 0;color:#6B6F8E;font-size:14px">📦 Livraison : {escape(adr)}</p>
 </div>
 {('<p style="font:13px/1.5 system-ui,sans-serif;color:#6B6F8E;margin:0 0 14px">' + escape(EBOOK_ACCORD) + '</p>') if form.get("ebook") else ''}
 <div style="background:#fff;border-radius:14px;padding:16px 18px;font:15px/1.5 system-ui,sans-serif">
  <p style="margin:0 0 8px"><b>Et maintenant&nbsp;?</b></p>
  <p style="margin:0 0 6px">🎨 Nous créons les illustrations de {escape(prenom)}.</p>
  <p style="margin:0 0 6px">👀 Notre équipe relit chaque page avant l'impression.</p>
  <p style="margin:0 0 6px">✉️ Vous recevez un mail dès que tout part à l'impression.</p>
  <p style="margin:0">📬 Livraison estimée <b>entre le {_date_fr(d1)} et le {_date_fr(d2)}</b>.</p>
 </div>
 <p style="font:14px system-ui,sans-serif;color:#6B6F8E;text-align:center;margin:22px 0 0">Une question&nbsp;? Répondez simplement à ce mail.<br><a href="{site}" style="color:#3D6BD8">{site.replace('https://', '')}</a></p>
</div></body></html>"""
        ok = send_mail(f"✨ Commande confirmée : l'univers de {prenom} est en préparation" if o["formule"] != "relie" else f"✨ Commande confirmée : le livre relié de {prenom}",
                       texte, reply_to=CONTACT, to=o["email"], html=html)
        log(f"commande {oid} : mail de confirmation {'envoyé' if ok else 'non envoyé'} à {o['email']}")
        return ok
    except Exception as e:
        log(f"commande {oid} : mail de confirmation impossible : {type(e).__name__}: {e}")
        return False


def _mail_pret_async(oid):
    threading.Thread(target=mail_livre_pret, args=(oid,), daemon=True).start()


@bp.post("/api/contact")
def contact():
    d = request.get_json(force=True, silent=True) or {}
    if d.get("site"):                                     # champ piège invisible : robot
        return jsonify(ok=True)
    clean = lambda v, n: re.sub(r"[ \t]+", " ", str(v or "")).strip()[:n]
    nom, email, msg = clean(d.get("nom"), 80), clean(d.get("email"), 190), clean(d.get("message"), 3000)
    sujet = SUJETS.get(d.get("sujet"), SUJETS["question"])
    if not EMAIL.match(email):
        return jsonify(erreur="Adresse e-mail invalide."), 400
    if len(msg) < 5:
        return jsonify(erreur="Écrivez votre message."), 400
    if db.messages_recent(email, time.time() - 3600) >= 5:
        return jsonify(erreur="Trop de messages envoyés, réessayez dans une heure."), 429
    mid = db.message_add(nom, email, sujet, msg)
    try:
        if send_mail(f"[Site] {sujet} – {nom or email}", f"De : {nom} <{email}>\nSujet : {sujet}\n\n{msg}", reply_to=email):
            db.message_update(mid, envoye=1)
    except Exception:
        traceback.print_exc()
    log(f"message de contact n°{mid} ({sujet})")
    return jsonify(ok=True)


@bp.get("/admin/api/messages")
def admin_messages():
    if not admin_ok():
        abort(403)
    return jsonify(messages=db.messages(), envoi=mail_configure())
