# -*- coding: utf-8 -*-
"""Paiement Stripe Checkout (API REST, sans dépendance). Réglages .env : STRIPE_SECRET_KEY (sk_test_… pour les essais),
STRIPE_WEBHOOK_SECRET (whsec_…). Sans clé : paiement simulé (mode test local)."""
import os, re, json, hmac, hashlib, time, urllib.request, urllib.parse, urllib.error

FORMULES = {      # tout se paie en une fois ; les livres d'une commande partent ensemble, dans un seul colis
    "livre":  {"nom": "1 livre personnalisé", "livres": 1, "prix_livre": int(os.getenv("PRIX_LIVRE_1", "2790")), "mode": "payment"},
    "pack3":  {"nom": "3 livres personnalisés", "livres": 3, "prix_livre": int(os.getenv("PRIX_LIVRE_3", "2490")), "mode": "payment"},
    "pack6":  {"nom": "6 livres personnalisés", "livres": 6, "prix_livre": int(os.getenv("PRIX_LIVRE_6", "2390")), "mode": "payment"},
    "pack12": {"nom": "12 livres personnalisés", "livres": 12, "prix_livre": int(os.getenv("PRIX_LIVRE_12", "2290")), "mode": "payment"},
    "fetes":  {"nom": "Les 6 livres de fête", "livres": 6, "prix_livre": int(os.getenv("PRIX_LIVRE_6", "2390")), "mode": "payment"},
}
for _f in FORMULES.values():
    _f["prix"] = _f["livres"] * _f["prix_livre"]          # prix des livres, hors livraison

# Plusieurs enfants, un livre chacun, une seule commande (un seul paiement, un seul colis) : « enfants2 » … « enfants12 ».
# Prix du livre selon le nombre total, comme les packs : dès 3 livres le prix du pack de 3, dès 6 celui du pack de 6, à 12 celui du pack de 12.
def _prix_multi(n):
    k = "pack12" if n >= 12 else "pack6" if n >= 6 else "pack3" if n >= 3 else "livre"
    return FORMULES[k]["prix_livre"]


for _n in range(2, 13):
    FORMULES[f"enfants{_n}"] = {"nom": f"{_n} livres personnalisés, un par enfant", "livres": _n, "prix_livre": _prix_multi(_n),
                                "prix": _n * _prix_multi(_n), "mode": "payment", "multi": True}


# Calendrier mural personnalisé : seul (sa propre formule) ou ajouté à une commande de livres (même colis, prix réduit)
PRIX_CALENDRIER = int(os.getenv("PRIX_CALENDRIER", "3490"))
PRIX_CALENDRIER_AJOUT = int(os.getenv("PRIX_CALENDRIER_AJOUT", "2990"))
FORMULES["calendrier"] = {"nom": "Le calendrier de son année", "livres": 0, "prix_livre": 0, "prix": PRIX_CALENDRIER, "mode": "payment"}
# Cahier de coloriage personnalisé : même principe (seul, ou ajouté à une commande)
PRIX_COLORIAGE = int(os.getenv("PRIX_COLORIAGE", "2490"))
PRIX_COLORIAGE_AJOUT = int(os.getenv("PRIX_COLORIAGE_AJOUT", "1990"))
FORMULES["coloriage"] = {"nom": "Le cahier de coloriage", "livres": 0, "prix_livre": 0, "prix": PRIX_COLORIAGE, "mode": "payment"}
EXTRAS = ("calendrier", "coloriage")         # produits qui ne sont pas des livres (seuls, ou ajoutés à une commande)
# Objets Printful (gourde, tasse, sac à dos) : seulement en ajout à une commande, livraison comprise (colis Printful à part)
OBJETS = {"gourde": {"nom": "Gourde à paille personnalisée", "prix": int(os.getenv("PRIX_GOURDE", "4990"))},
          "tasse": {"nom": "Tasse émaillée personnalisée", "prix": int(os.getenv("PRIX_TASSE", "2490"))},
          "sac": {"nom": "Sac à dos personnalisé", "prix": int(os.getenv("PRIX_SAC", "6490"))}}


