"""Annonces saisonnières : une seule source de dates, pour qu'aucune annonce ne reste affichée après sa date limite.

Noël : date limite de commande pour une livraison en France avant Noël = 1er décembre (règle existante du site).
- du 1er octobre au 30 novembre : « commandez avant le 1er décembre » (annonce active) ;
- du 1er au 25 décembre : on prévient que les nouvelles commandes arrivent après Noël ;
- le reste de l'année : rappel neutre, sans urgence.
"""
import datetime as dt

LIMITE_NOEL = (12, 1)          # (mois, jour)
DEBUT_ANNONCE_NOEL = (10, 1)


def _auj(now=None):
    return (now or dt.datetime.now()).date()


def phase_noel(now=None):
    d = _auj(now)
    lim = dt.date(d.year, *LIMITE_NOEL)
    if dt.date(d.year, *DEBUT_ANNONCE_NOEL) <= d < lim:
        return "avant"
    if lim <= d <= dt.date(d.year, 12, 25):
        return "tard"
    return "hors"


def textes_noel(now=None):
    p = phase_noel(now)
    if p == "avant":
        return {"phase": p, "titre": "Pour Noël, commandez avant le 1er décembre",
                "phrase": "Comptez 7 à 15 jours ouvrés : commandé avant le 1er décembre, il arrive pour Noël.",
                "court": "Pour Noël, commandez avant le 1er décembre.",
                "faq": "Jusqu'au 1er décembre pour une livraison en France avant Noël.",
                "desc": "Commandez avant le 1er décembre."}
    if p == "tard":
        return {"phase": p, "titre": "Les délais avant Noël",
                "phrase": "Comptez 7 à 15 jours ouvrés : une commande passée après le 1er décembre arrivera après Noël. Il fera un beau cadeau pour la nouvelle année.",
                "court": "Commandé après le 1er décembre, il arrivera après Noël.",
                "faq": "La date limite pour une livraison avant Noël était le 1er décembre : une commande passée maintenant arrivera après Noël.",
                "desc": "Fabriqué à la commande, livré en 7 à 15 jours ouvrés."}
    return {"phase": p, "titre": "Les délais pour Noël",
            "phrase": "Comptez 7 à 15 jours ouvrés : pour Noël, pensez à commander avant le 1er décembre.",
            "court": "",
            "faq": "Pour une livraison en France avant Noël, commandez avant le 1er décembre.",
            "desc": "Fabriqué à la commande, livré en 7 à 15 jours ouvrés."}


def remplacer(obj, now=None):
    """Remplace les jetons [NOEL_*] dans une structure (textes des pages)."""
    t = textes_noel(now)
    rep = {"[NOEL_TITRE]": t["titre"], "[NOEL_PHRASE]": t["phrase"], "[NOEL_COURT]": t["court"], "[NOEL_FAQ]": t["faq"], "[NOEL_DESC]": t["desc"]}

    def r(x):
        if isinstance(x, str):
            for k, v in rep.items():
                x = x.replace(k, v)
            return x.replace("  ", " ").replace(" .", ".")
        if isinstance(x, (list, tuple)):
            return type(x)(r(i) for i in x)
        if isinstance(x, dict):
            return {k: r(v) for k, v in x.items()}
        return x
    return r(obj)


def api():
    t = textes_noel()
    return {"noel": {"phase": t["phase"], "court": t["court"], "limite": f"{LIMITE_NOEL[1]:02d}/{LIMITE_NOEL[0]:02d}"}}