# Housse de porte personnalisée (décembre 2026) : prix et délai validés par Alex le 14/12/2026 ; livraison comme le cahier seul
# (7,90 € en France + supplément pays). Fabrication par le fournisseur textile, commandée à la main depuis l'admin en attendant l'API.
PRIX_HOUSSE = int(os.getenv("PRIX_HOUSSE", "2990"))
FORMULES["housse"] = {"nom": "La housse de porte personnalisée", "livres": 0, "prix_livre": 0, "prix": PRIX_HOUSSE, "mode": "payment"}
PAYS_HOUSSE = ("FR", "BE", "LU", "MC", "CH")      # La Réunion : pas de tarif d'envoi connu chez le fournisseur

for _k, _o in OBJETS.items():        # un objet peut aussi se commander seul : il est alors la formule (livraison comprise)
    FORMULES[_k] = {"nom": _o["nom"], "livres": 0, "prix_livre": 0, "prix": _o["prix"], "mode": "payment"}


# E-book (PDF à télécharger) : seul, ou ajouté à des livres imprimés (même histoire, aucune création en plus)
PRIX_EBOOK = int(os.getenv("PRIX_EBOOK", "990"))
PRIX_EBOOK_AJOUT = int(os.getenv("PRIX_EBOOK_AJOUT", "490"))          # par livre du pack
FORMULES["ebook"] = {"nom": "E-book personnalisé (PDF)", "livres": 1, "prix_livre": PRIX_EBOOK, "prix": PRIX_EBOOK, "mode": "payment", "numerique": True}
# Version imprimée d'un e-book déjà créé : même livre, aucune nouvelle création IA
FORMULES["imprime"] = {"nom": "Version imprimée de son e-book", "livres": 1, "prix_livre": FORMULES["livre"]["prix_livre"],
                       "prix": FORMULES["livre"]["prix_livre"], "mode": "payment", "reimpression": True}

# Parcours « Créer son livre » : le livre numérique (formule « ebook », prix PRIX_EBOOK) se paie d'abord ; la version reliée se
# commande ensuite (formule « relie ») : prix du livre relié (PRIX_LIVRE_1) × quantité, MOINS le montant numérique réellement payé
# (une seule fois par livre, jamais sur la livraison), plus la livraison. Aucun nouveau tarif : ce sont les prix déjà en place.
FORMULES["relie"] = {"nom": "Livre relié de son livre numérique", "livres": 1, "prix_livre": FORMULES["livre"]["prix_livre"],
                     "prix": FORMULES["livre"]["prix_livre"], "mode": "payment", "reimpression": True}
QUANTITES_RELIE = (1, 2, 3)          # exemplaires du même livre dans une commande reliée


def port_relie(n, pays="FR"):
    """Livraison d'une commande reliée de n exemplaires du même livre : grille des livres (1 livre, 2 à 5 livres, offerte dès 6)."""
    pays = (pays or "FR").upper()
    if pays in PAYS_PORT_REEL and PORT_REEL:
        return PORT_REEL("livre" if n == 1 else "pack3", False, False)
    base = PORT_FR[1] if n == 1 else 0 if n >= 6 else PORT_FR[3]
    return base + SUPPLEMENT_PAYS.get(pays, SUPPLEMENT_PAYS["BE"])


def devis_relie(n, credit, pays="FR", promo=None):
    """Montants d'une commande reliée, calculés ICI (jamais par le navigateur). credit : montant numérique réellement payé, en
    centimes, appliqué une seule fois. Code promo : sur le complément des livres, jamais sur la livraison."""
    n = int(n)
    if n not in QUANTITES_RELIE:
        raise ValueError("quantité non proposée")
    unit = FORMULES["relie"]["prix_livre"]
    livres = unit * n
    deduction = max(0, min(int(credit or 0), livres))
    p = promo_valide(promo)
    remise = round((livres - deduction) * p[1] / 100) if p else 0
    port = port_relie(n, pays)
    return {"quantite": n, "prix_unitaire": unit, "livres": livres, "deduction": deduction, "remise": remise,
            "code_promo": p[0] if p else None, "port": port, "total": livres - deduction - remise + port}


def checkout_libre(order_id, email, base_url, lignes_stripe, remise_cents=0, remise_nom=None, retour=None, metadata=None):
    """Paiement Stripe à partir de lignes déjà calculées côté serveur : [(libellé, prix unitaire, quantité)].
    remise_cents : un coupon à usage unique du montant exact (déduction numérique + code promo), jamais négatif."""
    items = [{"price_data": {"currency": "eur", "unit_amount": int(u), "product_data": {"name": n[:250]}}, "quantity": int(q)}
             for n, u, q in lignes_stripe if int(u) > 0 and int(q) > 0]
    retour = retour or f"{base_url}/creer?commande={order_id}"
    sep = "&" if "?" in retour else "?"
    data = {"mode": "payment", "customer_email": email, "client_reference_id": order_id, "locale": "fr", "line_items": items,
            "metadata": dict(metadata or {}, commande=order_id), "payment_intent_data": {"metadata": {"commande": order_id}},
            "success_url": f"{retour}{sep}commande={order_id}&session_id={{CHECKOUT_SESSION_ID}}",
            "cancel_url": f"{retour}{sep}commande={order_id}&annule=1"}
    if remise_cents > 0:
        cp = _api("POST", "/coupons", {"amount_off": int(remise_cents), "currency": "eur", "duration": "once", "max_redemptions": 1,
                                       "name": (remise_nom or "Déduction")[:40], "metadata": {"commande": order_id}})
        data["discounts"] = [{"coupon": cp["id"]}]
    s = _api("POST", "/checkout/sessions", data, cle=f"checkout-{order_id}")
    return s["id"], s["url"]


# Grand livre A4 portrait (3 à 5 histoires, un monde par histoire, réunies en UN livre). Proposé seulement quand Alex a fixé ses
# prix dans Railway (PRIX_GRAND_3, PRIX_GRAND_4, PRIX_GRAND_5, en centimes) : aucun prix par défaut, rien n'est inventé.
for _n in (3, 4, 5):
    _p = os.getenv(f"PRIX_GRAND_{_n}", "").strip()
    if _p.isdigit() and int(_p) > 0:
        FORMULES[f"grand{_n}"] = {"nom": f"Grand livre A4 · {_n} histoires", "livres": _n, "prix": int(_p), "prix_livre": int(_p) // _n,
                                  "mode": "payment", "grand": True}
PORT_GRAND = int(os.getenv("PORT_GRAND", "990"))          # un grand livre rigide A4 : un colis plus lourd


def grand(formule):
    return bool((FORMULES.get(formule) or {}).get("grand"))


def numerique(formule):
    return bool((FORMULES.get(formule) or {}).get("numerique"))


def ebook_ajoute(formule, ebook):
    """La version e-book est-elle AJOUTÉE à des livres imprimés ? (la formule « ebook » la compte déjà)"""
    return bool(ebook) and not numerique(formule) and not grand(formule) and FORMULES.get(formule, {}).get("livres", 0) > 0


def objets_valides(objets, formule=None):
    """Objets ajoutés (sans doublon), sans celui qui est déjà la formule (objet commandé seul)."""
    return [k for k in dict.fromkeys(objets or []) if k in OBJETS and k != formule]

# Livraison (centimes), un seul colis par commande. Offerte dès 6 livres en France ; supplément pour les autres pays.
PORT_FR = {1: int(os.getenv("PORT_1", "790")), 3: int(os.getenv("PORT_3", "990"))}
SUPPLEMENT_PAYS = {"FR": 0, "BE": int(os.getenv("PORT_SUPPL_UE", "400")), "LU": int(os.getenv("PORT_SUPPL_UE", "400")),
                   "MC": int(os.getenv("PORT_SUPPL_UE", "400")), "CH": int(os.getenv("PORT_SUPPL_CH", "900")),
                   "RE": 0}                      # La Réunion : voir PAYS_PORT_REEL (port réel de Lulu)


PAYS_PORT_REEL = {"RE"}       # La Réunion : le client paie le port réel de Lulu pour SON colis, sans marge et sans livraison offerte
PORT_REEL = None              # fonction (formule, calendrier, coloriage) -> centimes, branchée par boutique.py (devis Lulu)


def frais_port(formule, pays="FR", physique=False, calendrier=False, coloriage=False):
    if formule == "housse":
        if (pays or "FR").upper() not in PAYS_HOUSSE:
            raise ValueError("La housse de porte n'est pas encore livrée dans ce pays.")
        return PORT_FR[1] + SUPPLEMENT_PAYS.get((pays or "FR").upper(), SUPPLEMENT_PAYS["BE"])
    if formule in OBJETS:                       # objet seul : livraison comprise dans son prix (atelier Printful)
        return 0
    if (pays or "FR").upper() in PAYS_PORT_REEL and PORT_REEL:
        if numerique(formule) and not (physique or calendrier or coloriage):
            return 0
        return PORT_REEL(formule, bool(calendrier), bool(coloriage))
    if numerique(formule):                      # e-book : rien à livrer, sauf un calendrier ou un cahier ajouté
        return PORT_FR[1] + SUPPLEMENT_PAYS.get((pays or "FR").upper(), SUPPLEMENT_PAYS["BE"]) if physique else 0
    n = FORMULES[formule]["livres"]
    base = PORT_GRAND if grand(formule) else PORT_FR[1] if formule in EXTRAS else 0 if n >= 6 else PORT_FR.get(n, PORT_FR[3])
    return base + SUPPLEMENT_PAYS.get((pays or "FR").upper(), SUPPLEMENT_PAYS["BE"])


def avec_calendrier(formule, calendrier):
    """Un calendrier est-il AJOUTÉ à une commande de livres ? (la formule « calendrier » le compte déjà dans son prix)"""
    return bool(calendrier) and formule != "calendrier"


# Codes promo : PROMOS="FAMILLE:10,NOEL:15" dans Railway (pourcentage sur les créations, jamais sur la livraison)
def promos():
    """Codes promo : ceux du site (variable PROMOS) + ceux des partenaires actifs (remise 0 à 50 %, 0 = code de suivi seul)."""
    out = promos_env()
    try:
        import affiliation
        for k, v in affiliation.actifs().items():
            out.setdefault(k, v)
    except Exception:
        pass
    return out


def promos_env():
    out = {}
    for x in os.getenv("PROMOS", "FAMILLE:10").split(","):
        if ":" in x:
            k, v = x.split(":", 1)
            try:
                pct = int(v.strip())
            except ValueError:
                continue
            if k.strip() and 0 < pct <= 50:
                out[k.strip().upper()] = pct
    return out


def promo_valide(code):
    """(CODE, pourcentage) si le code existe, sinon None. Insensible à la casse et aux espaces."""
    c = re.sub(r"\s+", "", str(code or "")).upper()[:30]
    return (c, promos()[c]) if c in promos() else None


def _brut(formule, pays, calendrier, coloriage, objets, ebook=False):
    return (FORMULES[formule]["prix"] + sum(OBJETS[k]["prix"] for k in objets_valides(objets, formule)) + (PRIX_CALENDRIER_AJOUT if avec_calendrier(formule, calendrier) else 0)
            + (PRIX_COLORIAGE_AJOUT if coloriage and formule != "coloriage" else 0)
            + (PRIX_EBOOK_AJOUT * FORMULES[formule]["livres"] if ebook_ajoute(formule, ebook) else 0))


def remise(formule, pays="FR", calendrier=False, coloriage=False, objets=(), promo=None, ebook=False):
    p = promo_valide(promo)
    return round(_brut(formule, pays, calendrier, coloriage, objets, ebook) * p[1] / 100) if p else 0


def total(formule, pays="FR", calendrier=False, coloriage=False, objets=(), promo=None, ebook=False):
    return (_brut(formule, pays, calendrier, coloriage, objets, ebook) + frais_port(formule, pays, physique=bool(calendrier or coloriage), calendrier=calendrier, coloriage=coloriage)
            - remise(formule, pays, calendrier, coloriage, objets, promo, ebook))


def lignes(formule, pays="FR", calendrier=False, coloriage=False, objets=(), promo=None, ebook=False):
    """Détail facturable d'une commande, tel qu'encaissé : [(libellé, quantité, prix unitaire TTC en centimes, catégorie)].
    Catégorie = livre | calendrier | coloriage | objet | port (sert au taux de TVA)."""
    f = FORMULES[formule]
    out = []
    if numerique(formule):
        out.append(("E-book illustré personnalisé (PDF à télécharger)", 1, f["prix_livre"], "ebook"))
    elif grand(formule):
        out.append((f"Grand livre illustré personnalisé A4, {f['livres']} histoires", 1, f["prix"], "livre"))
    elif f["livres"]:
        out.append((f"Livre illustré personnalisé ({f['nom']})", f["livres"], f["prix_livre"], "livre"))
    if ebook_ajoute(formule, ebook):
        out.append(("Version e-book (PDF) de chaque livre, en ajout", f["livres"], PRIX_EBOOK_AJOUT, "ebook"))
    if formule == "calendrier":
        out.append(("Calendrier mural personnalisé (12 mois)", 1, PRIX_CALENDRIER, "calendrier"))
    elif calendrier:
        out.append(("Calendrier mural personnalisé (12 mois), en ajout", 1, PRIX_CALENDRIER_AJOUT, "calendrier"))
    if formule == "coloriage":
        out.append(("Cahier de coloriage personnalisé (30 pages : coloriages et jeux)", 1, PRIX_COLORIAGE, "coloriage"))
    elif coloriage:
        out.append(("Cahier de coloriage personnalisé (30 pages : coloriages et jeux), en ajout", 1, PRIX_COLORIAGE_AJOUT, "coloriage"))
    if formule == "housse":
        out.append(("Housse de porte personnalisée", 1, PRIX_HOUSSE, "objet"))
    for k in ([formule] if formule in OBJETS else []) + objets_valides(objets, formule):
        out.append((f"{OBJETS[k]['nom']}, livraison comprise", 1, OBJETS[k]["prix"], "objet"))
    r = remise(formule, pays, calendrier, coloriage, objets, promo, ebook)
    if r:
        c, pct = promo_valide(promo)
        out.append((f"Remise code {c} (-{pct} %)", 1, -r, "remise"))
    port = frais_port(formule, pays, physique=bool(calendrier or coloriage), calendrier=calendrier, coloriage=coloriage)
    if port:
        out.append(("Livraison", 1, port, "port"))
    return out


def grille():
    """Prix affichés par le site (en centimes) : une seule source pour la page d'accueil et la commande."""
    return {"formules": {k: {"nom": f["nom"], "livres": f["livres"], "prix_livre": f["prix_livre"], "prix": f["prix"], "grand": bool(f.get("grand"))} for k, f in FORMULES.items()},
            "port_grand": PORT_GRAND,
            "port_fr": {str(k): v for k, v in PORT_FR.items()}, "port_offert_des": 6, "supplement_pays": SUPPLEMENT_PAYS,
            "calendrier": {"seul": PRIX_CALENDRIER, "ajout": PRIX_CALENDRIER_AJOUT, "port": PORT_FR[1]},
            "coloriage": {"seul": PRIX_COLORIAGE, "ajout": PRIX_COLORIAGE_AJOUT, "port": PORT_FR[1]},
            "ebook": {"seul": PRIX_EBOOK, "ajout": PRIX_EBOOK_AJOUT},
            "objets": {k: {"nom": v["nom"], "prix": v["prix"]} for k, v in OBJETS.items()},
            "housse": {"prix": PRIX_HOUSSE, "port": PORT_FR[1], "pays": list(PAYS_HOUSSE)}}


class StripeError(Exception):
    pass


def configured():
    return os.getenv("STRIPE_SECRET_KEY", "").startswith(("sk_", "rk_"))


def live():
    return os.getenv("STRIPE_SECRET_KEY", "").startswith(("sk_live", "rk_live"))


def _flat(d, prefix=""):
    out = []
    for k, v in d.items():
        key = f"{prefix}[{k}]" if prefix else k
        if isinstance(v, dict):
            out += _flat(v, key)
        elif isinstance(v, list):
            for i, x in enumerate(v):
                out += _flat(x, f"{key}[{i}]") if isinstance(x, dict) else [(f"{key}[{i}]", str(x))]
        elif v is not None:
            out.append((key, "true" if v is True else "false" if v is False else str(v)))
    return out


def _api(method, path, data=None, cle=None):
    body = urllib.parse.urlencode(_flat(data)).encode() if data else None
    h = {"Authorization": "Bearer " + os.getenv("STRIPE_SECRET_KEY", "")}
    if cle:                                   # clé d'idempotence : un double envoi ne crée jamais deux sessions de paiement
        h["Idempotency-Key"] = cle
    req = urllib.request.Request("https://api.stripe.com/v1" + path, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode())["error"]["message"]
        except Exception:
            msg = str(e)
        raise StripeError(f"Stripe : {msg}")


def checkout(order_id, formule, email, base_url, pays="FR", calendrier=False, coloriage=False, objets=(), promo=None, remise_cents=0, ebook=False, retour=None,
             remise_nom=None):
    """Paiement unique : les livres (quantité × prix du livre), le calendrier s'il y en a un, puis la livraison sur une ligne
    à part (si elle n'est pas offerte)."""
    f = FORMULES[formule]
    items = []
    if numerique(formule):
        items.append({"price_data": {"currency": "eur", "unit_amount": f["prix_livre"],
                                     "product_data": {"name": "Mon Héros du Mois – e-book personnalisé (PDF à télécharger)"}}, "quantity": 1})
    elif grand(formule):
        items.append({"price_data": {"currency": "eur", "unit_amount": f["prix"],
                                     "product_data": {"name": f"Mon Héros du Mois – grand livre A4 personnalisé ({f['livres']} histoires)"}}, "quantity": 1})
    elif f["livres"]:
        items.append({"price_data": {"currency": "eur", "unit_amount": f["prix_livre"],
                                     "product_data": {"name": f"Mon Héros du Mois – livre personnalisé ({f['nom']})"}}, "quantity": f["livres"]})
    if ebook_ajoute(formule, ebook):
        items.append({"price_data": {"currency": "eur", "unit_amount": PRIX_EBOOK_AJOUT,
                                     "product_data": {"name": "Mon Héros du Mois – version e-book (PDF) de chaque livre"}}, "quantity": f["livres"]})
    if formule == "calendrier" or calendrier:
        prix = PRIX_CALENDRIER if formule == "calendrier" else PRIX_CALENDRIER_AJOUT
        items.append({"price_data": {"currency": "eur", "unit_amount": prix,
                                     "product_data": {"name": "Mon Héros du Mois – calendrier mural personnalisé (12 mois)"}}, "quantity": 1})
    if formule == "coloriage" or coloriage:
        prix = PRIX_COLORIAGE if formule == "coloriage" else PRIX_COLORIAGE_AJOUT
        items.append({"price_data": {"currency": "eur", "unit_amount": prix,
                                     "product_data": {"name": "Mon Héros du Mois – cahier de coloriage personnalisé (30 pages)"}}, "quantity": 1})
    if formule == "housse":
        items.append({"price_data": {"currency": "eur", "unit_amount": PRIX_HOUSSE,
                                     "product_data": {"name": "Mon Héros du Mois – housse de porte personnalisée"}}, "quantity": 1})
    for k in ([formule] if formule in OBJETS else []) + objets_valides(objets, formule):
        items.append({"price_data": {"currency": "eur", "unit_amount": OBJETS[k]["prix"],
                                     "product_data": {"name": f"Mon Héros du Mois – {OBJETS[k]['nom'].lower()} (livraison comprise)"}}, "quantity": 1})
    port = frais_port(formule, pays, physique=bool(calendrier or coloriage) if numerique(formule) else False, calendrier=calendrier, coloriage=coloriage)
    if port:
        items.append({"price_data": {"currency": "eur", "unit_amount": port, "product_data": {"name": "Livraison (un seul colis)"}}, "quantity": 1})
    data = {"mode": "payment", "customer_email": email, "client_reference_id": order_id, "locale": "fr", "line_items": items,
            "metadata": {"commande": order_id, "formule": formule}, "payment_intent_data": {"metadata": {"commande": order_id}},
            "success_url": f"{retour or base_url + '/creer?x=1'}&commande={order_id}&session_id={{CHECKOUT_SESSION_ID}}",
            "cancel_url": f"{retour or base_url + '/creer?x=1'}&commande={order_id}&annule=1"}
    if remise_cents > 0:              # code promo et/ou carte cadeau : coupon Stripe à usage unique, du montant exact
        p = promo_valide(promo)
        nom = " + ".join(x for x in ((f"Code {p[0]} (-{p[1]} %)" if p else None), remise_nom) if x) or "Remise"
        cp = _api("POST", "/coupons", {"amount_off": int(remise_cents), "currency": "eur", "duration": "once", "max_redemptions": 1,
                                       "name": nom[:40], "metadata": {"commande": order_id}}, cle=f"coupon-{order_id}")
        data["discounts"] = [{"coupon": cp["id"]}]
        if p:
            data["metadata"]["code_promo"] = p[0]
    s = _api("POST", "/checkout/sessions", data, cle=f"checkout-{order_id}")
    return s["id"], s["url"]


def session(session_id):
    return _api("GET", "/checkout/sessions/" + urllib.parse.quote(session_id))


def cancel_subscription(sub_id):
    return _api("DELETE", "/subscriptions/" + urllib.parse.quote(sub_id))


def verify_webhook(payload: bytes, header: str, tolerance=300):
    """Vérifie la signature Stripe (en-tête Stripe-Signature) et renvoie l'événement."""
    secret = os.getenv("STRIPE_WEBHOOK_SECRET", "")
    if not secret:
        raise StripeError("STRIPE_WEBHOOK_SECRET manquant")
    parts = [p.split("=", 1) for p in (header or "").split(",") if "=" in p]
    ts = next((v for k, v in parts if k == "t"), None)
    sigs = [v for k, v in parts if k == "v1"]
    if not ts or not sigs:
        raise StripeError("signature absente")
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, s) for s in sigs):
        raise StripeError("signature invalide")
    if abs(time.time() - int(ts)) > tolerance:
        raise StripeError("signature expirée")
    return json.loads(payload.decode())


def invoice_subscription(inv):
    """Identifiant d'abonnement d'une facture (ancien et nouveau format de l'API Stripe)."""
    return inv.get("subscription") or (((inv.get("parent") or {}).get("subscription_details") or {}).get("subscription"))


def stop_after_period(sub_id):
    """Dernière mensualité payée : l'abonnement Stripe s'arrête à la fin de la période, sans nouveau prélèvement."""
    return _api("POST", f"/subscriptions/{sub_id}", {"cancel_at_period_end": "true"})
