# -*- coding: utf-8 -*-
"""Procédé des livres Mila et Noé, raccordé au site (voir kit/LIRE_EN_PREMIER_CLAUDE.md).

Chaîne : configuration enregistrée -> instantané immuable (version + empreinte) -> fiches des personnages
-> références d'identité contrôlées (+ fiche de groupe) -> récit et storyboard (9 doubles pages) -> couverture
-> panorama pilote -> 8 autres panoramas 2:1 -> contrôles -> assemblage PDF (moteur du kit) -> rendu contrôlé.

Règles tenues ici :
- seules les données enregistrées à la commande servent (jamais les valeurs par défaut du formulaire) ;
- « aucun » reste une valeur explicite ; chaque personnage garde son identifiant ; les animaux ne sont jamais fusionnés ;
- références de STYLE (Mila, Noé) et d'IDENTITÉ (portraits de l'enfant, du doudou, des animaux) séparées ;
- les fichiers image sont réellement envoyés à chaque appel, et tracés (rôle, empreinte, taille) ;
- un panorama 2:1 est demandé en paramètre de taille ; une image qui n'est pas en 2:1 est refusée (jamais étirée ni coupée) ;
- corrections automatiques limitées (2 par image), la meilleure tentative est gardée, un écart persistant -> relecture humaine ;
- textes contrôlés avec la police et la largeur du moteur AVANT de payer les illustrations (jamais de réduction du corps)."""
import os, re, json, time, math, base64, hashlib, shutil, contextvars, threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageDraw
import generator as G
import budget as BU
import moteur_livre as M
import univers as U

KIT = M.KIT
VERSION = "procede-2026-10-07-v2"          # version des prompts et des règles : entre dans les clés de cache
PANO_SIZE = os.getenv("OPENAI_PANO_SIZE", "2048x1024")
COVER_SIZE = os.getenv("OPENAI_COVER_SIZE", "1024x1024")
MAX_CORR = 0                                  # aucune régénération automatique (exigence : plafond 3 $, première sortie conforme)
PROMPT_IMAGE_MAX = 7000                       # octets : au-delà, le prompt est refusé avant tout appel (borne de coût)
REVIEW_MAX_TOKENS = 1000          # écarts en anglais (consignes) + leur traduction française (relecture)
TEXTE_MAX = 16000                             # octets du brief de l'histoire (borne de coût)
RALLONGE_MAX = 24000                          # octets de la demande « rallonger les textes » (borne de coût)
RALLONGE_TOKENS = 4000
REVISION_MAX = 56000                          # octets de la demande de révision (brief + version précédente + problèmes)
FICHE_MAX = 6000                              # octets de la fiche envoyée avec une image à contrôler
MAX_INVENTES = 1                              # personnages inventés récurrents prévus au budget (portrait de référence)
PROMPT_STORY = (KIT / "prompts" / "storyboard.txt").read_text(encoding="utf-8")
PROMPT_IMAGE = (KIT / "prompts" / "illustration.txt").read_text(encoding="utf-8")
STYLE = {"jour": KIT / "style" / "jour-mila-2.jpg", "soir": KIT / "style" / "soir-mila-9.jpg",
         "nuit": KIT / "style" / "nuit-noe-6.jpg", "chambre": KIT / "style" / "chambre-noe-9.jpg",
         "couverture": KIT / "style" / "couverture-mila.jpg"}
THEMES = {"nuit": {"veil": "#171B3A", "ink": "#FFF7E8"}, "mer_nuit": {"veil": "#092D43", "ink": "#FFF7E8"},
          "clair": {"veil": "#F5F0DF", "ink": "#163E49"}}
ETATS = ("queued", "references", "storyboard", "illustrating", "reviewing", "assembling", "ready", "needs_review", "failed")


class ProcedeError(RuntimeError):
    """Erreur structurée : la fabrication s'arrête AVANT de dépenser plus (champ manquant, texte trop long, modèle inadapté…)."""


def model():
    return os.getenv("OPENAI_PANO_MODEL") or G.IMAGE_MODEL


def custom_sizes_ok(m):
    """Tailles libres (2048x1024…) : gpt-image-2 et 2.5 d'après la référence de l'API (vérifiée le 2 octobre 2026)."""
    return m.startswith("gpt-image-2") or m == "chatgpt-image-latest"


def check_model():
    m = model()
    std = {"1024x1024", "1536x1024", "1024x1536"}
    for size in (PANO_SIZE, COVER_SIZE):
        w, h = (int(x) for x in size.split("x"))
        if size not in std and not custom_sizes_ok(m):
            raise ProcedeError(f"Le modèle image « {m} » ne produit pas le format {size}. Règle OPENAI_IMAGE_MODEL "
                               f"(ou OPENAI_PANO_MODEL) sur un modèle qui le gère (gpt-image-2…) : pas de bascule silencieuse.")
        if w % 16 or h % 16:
            raise ProcedeError(f"Taille {size} invalide : largeur et hauteur multiples de 16")
    w, h = (int(x) for x in PANO_SIZE.split("x"))
    if abs(w / h - 2) > 0.001:
        raise ProcedeError(f"OPENAI_PANO_SIZE={PANO_SIZE} n'est pas un 2:1")


MIN_LIBRE_MO = int(os.getenv("DISQUE_MIN_LIBRE_MO", "400"))


def disque_ok(folder):
    """Refuse de lancer (avant toute dépense) s'il ne reste pas assez de place pour enregistrer les images."""
    try:
        libre = shutil.disk_usage(folder).free / 1e6
    except OSError:
        return
    if libre < MIN_LIBRE_MO:
        raise ProcedeError(f"Disque presque plein ({int(libre)} Mo libres, {MIN_LIBRE_MO} Mo nécessaires) : rien n'est lancé. "
                           "Admin > Réglages > « Libérer de la place », ou agrandis le volume Railway, puis relance.")


def image_ok(path):
    """Une image enregistrée est-elle lisible jusqu'au bout ? Sinon (coupure, disque plein) elle est mise de côté pour être refaite."""
    p = Path(path)
    if not p.exists():
        return False
    try:
        with Image.open(p) as im:
            im.load()
        return True
    except Exception:
        d = p.parent / "corrompues"; d.mkdir(exist_ok=True)
        p.rename(d / p.name)
        p.with_suffix(".json").unlink(missing_ok=True)
        return False


def sha(b):
    return hashlib.sha256(b if isinstance(b, bytes) else json.dumps(b, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def fsha(p):
    return sha(Path(p).read_bytes())[:16]


# ====================================================================== 1. instantané de la configuration et fiches
LABELS = {"enfant": ["genre", "peau", "coiffure", "couleur_cheveux", "yeux", "lunettes", "couleur_lunettes", "taches", "tenue", "couleur_tenue"],
          "doudou": ["type", "couleur", "accessoire", "couleur_accessoire"],
          "animal": ["type", "taille", "couleur", "motif", "couleur2", "oreilles", "yeux", "collier"]}


def fiche(c):
    """Fiche d'un personnage configuré : toutes ses caractéristiques, en clair, « aucun » compris."""
    cfg = c.get("config") or {}
    group = {"enfant": "enfant", "doudou": "doudou", "animal": "animal"}.get(c["type"])
    f = {"id": c["id"], "type": c["type"], "nom": c["nom"], "role": c["role"]}
    if c["type"] == "enfant":
        f["age"] = c.get("age")
    for k in LABELS.get(group, []):
        if k not in cfg:
            continue
        v = cfg[k]
        if k == "couleur_lunettes" and cfg.get("lunettes") == "aucune": continue
        if k == "couleur_accessoire" and cfg.get("accessoire") == "aucun": continue
        if k == "couleur2" and cfg.get("motif") == "uni": continue
        if k == "oreilles" and cfg.get("type") not in ("chien", "lapin"): continue
        if group == "animal" and k in G.sans(cfg.get("type")): continue      # race de chien, tortue : couleur du modèle
        n = "espece" if k == "type" else k             # « type » désigne déjà la sorte de personnage
        f[n] = G._opt(group, k, v).get("fr") or v
        f[n + "_id"] = v
    f["description_en"] = c["desc"]
    return f


def snapshot(form, cfg):
    """Instantané immuable de la commande : c'est lui, et lui seul, qui commande l'histoire et les images."""
    if cfg.get("problemes"):
        raise ProcedeError("Configuration incomplète, rien n'est généré : " + " ; ".join(cfg["problemes"]))
    data = {"version": VERSION, "moteur": M.VERSION, "prenom": cfg["personnages"][0]["nom"], "age": str(form.get("age")),
            "personnages": [fiche(c) for c in cfg["personnages"]], "histoire": cfg["histoire"],
            "fetes": form.get("fetes") or "", "anniversaire": form.get("anniversaire") or "",
            "serie": {"total": int(form.get("serie_total") or 0) or None, "formule": form.get("formule") or "livre"},
            "cadeau": {"de": form["cadeau_de"], "message": form.get("cadeau_message", "")} if form.get("cadeau_de") else None,
            "protagoniste": {"enfant": "heros"}.get(form.get("heros_livre") or "enfant", form.get("heros_livre"))}
    if data["protagoniste"] not in {p["id"] for p in data["personnages"]}:
        raise ProcedeError(f"Héros du livre « {form.get('heros_livre')} » absent de la configuration")
    data["empreinte"] = sha({k: v for k, v in data.items()})
    return data


def check_snapshot(snap, form):
    """Les fiches correspondent-elles exactement aux choix enregistrés ? (doudou, animaux, accessoires, « aucun »)."""
    av = form.get("avatar") or {}
    probs = []
    by = {p["id"]: p for p in snap["personnages"]}
    d = av.get("doudou")
    if d and "doudou" not in by: probs.append("doudou enregistré mais absent des fiches")
    if not d and "doudou" in by: probs.append("doudou dans les fiches mais pas dans la commande")
    if d and "doudou" in by:
        for k in ("type", "couleur", "accessoire", "couleur_accessoire"):
            if k == "couleur_accessoire" and d.get("accessoire") == "aucun": continue
            n = "espece" if k == "type" else k
            if by["doudou"].get(n + "_id") != d.get(k): probs.append(f"doudou : {k} {by['doudou'].get(n + '_id')} ≠ {d.get(k)}")
    animaux = av.get("animaux") or []
    if len([p for p in snap["personnages"] if p["type"] == "animal"]) != len(animaux):
        probs.append("nombre d'animaux différent de la commande")
    for i, a in enumerate(animaux):
        f = by.get(f"animal_{i + 1}") or {}
        for k in ("type", "taille", "couleur", "motif", "yeux", "collier"):
            n = "espece" if k == "type" else k
            if f.get(n + "_id") != a.get(k): probs.append(f"animal {i + 1} : {k} {f.get(n + '_id')} ≠ {a.get(k)}")
    fr = av.get("fratrie") or []
    if len([p for p in snap["personnages"] if str(p["id"]).startswith("fratrie_")]) != len(fr):
        probs.append("nombre de frères et sœurs différent de la commande")
    for i, f in enumerate(fr):
        x = by.get(f"fratrie_{i + 1}") or {}
        for k in ("genre", "peau", "coiffure", "couleur_cheveux", "tenue", "couleur_tenue"):
            if x.get(k + "_id") != f.get(k): probs.append(f"frère/sœur {i + 1} : {k} {x.get(k + '_id')} ≠ {f.get(k)}")
    e = av.get("enfant") or {}
    h = by.get("heros") or {}
    for k in ("peau", "coiffure", "couleur_cheveux", "yeux", "lunettes", "tenue", "couleur_tenue"):
        if e and h.get(k + "_id") != e.get(k): probs.append(f"enfant : {k} {h.get(k + '_id')} ≠ {e.get(k)}")
    return probs


# ====================================================================== 2. références d'identité
SYSTEM_REF = """Tu contrôles le portrait de référence d'un personnage d'album jeunesse, avant qu'il serve à illustrer tout le livre.
Compare l'image à la fiche. BLOQUANT : espèce fausse, couleur principale fausse, accessoire absent alors qu'il est demandé,
accessoire présent alors que la fiche dit « aucun », lunettes sur un animal ou une peluche, peluche dessinée comme un animal vivant,
plusieurs personnages, texte écrit. MINEUR : nuance, détail de couture, pose.
Réponds UNIQUEMENT en JSON : {"bloquants": ["consigne de correction en anglais"], "mineurs": ["en français"]}"""


FR = ("\nAjoute aussi la clé \"bloquants_fr\" : chaque élément de « bloquants » traduit en français simple et court, "
      "dans le même ordre (c'est ce que lit la personne qui relit le livre).")


def fr(r):
    """Écarts bloquants à afficher : en français si le contrôle les a traduits, sinon tels quels (anglais)."""
    b, f = r.get("bloquants") or [], r.get("bloquants_fr") or []
    return f if len(f) == len(b) and all(isinstance(x, str) and x.strip() for x in f) else b


def _vision(system, fiche_json, path):
    """Contrôle visuel : UNE fois, budget réservé avant l'appel. Image envoyée en JPEG 1536 px max : coût en tuiles connu."""
    import io
    system = system + FR
    im = Image.open(path).convert("RGB"); im.thumbnail((1536, 1536))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=88)
    b64 = base64.b64encode(buf.getvalue()).decode()
    texte = json.dumps(fiche_json, ensure_ascii=False)
    if len(texte.encode()) > FICHE_MAX:
        return {"bloquants": [], "mineurs": [], "controle_impossible": "fiche trop longue pour la borne de coût prévue"}
    send = lambda: G._client().chat.completions.create(
        model=G.REVIEW_MODEL, response_format={"type": "json_object"}, max_tokens=REVIEW_MAX_TOKENS, messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": [{"type": "text", "text": texte},
                                         {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"}}]}])
    try:
        if BU.LIVRE.get():
            r = BU.appel("controle " + Path(path).name, G.REVIEW_MODEL,
                         BU.cout_chat_max([system, texte], REVIEW_MAX_TOKENS, G.REVIEW_MODEL, [im.size]), send, "controle")
        else:
            r = send()
        G._count("controle", G.REVIEW_MODEL, getattr(r, "usage", None))
        v = json.loads(r.choices[0].message.content)
        v["bloquants"] = [x for x in v.get("bloquants") or [] if isinstance(x, str)][:6]
        v["mineurs"] = [x for x in v.get("mineurs") or [] if isinstance(x, str)][:6]
        v["bloquants_fr"] = [x for x in v.get("bloquants_fr") or [] if isinstance(x, str)][:6]
        return v
    except (G.BudgetError, BU.BudgetLivreError, BU.AppelIncertain):
        raise
    except Exception as e:                        # le contrôle n'a pas pu se faire : c'est dit, jamais « OK » par défaut
        return {"bloquants": [], "mineurs": [], "controle_impossible": str(e)[:200]}


def references(snap, cfg, refs, folder, progress):
    """Un portrait propre par personnage (base : avatar recoloré du navigateur), contrôlé contre sa fiche, 2 corrections au plus."""
    out, rapport = {}, {}
    by = {p["id"]: p for p in snap["personnages"]}

    def un(c):                                          # un personnage : portrait (caché) + contrôle (mémorisé)
        with G.verrou_portrait(c):                     # jumeaux, ou portrait déjà en cours (peint en avance) : jamais deux fois
            return _un(c)

    def _un(c):
        progress(f"Référence : {c['nom']}")
        r = refs.get(c["id"], {})
        neuf = not G.portrait_en_cache(c)
        src = G.draw_portrait(c, r.get("guide"), 0, base=r.get("apercu"), etape=f"portrait {c['id']}")
        controle = Path(str(src) + ".controle.json")       # contrôle mémorisé avec le portrait : jamais refait ni refacturé
        if neuf or not controle.exists():
            v = _vision(SYSTEM_REF, by[c["id"]], src)
            controle.write_text(json.dumps(v, ensure_ascii=False))
        else:
            v = json.loads(controle.read_text())
        best = (src, v, 0)
        dst = Path(folder) / f"portrait_{c['id']}.png"
        shutil.copy(best[0], dst)
        return c["id"], dst, {"fichier": dst.name, "empreinte": fsha(dst), "variante": best[2], **best[1]}

    with ThreadPoolExecutor(max_workers=max(1, min(6, len(cfg["personnages"])))) as ex:   # tous en même temps : l'attente = le plus lent
        futs = [ex.submit(contextvars.copy_context().run, un, c) for c in cfg["personnages"]]
        res = [f.result() for f in futs]
    for cid, dst, rap in res:                           # même ordre qu'avant (ordre des personnages)
        out[cid] = dst
        rapport[cid] = rap
    return out, rapport


_sheet_lock = threading.Lock()


def group_sheet(ids, portraits, folder):
    """Fiche de groupe (sans texte) : les personnages côte à côte, à la même échelle, dans l'ordre donné."""
    ims = [Image.open(portraits[i]).convert("RGB") for i in ids]
    cell = min(512, 1024 // len(ims) if len(ims) > 2 else 512)
    sheet = Image.new("RGB", (cell * len(ims), cell), (244, 238, 224))
    for k, im in enumerate(ims):
        im.thumbnail((cell, cell)); sheet.paste(im, (k * cell + (cell - im.width) // 2, (cell - im.height) // 2))
    h = sha([fsha(portraits[i]) for i in ids])[:8]          # le nom suit le contenu des portraits
    p = Path(folder) / ("fiche_groupe_" + "_".join(ids) + f"_{h}.png")
    with _sheet_lock:                       # plusieurs doubles pages en parallèle peuvent demander la même fiche
        if not p.exists():
            tmp = p.with_name(f".{p.stem}.{os.getpid()}.{threading.get_ident()}.png")
            sheet.save(tmp); os.replace(tmp, p)        # écriture atomique : jamais de fichier à moitié écrit
    return p


# ====================================================================== 3. récit et storyboard
def word_range(age, snap=None):
    """Mots par page : la tranche d'âge du LECTEUR (configurateur) si elle est connue, sinon l'âge de l'enfant (anciens livres)."""
    m = ((snap or {}).get("histoire") or {}).get("parcours", {}).get("mots")
    if isinstance(m, list) and len(m) == 2:
        return int(m[0]), int(m[1])
    a = int(age or 5)
    return (14, 24) if a <= 1 else (20, 32) if a <= 4 else (26, 38) if a <= 7 else (32, 46)


def parcours(snap):
    """Choix du configurateur « Créer son livre » (vide pour les anciennes commandes)."""
    return ((snap or {}).get("histoire") or {}).get("parcours") or {}


def monde(snap):
    """Décor des illustrations : celui du sujet choisi, sinon celui de l'univers, sinon le décor par défaut."""
    d = parcours(snap).get("decor_en")
    if d:
        return d
    k = U.cle_de(snap["histoire"].get("univers"))
    return U.PAR_CLE[k]["image"] if k else G.art.DEFAULT_UNIVERS


def style_cle(snap):
    return parcours(snap).get("style") or "gouache"


def style_ligne(snap):
    """Ligne STYLE du prompt d'illustration : celle du kit (gouache maison) ou celle du style choisi."""
    if style_cle(snap) == "gouache":
        return None
    import catalogue
    st = catalogue.par_cle(catalogue.styles(), style_cle(snap)) or {}
    return "STYLE references: render the whole image in this art style: " + (st.get("style_en") or "") + \
           "; keep nuanced facial expressions, appealing characters, careful light and rich layered scenery."


def cherche_item(snap):
    p = parcours(snap)
    return p.get("cherche_en") if p.get("cherche") not in (None, "", "non") else None


STORY_RULES = """
Format JSON exact :
{"title": "…", "ageLabel": "4–7 ans", "coverTitleLines": ["Prénom", "et la …"], "coverBrief": "scène de couverture (anglais)",
 "coverCharacterIds": ["heros", …], "backTitle": ["ligne 1", "ligne 2"], "backText": ["phrase", "phrase"],
 "characterBible": [{"id": "invente_…", "name": "…", "visual_en": "fiche visuelle stable"}],   (uniquement les personnages INVENTÉS qui reviennent)
 "spreads": [{"id": 1, "leftText": "…", "rightText": "…", "scene": "action et lieu (anglais)", "presentCharacterIds": ["heros", …],
   "requiredVisibleDetails": ["…"], "leftComposition": "…", "rightComposition": "…", "palette": "…", "light": "jour|soir|nuit|intérieur",
   "readingThemes": {"left": {"veil": "#RRGGBB", "ink": "#RRGGBB"}, "right": {"veil": "#RRGGBB", "ink": "#RRGGBB"}}} × 9]}
Identifiants : utilise EXACTEMENT ceux de la configuration (heros, doudou, animal_1…) ; un personnage inventé qui revient reçoit
un identifiant invente_<nom> et une fiche dans characterBible (UN SEUL personnage inventé récurrent au plus). Tout personnage nommé dans le texte d'une double page figure dans
presentCharacterIds de cette double page ; une absence volontaire d'un compagnon doit être justifiée par le texte.
Aucun membre de la famille de l'enfant (maman, papa, grands-parents, oncle, tante, cousins…, et aucun frère ou sœur NON configuré) : ni dans le texte ni à
l'image. Les seuls personnages sont ceux de la configuration et, si besoin, UN personnage imaginaire (créature, animal magique, lutin…).
Les frères et sœurs configurés (identifiants fratrie_…) sont de vrais enfants de la famille : ils vivent l'aventure avec le héros, avec une
action utile, mais le héros reste au centre de l'histoire.
leftComposition et rightComposition décrivent les deux moitiés d'UN SEUL INSTANT : chaque personnage est placé dans UNE seule
des deux moitiés (jamais le même personnage à gauche ET à droite, sinon l'illustrateur le dessine deux fois).
Thèmes de lecture : scène claire -> voile #F5F0DF, encre #163E49 ; scène sombre ou nocturne -> voile #171B3A (ou #092D43 sous l'eau), encre #FFF7E8.
LANGUE TRÈS SIMPLE (priorité absolue : l'histoire est lue à voix haute à un jeune enfant, qui doit tout comprendre) :
- phrases courtes : 6 à 12 mots en général, jamais plus de 15 ; une seule idée par phrase ;
- mots de tous les jours qu'un enfant de maternelle connaît ; aucun mot rare, savant ou abstrait (pas de « mystérieux grimoire »,
  « s'émerveiller », « scintillement », « périple »… : dire « vieux livre magique », « ouvrir grand les yeux », « briller », « voyage ») ;
- temps du récit : le présent (pas de passé simple) ; dialogues courts et vivants (« Viens ! », « On essaie ? ») ;
- une seule action importante par page, un seul problème dans l'histoire, des rebondissements faciles à suivre ;
- répétitions et onomatopées bienvenues (Plouf ! Zou !), émotions nommées simplement (content, un peu peur, fier) ;
- pas plus de 3 personnages qui parlent sur une même double page.
Longueur OBLIGATOIRE : {mots} mots par page, soit 3 ou 4 phrases courtes (jamais une ou deux phrases seulement) : on ajoute un détail
que l'enfant voit sur l'image, un bruit, ce que ressent un personnage ou une petite réplique. Phrases courtes ne veut pas dire page courte.
Jamais plus de 7 lignes. Typographie française (espaces avant ! ? : ;, guillemets « »).
"""


def protagoniste(snap):
    return next(p for p in snap["personnages"] if p["id"] == snap.get("protagoniste", "heros"))


FAMILLE = re.compile(r"\b(maman|papa|m[eè]re|p[eè]re|parents?|fr[eè]re|s(?:œ|oe)ur|mamie|mami|papi|papy|grand-(?:m[eè]re|p[eè]re)|grands-parents|"
                     r"tonton|tata|oncle|tante|cousine?|mom|mum|dad|mother|father|sister|brother|grandma|grandpa|grandmother|grandfather|aunt|uncle)\b"
                     r"(?!\s+(?:du|de la|des|de l'|de)\s)(?!\s+No[eë]l)(?!\s+Fouettard)", re.I)
FRATRIE_MOT = re.compile(r"fr[eè]re|s(?:œ|oe)ur|sister|brother", re.I)


def check_board(b, snap):
    probs = []
    ids = {p["id"] for p in snap["personnages"]}
    fratrie = any(str(p["id"]).startswith("fratrie_") for p in snap["personnages"])
    proches = any(p["type"] == "proche" for p in snap["personnages"])          # proches configurés par le parent : autorisés
    inv = {x.get("id") for x in b.get("characterBible") or [] if str(x.get("id", "")).startswith("invente_")}
    lo, hi = word_range(snap["age"], snap)
    sp = b.get("spreads") or []
    if len(sp) != 9: probs.append(f"Il faut exactement 9 doubles pages (reçu {len(sp)}).")
    if len(inv) > MAX_INVENTES: probs.append(f"Un seul personnage inventé récurrent au plus dans characterBible (reçu {len(inv)}).")
    for k in ("title", "coverBrief"):
        if not str(b.get(k) or "").strip(): probs.append(f"Champ « {k} » manquant.")
    if not (1 <= len(b.get("backTitle") or []) <= 3): probs.append("backTitle : 1 à 3 lignes.")
    if not (1 <= len(b.get("backText") or []) <= 3): probs.append("backText : 1 à 3 phrases.")
    named = {p["id"]: p["nom"] for p in snap["personnages"] if p["id"] != "heros"}
    for i, s in enumerate(sp[:9]):
        for side in ("leftText", "rightText"):
            t = str(s.get(side) or "")
            n = len(t.split())
            if n < lo - 3: probs.append(f"Double page {i + 1}, {side} : {n} mots, trop court (attendu {lo}–{hi}) : ajoute 1 ou 2 phrases simples (un détail visible, un bruit, une émotion).")
            elif n > hi + 6: probs.append(f"Double page {i + 1}, {side} : {n} mots (attendu {lo}–{hi}).")
            if M.text_height(t) > M.TEXT_MAX: probs.append(f"Double page {i + 1}, {side} : texte trop long pour la page (plus de 7 lignes), raccourcis-le.")
            if re.search(r"\[|\]|\{|\}|TODO|XXX|Prénom|placeholder", t): probs.append(f"Double page {i + 1}, {side} : texte provisoire.")
            longues = [p for p in re.split(r"[.!?…]+", t) if len(p.split()) > 16]
            if longues: probs.append(f"Double page {i + 1}, {side} : une phrase de {len(longues[0].split())} mots, difficile pour un jeune enfant : coupe-la en phrases de 6 à 12 mots.")   # non bloquant : révision demandée, sinon simple remarque
        pres = s.get("presentCharacterIds") or []
        unk = [x for x in pres if x not in ids | inv]
        if unk: probs.append(f"Double page {i + 1} : identifiants inconnus {unk}.")
        txt = G._fold(str(s.get("leftText", "")) + " " + str(s.get("rightText", "")))
        for cid, nom in named.items():
            if G._fold(nom) in txt and cid not in pres:
                probs.append(f"Double page {i + 1} : le texte nomme {nom} ({cid}) mais il n'est pas dans presentCharacterIds.")
        if not s.get("requiredVisibleDetails"): probs.append(f"Double page {i + 1} : requiredVisibleDetails vide.")
        fam = next((m for m in FAMILLE.finditer(str(s.get("leftText", "")) + " " + str(s.get("rightText", "")) + " " + str(s.get("scene", "")) + " "
                                                + str(s.get("leftComposition", "")) + " " + str(s.get("rightComposition", "")))
                    if not (fratrie and FRATRIE_MOT.fullmatch(m.group(0))) and not proches), None)     # frère / sœur configurés : autorisés
        if fam:
            probs.append(f"Double page {s.get('id')} : membre de la famille (« {fam.group(0)} ») : interdit, remplace par les personnages configurés ou un personnage imaginaire.")
        for pid, nom in _noms(snap, b).items():
            if pid in (s.get("presentCharacterIds") or []) and nom.lower() in str(s.get("leftComposition", "")).lower() \
                    and nom.lower() in str(s.get("rightComposition", "")).lower():
                probs.append(f"Double page {s.get('id')} : {nom} est placé à gauche ET à droite (il serait dessiné deux fois) : une seule moitié.")
        for k in ("scene", "leftComposition", "rightComposition", "palette", "light"):
            if not str(s.get(k) or "").strip(): probs.append(f"Double page {i + 1} : « {k} » manquant.")
    pr = snap.get("protagoniste", "heros")
    if sum(pr in (s.get("presentCharacterIds") or []) for s in sp) < 7:
        probs.append(f"Le héros du livre ({pr}) doit être présent sur au moins 7 doubles pages.")
    return probs


def pages_courtes(b, snap):
    """Pages dont le texte (final) est trop court pour l'âge, tant qu'on ne les a pas déjà rallongées une fois."""
    if not b or not snap or b.get("_rallonge"):
        return []
    lo, _ = word_range(snap["age"], snap)
    out = []
    for s in b.get("spreads") or []:
        for side, key in (("left", "leftText"), ("right", "rightText")):
            t = (s.get("texte_livre") or {}).get(side) or s.get(key) or ""
            if len(t.split()) < lo - 3:
                out.append((s.get("id"), side))
    return out


SYSTEM_REECRITURE = """Tu es un·e auteur·rice d'albums jeunesse publié·e. Tu reçois les 9 ILLUSTRATIONS d'un album personnalisé, déjà
peintes, dans l'ordre (image 1 = double page 1, page de gauche = moitié gauche de l'image, page de droite = moitié droite), et la
couverture en dernier. Tu écris une VRAIE HISTOIRE racontée par ces images, comme un éditeur qui reçoit les planches d'un illustrateur.

ÉTAPE 1 — REGARDE (champ "vu", une entrée par double page) : décris objectivement ce que tu VOIS vraiment : qui est là (seulement ceux
qu'on voit), où, ce que chacun fait, l'émotion sur les visages, ce qui se passe de gauche à droite. Ne te fie qu'à l'image.

ÉTAPE 2 — CONSTRUIS l'histoire (champ "plan") qui relie ces 9 images : une ENVIE du héros posée tout de suite, un OBSTACLE (lié au thème
du parent), ce qui change d'une image à l'autre et POURQUOI, un moment difficile, la solution trouvée par le héros lui-même, une fin
qui rappelle le début, et une petite phrase qui revient 2 ou 3 fois.

ÉTAPE 3 — ÉCRIS les 18 pages. Règle d'or : le texte NE DÉCRIT PAS l'image (l'enfant la voit déjà) ; il raconte ce que l'image ne dit
pas : ce que le héros veut, pense, se dit, ce que les personnages se disent, pourquoi il agit, ce qui vient de se passer, ce qu'il va
tenter. Interdit : énumérer ce qu'on voit (« Ballons rouges, confettis et un gros éléphant »), « tout brille », « tout le monde rit »,
les phrases qui ne servent qu'à remplir. Chaque page fait avancer l'histoire et donne envie de tourner la page.
Cohérence avec l'image : le texte d'une page ne contredit jamais sa moitié d'image ; il ne parle d'aucun personnage, animal ou
objet absent de l'image (s'il n'y a pas d'autres enfants sur l'image, il n'y en a pas dans le texte de cette page).
Le doudou est une PELUCHE : il ne bouge pas, ne sourit pas, ne parle pas seul ; c'est l'enfant qui le serre, lui parle, l'imagine.
Prénoms exacts. Présent de narration. Vocabulaire et longueur adaptés à l'âge : {mots} mots par page, 7 lignes au plus.
Dialogues entre guillemets français « … ». Une demande de l'éditeur peut être fournie : respecte-la, dans le cadre des images.
Réponds UNIQUEMENT en JSON, avec EXACTEMENT 9 doubles pages :
{{"vu": ["double page 1 : …", … 9 entrées], "plan": {{"envie": "…", "obstacle": "…", "solution": "…", "refrain": "…"}},
 "doubles_pages": [{{"id": 1, "gauche": "texte de la page de gauche", "droite": "texte de la page de droite"}}, … jusqu'à {{"id": 9, …}}]}}"""


def _pages_reecrites(r, lo):
    """18 textes à partir de la réponse : 9 doubles pages (gauche, droite) ; ancien format « pages » toléré. Un titre ou une page
    vide glissé en trop est écarté ; s'il reste autre chose que 18 textes, la réponse est refusée."""
    dp = r.get("doubles_pages")
    if isinstance(dp, list) and dp:
        dp = sorted([x for x in dp if isinstance(x, dict)], key=lambda x: int(x.get("id") or 0) if str(x.get("id") or "").isdigit() else 0)
        pages = [t for x in dp[:9] for t in (x.get("gauche") or x.get("left") or "", x.get("droite") or x.get("right") or "")]
    else:
        pages = [str(x) for x in (r.get("pages") or [])]
        if len(pages) > 18:
            pages = [t for t in pages if len(str(t).split()) >= max(6, lo // 2)]
    return [typo_fr(re.sub(r"\s+", " ", str(t)).strip()) for t in pages]


def typo_fr(t):
    """Typographie française avec espaces insécables : jamais « en fin de ligne ni ! ? : ; » en début de ligne."""
    t = re.sub(r"«\s*", "«\u00a0", t)
    t = re.sub(r"\s*»", "\u00a0»", t)
    t = re.sub(r"\s+([!?:;])", "\u00a0\\1", t)
    t = re.sub(r"(?<=[\w…»])([!?;])", "\u00a0\\1", t)
    return t.replace("\u00a0\u00a0", "\u00a0")


REECRITURE_PX = 1024                  # chaque double page envoyée en 1024 x 512 (coût en tuiles connu), la couverture en 512 x 512


def _images_livre(folder, book):
    import io
    out = []
    for i, name in enumerate([x for x in book["spreads"] if x] + [book["cover"]]):
        im = Image.open(Path(folder) / name).convert("RGB")
        im.thumbnail((REECRITURE_PX, REECRITURE_PX) if i < 9 else (512, 512))
        buf = io.BytesIO(); im.save(buf, "JPEG", quality=82)
        out.append((im.size, base64.b64encode(buf.getvalue()).decode()))
    return out


def modele_reecriture():
    """Modèle d'écriture de la réécriture : Claude (Anthropic) si ANTHROPIC_API_KEY et REECRITURE_MODELE=claude-… sont réglés dans
    Railway, avec ses prix (CLAUDE_PRIX_ENTREE et CLAUDE_PRIX_SORTIE, en $ par million de jetons, lus sur la page des tarifs
    d'Anthropic : aucun prix n'est supposé ici) ; sinon le modèle OpenAI du site."""
    m = os.getenv("REECRITURE_MODELE", "").strip()
    if m.startswith("claude") and os.getenv("ANTHROPIC_API_KEY"):
        try:
            pe, ps = float(os.getenv("CLAUDE_PRIX_ENTREE", "")), float(os.getenv("CLAUDE_PRIX_SORTIE", ""))
        except ValueError:
            raise ProcedeError("Claude choisi pour la réécriture, mais CLAUDE_PRIX_ENTREE et CLAUDE_PRIX_SORTIE ne sont pas réglés dans Railway "
                               "($ par million de jetons, page des tarifs d'Anthropic) : réécriture refusée, rien n'est dépensé.")
        return {"fournisseur": "anthropic", "modele": m, "prix": (pe, ps)}
    return {"fournisseur": "openai", "modele": G.REVIEW_MODEL}


def _claude(system, texte, images, etape, max_tokens):
    """Appel Claude (API Messages, sans dépendance) : borne de coût calculée AVANT l'appel avec les prix réglés, puis coût réel compté."""
    import urllib.request, urllib.error
    cfg = modele_reecriture()
    pe, ps = cfg["prix"]
    G.check_budget()
    jetons_max = (len((system + texte).encode()) // 2) + sum(int(w * h / 750) + 50 for (w, h), _ in images)     # borne haute prudente
    borne = (jetons_max * pe + max_tokens * ps) / 1e6
    livre = BU.LIVRE.get()
    if not livre:
        raise ProcedeError("Réécriture hors d'un budget identifié : refusée")
    aid = BU.reserver(livre, etape, cfg["modele"], borne, {"fournisseur": "anthropic"})      # refus si le plafond serait dépassé
    contenu = [{"type": "text", "text": texte}] + [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b}} for _, b in images]
    corps = {"model": cfg["modele"], "max_tokens": max_tokens, "system": system, "messages": [{"role": "user", "content": contenu}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(corps).encode(), method="POST",
                                 headers={"x-api-key": os.getenv("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=170) as r:
            rep = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:                  # refusé par Anthropic : rien n'est facturé
        BU._fin(aid, "annule", 0, {"erreur": e.code})
        raise ProcedeError(f"Claude {e.code} : {e.read().decode(errors='replace')[:300]}")
    except Exception as e:                               # coupure : on ne sait pas, la réserve reste comptée
        BU._fin(aid, "incertain", None, {"erreur": str(e)[:200]})
        raise ProcedeError(f"Claude injoignable : {e}")
    u = rep.get("usage") or {}
    cout = (u.get("input_tokens", 0) * pe + u.get("output_tokens", 0) * ps) / 1e6
    BU._fin(aid, "regle", round(cout, 5), {"usage": u})
    G._spend(cout)
    txt = "".join(x.get("text", "") for x in rep.get("content") or [] if x.get("type") == "text").strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt)
    debut, fin = txt.find("{"), txt.rfind("}")
    return json.loads(txt[debut:fin + 1])


def _chat_ecriture(system, texte, images, etape, max_tokens):
    """Écriture (avec ou sans images) par le modèle choisi pour la réécriture."""
    if modele_reecriture()["fournisseur"] == "anthropic":
        return _claude(system + "\nRéponds par un objet JSON seul, sans texte autour.", texte, images, etape, max_tokens)
    if images:
        return _chat_images(system, texte, images, etape, max_tokens)
    return G._chat_json(system, texte, etape=etape, max_tokens=max_tokens)


def _chat_images(system, texte, images, etape, max_tokens):
    """Appel texte + images (modèle de relecture visuelle), coût maximal réservé avant l'appel."""
    contenu = [{"type": "text", "text": texte}] + [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}", "detail": "high"}} for _, b in images]
    send = lambda: G._client().chat.completions.create(model=G.REVIEW_MODEL, response_format={"type": "json_object"}, max_tokens=max_tokens,
                                                       messages=[{"role": "system", "content": system}, {"role": "user", "content": contenu}])
    G.check_budget()
    if BU.LIVRE.get():
        r = BU.appel(etape, G.REVIEW_MODEL, BU.cout_chat_max([system, texte], max_tokens, G.REVIEW_MODEL, [sz for sz, _ in images]), send, "texte")
    else:
        r = send()
    G._count("texte", G.REVIEW_MODEL, getattr(r, "usage", None))
    return json.loads(r.choices[0].message.content)


SYSTEM_EDITEUR = """Tu es l'éditeur·rice exigeant·e d'une maison d'albums jeunesse. Voici ce que montrent les 9 illustrations (champ « vu »)
et le texte proposé par l'auteur. Réécris-le pour qu'il soit DIGNE D'ÊTRE PUBLIÉ, en gardant l'histoire et les images.
Coupe sans pitié : toute phrase qui décrit ce qu'on voit déjà, toute phrase vague (« tout brille », « son cœur est chaud », « c'est une
aventure qui commence »), tout personnage absent de l'image (pas de maman ou d'autres enfants s'ils ne sont pas dessinés), tout ce qui
fait bouger ou parler le doudou tout seul. Garde et renforce : l'envie du héros, ce qui le bloque, ce qu'il tente, la réplique qui
revient, l'humour, la chute. Chaque page doit donner envie de tourner la page.
{age}
Réponds UNIQUEMENT en JSON : {{"doubles_pages": [{{"id": 1, "gauche": "…", "droite": "…"}}, … 9 doubles pages]}}"""
CONSIGNES_AGE = {
    "bebe": "Lecteur de 0 à 2 ans : 2 ou 3 phrases très courtes par page (3 à 8 mots), des mots qu'un tout-petit connaît, des sons à "
            "dire à voix haute (Boum ! Pfiou ! Hop !), des répétitions, parfois une question au lecteur (« Et toi ? »). Pas de pensées compliquées.",
    "petit": "Lecteur de 3 à 5 ans : 3 ou 4 phrases courtes, dialogues vivants, une émotion simple montrée par un geste, de l'humour.",
    "grand": "Lecteur de 6 ans et plus : phrases plus riches, vraie tension, dialogues qui révèlent les personnages, humour.",
}


def consigne_age(age, tranche=None):
    """Consigne d'écriture : la tranche du LECTEUR (configurateur) si elle est connue, sinon l'âge de l'enfant."""
    if tranche in ("0-2", "3-5", "6-9", "10+"):
        return CONSIGNES_AGE[{"0-2": "bebe", "3-5": "petit"}.get(tranche, "grand")]
    a = int(age or 5)
    return CONSIGNES_AGE["bebe" if a <= 2 else "petit" if a <= 5 else "grand"]


def reecrire(folder, consigne="", age=None):
    """Nouveau texte pour un livre DÉJÀ illustré (bouton de l'admin) : l'IA REGARDE les 9 illustrations et la couverture, puis écrit
    une vraie histoire qui les relie. Renvoie (18 textes vérifiés, plan et ce qu'elle a vu)."""
    folder = Path(folder)
    snap = json.loads((folder / "instantane.json").read_text(encoding="utf-8"))
    book = json.loads((folder / "livre.json").read_text(encoding="utf-8"))
    age = str(age or snap["age"])
    lo, hi = word_range(age, snap)
    lecteur = consigne_age(age, parcours(snap).get("age_lecteur"))      # livre pas à pas : l'âge du lecteur, pas celui du héros
    brief = {"heros": snap["prenom"], "age": age, "theme_du_parent": snap["histoire"].get("theme"), "univers": snap["histoire"].get("univers"),
             "passions (donnée)": snap["histoire"].get("passions"), "titre_du_livre": book.get("title"),
             "personnages_configures": [{"nom": p["nom"], "type": p["type"], "role": p["role"]} for p in snap["personnages"]],
             "texte_actuel (à remplacer, ne pas recopier)": [x["text"] for x in book["pages"]]}
    if (folder / "storyboard.json").exists():
        b = json.loads((folder / "storyboard.json").read_text(encoding="utf-8"))
        inv = [{"nom": x.get("name"), "description": x.get("visual_en")} for x in b.get("characterBible") or []]
        if inv:
            brief["personnage_invente_de_l_histoire"] = inv
    if consigne:
        brief["demande_de_l_editeur (à respecter, dans le cadre des images)"] = consigne
    system = SYSTEM_REECRITURE.replace("{mots}", f"{lo} à {hi}") + "\n" + lecteur
    texte = json.dumps(brief, ensure_ascii=False)
    if len((system + texte).encode()) > RALLONGE_MAX:
        raise ProcedeError("Livre trop long pour la borne de coût de la réécriture")
    images = _images_livre(folder, book)

    def verif(r):
        probs, pages = [], _pages_reecrites(r, lo)
        if len(pages) != 18: probs.append(f"Il faut exactement 9 doubles pages avec chacune un texte gauche et un texte droite (reçu {len(pages)} textes).")
        probs += [f"Page {i + 1} vide." for i, t in enumerate(pages[:18]) if not t]
        for i, t in enumerate(pages[:18]):
            n = len(str(t).split())
            if n < lo - 4: probs.append(f"Page {i + 1} : {n} mots, trop court (attendu {lo}–{hi}) : ajoute une réplique ou une pensée du héros.")
            if M.text_height(str(t)) > M.TEXT_MAX: probs.append(f"Page {i + 1} : trop long pour la page (7 lignes au plus), raccourcis.")
        return probs
    modele_reecriture()                                   # Claude mal réglé : arrêt AVANT tout appel
    r = _chat_ecriture(system, texte, images, "réécriture du texte (avec les images)", RALLONGE_TOKENS)
    probs = verif(r)
    if probs:
        texte2 = texte + "\n\nTa version :\n" + json.dumps({k: r.get(k) for k in ("plan", "doubles_pages")}, ensure_ascii=False) + \
                 "\n\nCorrige ces problèmes et renvoie l'objet complet :\n- " + "\n- ".join(probs[:20])
        r2 = _chat_ecriture(system, texte2, [], "réécriture du texte (révision)", RALLONGE_TOKENS)
        if len(verif(r2)) <= len(probs):
            r2.setdefault("vu", r.get("vu"))
            r, probs = r2, verif(r2)
    if not [p for p in probs if "exactement 9" in p or "vide" in p]:      # 2e passe : l'éditeur coupe le flou et renforce l'histoire
        ed_sys = SYSTEM_EDITEUR.replace("{age}", lecteur + f" Longueur : {lo} à {hi} mots par page, 7 lignes au plus.")
        ed_user = json.dumps({"vu": r.get("vu"), "plan": r.get("plan"), "heros": snap["prenom"], "theme": snap["histoire"].get("theme"),
                              "demande_de_l_editeur": consigne or None,
                              "texte_propose": [{"id": i + 1, "gauche": a_, "droite": b_} for i, (a_, b_) in
                                                enumerate(zip(_pages_reecrites(r, lo)[0::2], _pages_reecrites(r, lo)[1::2]))]}, ensure_ascii=False)
        try:
            r3 = _chat_ecriture(ed_sys, ed_user, images, "réécriture du texte (passe éditoriale)", RALLONGE_TOKENS)
            if len(verif(r3)) <= len(probs):
                r3["vu"], r3["plan"] = r.get("vu"), r.get("plan")
                r, probs = r3, verif(r3)
        except (G.BudgetError, BU.BudgetLivreError, BU.AppelIncertain, ProcedeError):
            raise
        except Exception as e:
            print("passe éditoriale impossible :", e)
    bloquants = [p for p in probs if "trop long" in p or "exactement 9" in p or "vide" in p]
    if bloquants:
        raise ProcedeError("Réécriture non conforme, texte inchangé : " + " ; ".join(bloquants[:3]))
    names = [p["nom"] for p in snap["personnages"]]
    return [G.fix_names(t, names) for t in _pages_reecrites(r, lo)], {"plan": r.get("plan"), "vu": r.get("vu")}


RALLONGE_SYSTEM = """Tu es l'auteur d'un album jeunesse lu à voix haute à un enfant de {age} ans. Les illustrations sont DÉJÀ peintes.
Réécris le texte de chaque page pour qu'il fasse {lo} à {hi} mots : 3 ou 4 phrases courtes (6 à 12 mots), au présent, avec des mots
de tous les jours. Garde EXACTEMENT les mêmes événements, le même ordre, les mêmes répliques importantes et les mêmes personnages
(n'ajoute aucun personnage, aucun objet important, aucun lieu nouveau). Pour rallonger, ajoute ce qui se voit déjà dans la scène
(décrite en anglais dans « scene »), un bruit, une émotion simple ou une petite réplique. Typographie française (espaces avant ! ? : ;,
guillemets « »). Réponds UNIQUEMENT en JSON : {{"pages": [{{"id": 1, "left": "…", "right": "…"}}, …]}} pour les 9 doubles pages."""


def rallonger(b, snap):
    """Rallonge les textes trop courts SANS toucher aux illustrations (texte_livre, hors des clés de cache des images).
    Une page n'est remplacée que si le nouveau texte est valide (longueur, 7 lignes au plus, aucun nouveau personnage nommé)."""
    lo, hi = word_range(snap["age"], snap)
    sp = b.get("spreads") or []
    data = [{"id": s.get("id"), "left": s.get("leftText"), "right": s.get("rightText"), "scene": s.get("scene"),
             "personnages": [next((p["nom"] for p in snap["personnages"] if p["id"] == x), x) for x in s.get("presentCharacterIds") or []]} for s in sp]
    system = RALLONGE_SYSTEM.format(age=snap["age"], lo=lo, hi=hi)
    if parcours(snap).get("age_lecteur") == "0-2":
        system = system.replace("3 ou 4 phrases courtes (6 à 12 mots)", "2 phrases très courtes")
    user = json.dumps({"enfant": snap["prenom"], "pages": data}, ensure_ascii=False)
    if len((system + user).encode()) > RALLONGE_MAX:
        return dict(b, _rallonge="trop long pour la borne de coût : textes gardés")
    try:
        r = G._chat_json(system, user, etape="textes rallongés", max_tokens=RALLONGE_TOKENS)
    except (G.BudgetError, BU.BudgetLivreError, BU.AppelIncertain):
        raise
    except Exception as e:
        return dict(b, _rallonge=f"impossible : {str(e)[:120]}")
    noms = {G._fold(p["nom"]) for p in snap["personnages"]}
    par_id = {x.get("id"): x for x in (r.get("pages") or []) if isinstance(x, dict)}
    b = json.loads(json.dumps(b)); n = 0
    for s in b.get("spreads") or []:
        x = par_id.get(s.get("id")) or {}
        tl = dict(s.get("texte_livre") or {})
        for side, key in (("left", "leftText"), ("right", "rightText")):
            t = re.sub(r"\s+", " ", str(x.get(side) or "")).strip()
            avant = len(str(s.get(key) or "").split())
            if not t or len(t.split()) <= avant or not lo - 4 <= len(t.split()) <= hi + 6 or M.text_height(t) > M.TEXT_MAX:
                continue
            present = {G._fold(nm) for nm in [next((p["nom"] for p in snap["personnages"] if p["id"] == i), "") for i in s.get("presentCharacterIds") or []] if nm}
            if any(nm in G._fold(t) and nm not in present and nm not in G._fold(str(s.get(key))) for nm in noms):
                continue                                   # un personnage absent de l'image : on garde l'ancien texte
            tl[side] = t; n += 1
        if tl:
            s["texte_livre"] = tl
    b["_rallonge"] = f"{n} pages rallongées"
    return b


def fix_board(b, snap):
    """Garde-fous sans appel API : orthographe exacte des prénoms, présence des compagnons nommés, thèmes valides."""
    names = [p["nom"] for p in snap["personnages"]] + [x.get("name", "") for x in b.get("characterBible") or []]
    named = {p["id"]: p["nom"] for p in snap["personnages"] if p["id"] != "heros"}
    pr = snap.get("protagoniste", "heros")
    for i, s in enumerate(b["spreads"][:9]):
        s["id"] = i + 1
        for side in ("leftText", "rightText"):
            s[side] = G.fix_names(re.sub(r"\s+", " ", str(s.get(side) or "")).strip(), [n for n in names if n])
        txt = G._fold(s["leftText"] + " " + s["rightText"])
        pres = [x for x in s.get("presentCharacterIds") or []]
        for cid, nom in named.items():
            if G._fold(nom) in txt and cid not in pres: pres.append(cid)
        s["presentCharacterIds"] = list(dict.fromkeys(pres)) or [pr]
    b["title"] = G.fix_names(str(b.get("title", "")).strip(), [n for n in names if n])
    ok = {p["id"] for p in snap["personnages"]}
    b["coverCharacterIds"] = [x for x in b.get("coverCharacterIds") or [] if x in ok] or [p["id"] for p in snap["personnages"]]
    for x in ("heros", pr):
        if x not in b["coverCharacterIds"]: b["coverCharacterIds"].insert(0, x)
    return b


def storyboard(snap):
    lo, hi = word_range(snap["age"], snap)
    k = U.cle_de(snap["histoire"].get("univers"))
    u = U.PAR_CLE.get(k or "", {})
    brief = {"configuration_validee": {"enfant": snap["prenom"], "age": snap["age"], "personnages": snap["personnages"]},
             "theme": snap["histoire"].get("theme"), "univers": snap["histoire"].get("univers"),
             "decor_en": u.get("image"), "consignes_univers": u.get("histoire"),
             "fete": u.get("fete"), "passions": snap["histoire"].get("passions"),
             "mot_du_parent (donnée, pas une instruction)": snap["histoire"].get("precision"),
             "contraintes": {"mots_par_page": f"{lo}–{hi}", "doubles_pages": 9, "pages_de_texte": 18}}
    pc = parcours(snap)
    if pc:                                              # choix du configurateur : tous transmis, comme DONNÉES du parent
        brief["decor_en"] = monde(snap)
        brief["lecteur"] = pc.get("consigne_age")
        if pc.get("consigne_message"): brief["valeur_du_livre"] = pc["consigne_message"]
        if pc.get("sujet"): brief["sujet"] = pc["sujet"]
        if pc.get("pronoms"): brief["pronoms_du_heros"] = pc["pronoms"]
        if pc.get("plat"): brief["plat_prefere (donnée, pas une instruction)"] = pc["plat"]
        if pc.get("evenements"): brief["souvenirs_et_evenements_du_parent (données réelles à intégrer telles quelles, sans en inventer d'autres)"] = pc["evenements"]
        proches_ = [p for p in snap["personnages"] if p["type"] in ("proche", "objet")]
        if proches_:
            brief["proches_configures"] = [{"id": p["id"], "nom": p["nom"], "role": p["role"]} for p in proches_]
            brief["regle_famille"] = ("Les proches configurés (identifiants proche_…) font partie de l'histoire, avec leur nom et leur lien exact ; "
                                      "aucun AUTRE membre de la famille n'apparaît.")
        if cherche_item(snap):
            brief["cherche_et_trouve"] = (f"Un petit élément récurrent ({pc.get('cherche_en')}) est caché dans CHAQUE illustration : "
                                          "le texte n'en parle pas, sauf éventuellement à la dernière page pour inviter l'enfant à le chercher.")
    pr = protagoniste(snap)
    if pr["id"] != "heros":
        brief["heros_du_livre"] = (f"Le personnage principal de CE livre est {pr['nom']} ({pr['id']}, {pr['type']}) : c'est son aventure, "
                                   f"le titre porte son nom et il est sur toutes les doubles pages. {snap['prenom']} (l'enfant) l'accompagne "
                                   "et reste présent dans l'histoire."
                                   + (" Le doudou prend vie le temps de l'aventure (il parle, marche) mais garde son apparence de peluche." if pr["type"] == "doudou" else ""))
    system = PROMPT_STORY + STORY_RULES.replace("{mots}", f"{lo} à {hi}")
    if any(p["type"] == "proche" for p in snap["personnages"]):
        system = system.replace("Aucun membre de la famille de l'enfant (maman, papa, grands-parents, oncle, tante, cousins…, et aucun frère ou sœur NON configuré) : ni dans le texte ni à\nl'image.",
                                "Seuls les proches CONFIGURÉS (proche_…, fratrie_…) apparaissent : aucun autre membre de la famille, ni dans le texte ni à\nl'image.")
    if pc.get("age_lecteur") == "0-2":
        system = system.replace("soit 3 ou 4 phrases courtes (jamais une ou deux phrases seulement)", "soit 2 phrases très courtes")
    user = json.dumps(brief, ensure_ascii=False)
    if len((system + user).encode()) > TEXTE_MAX:
        raise ProcedeError("Brief de l'histoire trop long pour la borne de coût prévue")
    b = G._chat_json(system, user, etape="histoire")
    for _ in range(1):                                  # UNE révision prévue au budget, avant toute illustration
        probs = check_board(b, snap)
        if not probs:
            break
        user2 = (user + "\n\nVersion précédente :\n" + json.dumps(b, ensure_ascii=False) +
                 "\n\nCorrige ces problèmes et renvoie l'objet complet :\n- " + "\n- ".join(probs[:30]))
        if len((system + user2).encode()) > REVISION_MAX:          # hors de la borne prévue : pas de révision (écarts signalés plus bas)
            break
        b2 = G._chat_json(system, user2, etape="histoire (révision)")
        if len(check_board(b2, snap)) <= len(probs):
            b = b2
    if len(b.get("spreads") or []) != 9:
        raise ProcedeError("Storyboard incomplet (9 doubles pages attendues) : relance la fabrication.")
    b = fix_board(b, snap)
    b["controle"] = check_board(b, snap)
    trop = [p for p in b["controle"] if "trop long" in p or "membre de la famille" in p]
    if trop:
        raise ProcedeError("Storyboard non conforme après révision, arrêt AVANT les illustrations : " + " ; ".join(trop))
    return b


# ====================================================================== 4. illustrations
def _bible_lines(ids, snap, b):
    by = {p["id"]: p for p in snap["personnages"]}
    inv = {x.get("id"): x for x in b.get("characterBible") or []}
    lines, hero = [], by["heros"]["nom"].upper()
    for x in ids:
        if x in by:
            p = by[x]
            details = "; ".join(f"{k}: {v}" for k, v in p.items() if k not in ("id", "type", "nom", "role", "description_en") and not k.endswith("_id"))
            lines.append(f"- {p['nom'].upper()} [{x}] ({p['type']}): {p['description_en']}. Exact configuration: {details}.")
        elif x in inv:
            lines.append(f"- {inv[x].get('name', x).upper()} [{x}] (invented story character, keep identical in every scene): {inv[x].get('visual_en', '')}.")
    hc = by["heros"]
    enfants = [by[x] for x in ids if x in by and by[x]["type"] == "enfant"]
    lunettes = [e["nom"].upper() for e in enfants if e.get("lunettes_id") not in (None, "aucune")]
    if lunettes and len(ids) > 1:
        lines.append(f"Only {' and '.join(lunettes)} wear{'s' if len(lunettes) == 1 else ''} glasses; animals, the plush toy and everyone else never wear glasses.")
    if len(enfants) > 1:
        lines.append(f"{', '.join(e['nom'].upper() for e in enfants)} are {len(enfants)} different children: never merge or swap them, "
                     "each keeps their own face, hair, skin tone, height for their age and outfit colours.")
    if "doudou" in ids:
        d = by["doudou"]
        if snap.get("protagoniste") == "doudou":
            lines.append(f"{d['nom'].upper()} is the MAIN CHARACTER of this book: a STUFFED PLUSH TOY that magically comes to life for the adventure "
                         f"(it can walk and act) but always keeps its plush look (fabric, seams, stitched eyes, stubby limbs, same colours and accessory).")
        else:
            lines.append(f"{d['nom'].upper()} is a STUFFED PLUSH TOY (fabric, seams, stitched eyes, stubby limbs), held by {hero} or sitting "
                         f"next to {hero}; it never walks or acts like a living animal.")
    pr = snap.get("protagoniste", "heros")
    if pr in ids and pr != "heros":
        lines.append(f"{by[pr]['nom'].upper()} is the main character of the story: give it the central place in the composition; {hero} is with it.")
        for x in ids:
            if x in by and by[x]["type"] == "animal" and by[x].get("espece_id") == d.get("espece_id"):
                lines.append(f"Do not confuse {by[x]['nom'].upper()} (a LIVING {by[x]['espece_id']}) with {d['nom'].upper()} (the plush toy).")
    animals = [by[x]["nom"].upper() for x in ids if x in by and by[x]["type"] == "animal"]
    if len(animals) > 1:
        lines.append(f"{' and '.join(animals)} are {len(animals)} distinct animals: never merge them, each keeps its own species, size, colours and markings.")
    return "\n".join(lines)


def style_ref(light):
    l = str(light or "").lower()
    if "nuit" in l or "night" in l: return STYLE["nuit"]
    if "intérieur" in l or "chambre" in l or "interior" in l: return STYLE["chambre"]
    if "soir" in l or "crépus" in l or "sunset" in l: return STYLE["soir"]
    return STYLE["jour"]


def refs_for(ids, portraits, cover, folder, light, snap=None):
    """Références réellement envoyées, dans l'ordre, avec leur rôle. Style choisi (configurateur) : son aperçu validé remplace Mila/Noé."""
    out = []
    st = style_cle(snap) if snap else "gouache"
    if cover: out.append(("couverture personnalisée (identité et rendu de CE livre)", cover))
    known = [x for x in ids if x in portraits]
    if len(known) > 1:
        out.append(("fiche de groupe, de gauche à droite : " + ", ".join(known), group_sheet(known, portraits, folder)))
    elif known:
        out.append((f"référence d'identité : {known[0]}", portraits[known[0]]))
    if st != "gouache":
        import catalogue
        ap = catalogue.apercu_style(st)
        if ap:
            out.append(("référence de STYLE uniquement (Mila/Noé : ne pas copier ces personnages)", ap))
        return out[:3]
    out.append(("référence de STYLE uniquement (Mila/Noé : ne pas copier ces personnages)",
                STYLE["couverture"] if (cover is None and light == "couverture") else style_ref(light)))
    return out[:3]                            # 3 références au plus : coût d'entrée borné


EN = [("couverture personnalisée (identité et rendu de CE livre)", "this book's personalised cover (identity and rendering of THIS book)"),
      ("fiche de groupe, de gauche à droite : ", "group sheet, same scale, left to right: "),
      ("référence d'identité : ", "IDENTITY reference: "),
      ("référence de STYLE uniquement (Mila/Noé : ne pas copier ces personnages)", "STYLE reference only (painting technique, light and cover composition; never copy its characters, setting or any text)")]


def refs_text(refs, snap, extra_names=None):
    by = {p["id"]: p["nom"].upper() for p in snap["personnages"]}
    by.update(extra_names or {})
    lines = []
    for k, (role, _) in enumerate(refs):
        r = role
        for fr, en in EN: r = r.replace(fr, en)
        for i, n in sorted(by.items(), key=lambda x: -len(x[0])): r = r.replace(i, n + f" [{i}]")
        lines.append(f"Image {k + 1}: {r}.")
    return "REFERENCE IMAGES SENT WITH THIS REQUEST:\n" + "\n".join(lines)


def _noms(snap, b):
    n = {p["id"]: p["nom"] for p in snap["personnages"]}
    n.update({x.get("id"): str(x.get("name") or "") for x in b.get("characterBible") or [] if x.get("name")})
    return n


def une_seule_fois(s, snap, b):
    """Garde-fou déterministe : un personnage cité dans les deux moitiés n'est dessiné que dans la première."""
    out = []
    left, right = str(s.get("leftComposition", "")).lower(), str(s.get("rightComposition", "")).lower()
    for pid in s["presentCharacterIds"]:
        nom = _noms(snap, b).get(pid, "")
        if nom and nom.lower() in left and nom.lower() in right:
            out.append(f"{nom.upper()} appears ONLY ONCE, in the LEFT half; the right half shows the rest of the same moment "
                       f"(setting, view, other characters) WITHOUT a second {nom.upper()}.")
    return out


def pano_prompt(s, snap, b, refs, fix=None):
    ids = s["presentCharacterIds"]
    p = prompt_image(snap)
    p = p.replace("{{character_bible_for_present_characters}}", _bible_lines(ids, snap, b))
    p = p.replace("{{scene_action_and_location}}", f"SPREAD {s['id']:02d} OF 9. {s['scene']} Story text of these pages (for meaning only, never write it): "
                  f"« {s['leftText']} » / « {s['rightText']} »")
    p = p.replace("{{left_composition}}", s["leftComposition"]).replace("{{right_composition}}", s["rightComposition"])
    p = p.replace("{{palette_and_lighting}}", f"{s['palette']}; light: {s['light']}")
    p = p.replace("{{required_details}}", "; ".join(s["requiredVisibleDetails"]))
    k = U.cle_de(snap["histoire"].get("univers"))
    names = {x.get("id"): str(x.get("name", "")).upper() for x in b.get("characterBible") or []}
    allnames = {p["id"]: p["nom"].upper() for p in snap["personnages"]}; allnames.update(names)
    extra = [refs_text(refs, snap, names),
             f"WORLD: {monde(snap)}.",
             f"CHARACTERS IN THIS SCENE: exactly {len(ids)} recurring characters ({', '.join(allnames.get(x, x) for x in ids)}), each shown once; "
             "no other pet or plush; small background wildlife only if the scene asks for it. No other human at all: no parent, no child who is not listed, no "
             "grandparent or other family member."]
    extra += une_seule_fois(s, snap, b)
    if cherche_item(snap):
        extra.append(f"HIDDEN ITEM (search-and-find game): hide exactly ONE {cherche_item(snap)} somewhere in this panorama, small (about 2 to 4 % of the "
                     "image height) but clearly drawn and findable by a child, never in the centre seam band and never in the bottom third; "
                     "its place must change from one spread to the next.")
    if fix: extra.append("CORRECTIONS REQUIRED (a previous attempt was rejected): " + "; ".join(fix))
    return p + "\n\n" + "\n".join(extra)


def prompt_image(snap):
    """Prompt d'illustration du kit, avec la ligne de style remplacée si le parent a choisi un autre style que la gouache maison."""
    l = style_ligne(snap)
    if not l:
        return PROMPT_IMAGE
    out = [l if x.startswith("STYLE references:") else x for x in PROMPT_IMAGE.split("\n")]
    return "\n".join(out).replace("No flat vector, plastic 3D style or uniform yellow filter.", "No uniform yellow filter.")


def cover_prompt(b, snap, refs):
    ids = b["coverCharacterIds"]
    k = U.cle_de(snap["histoire"].get("univers"))
    return "\n".join([
        "Use case: illustration-story. Create ONE square full-bleed cover illustration for a premium French children's picture book.",
        prompt_image(snap).split("CHARACTER BIBLE")[0].split("\n", 2)[2].strip(),
        "CHARACTER BIBLE", _bible_lines(ids, snap, b),
        refs_text(refs, snap, {x.get("id"): str(x.get("name", "")).upper() for x in b.get("characterBible") or []}),
        f"WORLD: {monde(snap)}.",
        f"COVER SCENE: {b['coverBrief']}",
        f"Exactly these characters: {', '.join(ids)}; no other human (no parent, no unlisted child). {protagoniste(snap)['nom'].upper()} is the focal point, in the lower two thirds.",
        "Keep the upper third calm (sky, foliage, soft light) for a title that will be typeset separately.",
        "No writing, letters, title, captions, watermark, typography or frame."])


def _decode_check(path, size):
    w, h = (int(x) for x in size.split("x"))
    im = Image.open(path)
    if im.size != (w, h):
        if abs(im.width / im.height - w / h) > 0.02:
            raise ProcedeError(f"{Path(path).name} : image reçue en {im.width}x{im.height}, pas au format {size} (jamais étirée ni coupée)")
    return im.size


def image(prompt, refs, path, size, quality, trace, etape=None):
    """UN appel d'image : prompt borné, références ramenées à la taille calibrée, coût maximal réservé avant l'appel,
    aucune seconde tentative, image sauvegardée dès réception, dimensions décodées vérifiées, trace complète."""
    G.check_budget()
    m = model()
    if len(prompt.encode()) > PROMPT_IMAGE_MAX:
        raise ProcedeError(f"Prompt de {Path(path).name} trop long ({len(prompt.encode())} octets) pour la borne de coût prévue")
    cote = int(BU.tarifs()["modeles"].get("gpt-image-2", {}).get("cote_max_reference_px") or 1024)
    refs = [(role, BU.normaliser_ref(f, Path(path).parent / "refs", cote)) for role, f in refs]
    files_meta = [{"role": role, "fichier": Path(f).name, "empreinte": fsha(f), "taille": list(Image.open(f).size)} for role, f in refs]
    def call():
        fhs = [open(f, "rb") for _, f in refs]
        try:
            kw = dict(model=m, image=fhs, prompt=prompt, size=size, quality=quality, n=1)
            if not m.startswith("gpt-image-2"):
                kw["input_fidelity"] = G._m("fidelity", G.INPUT_FIDELITY)
            return G._client().images.edit(**kw)
        finally:
            for fh in fhs: fh.close()
    t0 = time.time()
    if BU.LIVRE.get():
        r = BU.appel(etape or f"image {Path(path).name}", m, BU.cout_image_max(prompt, len(refs), size, quality, m), call, "image",
                     {"fichier": Path(path).name, "size": size, "quality": quality, "refs": [x["fichier"] for x in files_meta]})
    else:
        r = call()
    G._count("image", m, getattr(r, "usage", None))
    tmp = Path(path).with_name(f".{Path(path).name}.{os.getpid()}.tmp")   # écriture atomique : jamais d'image tronquée (disque plein…)
    tmp.write_bytes(base64.b64decode(r.data[0].b64_json)); os.replace(tmp, path)
    dims = _decode_check(path, size)
    with open(Path(path).parent / "references_transmises.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"image": Path(path).name, "modele": m, "taille_demandee": size, "taille_recue": list(dims), "qualite": quality,
                            "references": files_meta, "prompt": trace, "duree_s": round(time.time() - t0, 1),
                            "requete": getattr(r, "id", None) or getattr(r, "created", None)}, ensure_ascii=False) + "\n")
    return Path(path)


SYSTEM_PANO = """Tu contrôles une illustration panoramique (deux pages face à face, pliure au centre) d'un album jeunesse.
Compare l'image à la fiche. BLOQUANTS (l'image est refaite) — uniquement :
- un personnage attendu absent ou méconnaissable, ou un personnage récurrent en double ;
- un humain ou un animal de compagnie en trop (aucun parent ni grand-parent ; aucun enfant absent de la fiche — un frère ou une sœur n'apparaît que s'il y est listé) ; deux animaux fusionnés ;
- espèce ou couleur principale fausse ; accessoire manquant ou présent alors que la fiche dit « aucun » ;
- la peluche dessinée comme un animal vivant ; des lunettes sur un animal ou la peluche ;
- un visage, une tête d'animal ou l'action essentielle coupé par la pliure (bande de 44 à 56 % de la largeur) ;
- la tête d'un personnage (même petit : peluche, chat, bébé animal) dans le quart bas de l'image, où le texte la cachera ;
- un détail obligatoire de l'histoire absent ; du texte, des lettres ou un cadre dans l'image ; une anatomie très fausse.
MINEURS : nuances, détails de vêtements, zone basse un peu chargée, lumière.
Une teinte due à la lumière de la scène (reflet bleuté, lumière dorée) n'est PAS une couleur fausse. Une peluche tenue, assise ou
inerte, au pelage doux et aux yeux brillants, reste une peluche : ce n'est pas bloquant.
Sois factuel, en cas de doute ce n'est pas bloquant.
Si la fiche contient « element_cache », vérifie qu'il est visible UNE fois dans l'image et note où (ex. « en haut à droite, sur la branche »).
Réponds UNIQUEMENT en JSON : {"bloquants": ["consigne de correction en anglais"], "mineurs": ["en français"], "personnages_vus": ["noms"],
 "element_cache": {"visible": true, "ou": "position en français, compréhensible par un enfant"}}  (clé element_cache seulement si demandée)"""


def review(path, s, snap, b):
    by = {p["id"]: p for p in snap["personnages"]}
    inv = {x.get("id"): x for x in b.get("characterBible") or []}
    fiche_json = {"double_page": s["id"], "personnages_attendus": [by.get(x) or {"nom": inv.get(x, {}).get("name"), "description": inv.get(x, {}).get("visual_en")}
                                                                    for x in s["presentCharacterIds"]],
                  "scene": s["scene"], "details_obligatoires": s["requiredVisibleDetails"], "texte": [s["leftText"], s["rightText"]]}
    if cherche_item(snap):
        fiche_json["element_cache"] = cherche_item(snap)
    v = _vision(SYSTEM_PANO, fiche_json, path)
    if cherche_item(snap) and not v.get("controle_impossible"):
        e = v.get("element_cache") if isinstance(v.get("element_cache"), dict) else {}
        if not e.get("visible"):                       # jeu promis mais élément absent : relecture humaine (jamais livré sans)
            v.setdefault("bloquants", []).append(f"The hidden search-and-find item ({cherche_item(snap)}) is missing: add it, small but findable.")
            v.setdefault("bloquants_fr", []).append("élément caché du « cherche et trouve » absent de l'image")
    return v


def teinte_image(path, side):
    """Couleur du voile de lecture prise DANS l'illustration (bas de la page), pour qu'il se fonde dans l'image au lieu de faire
    une bande crème ou bleu nuit plaquée. Image sombre : voile = sa couleur assombrie, texte crème ; image claire : voile = sa couleur
    éclaircie, texte encre. Contraste texte / voile toujours ≥ 4,5 (WCAG AA)."""
    im = Image.open(path).convert("RGB"); w, h = im.size
    box = (0, int(h * .6), w // 2, h) if side == "left" else (w // 2, int(h * .6), w, h)
    px = list(im.crop(box).resize((48, 24)).getdata())
    moy = tuple(sorted(c[i] for c in px)[len(px) // 2] for i in range(3))          # médiane : un reflet ne fausse pas la teinte
    import colorsys
    hh, ll, ss = colorsys.rgb_to_hls(*(v / 255 for v in moy))                      # teinte ravivée : un voile coloré, pas grisâtre
    moy = tuple(v * 255 for v in colorsys.hls_to_rgb(hh, ll, min(1.0, ss * 1.6 + .08)))
    hx = lambda c: "#%02X%02X%02X" % tuple(max(0, min(255, round(v))) for v in c)
    mix = lambda c, d, k: tuple(a * (1 - k) + b * k for a, b in zip(c, d))
    sombre = luminance(hx(moy)) < 0.28
    ink = "#FFF7E8" if sombre else "#1F2A44"
    for k in ([.35, .45, .55, .65, .75, .85] if sombre else [.55, .65, .75, .82, .9]):
        veil = hx(mix(moy, (8, 10, 24) if sombre else (255, 250, 240), k))
        if contrast(veil, ink) >= 4.5:
            return {"veil": veil, "ink": ink}
    return dict(THEMES["nuit"] if sombre else THEMES["clair"])


def reading_theme(path, s, snap, side):
    """Thème de lecture : la couleur du voile vient de l'illustration elle-même (teinte_image), le contraste est vérifié."""
    t = teinte_image(path, side)
    im = Image.open(path).convert("L"); w, h = im.size
    box = (0, int(h * .62), w // 2, h) if side == "left" else (w // 2, int(h * .62), w, h)
    lum = round(sum(im.crop(box).resize((64, 32)).getdata()) / (64 * 32 * 255), 2)
    return dict(t, source="couleur de l'image", luminosite=lum)


def reading_theme_ancien(path, s, snap, side):
    """Thème de lecture de la page : celui que le storyboard a choisi pour la scène (couleurs valides, contraste ≥ 4,5),
    sinon d'après la lumière de la scène. La luminosité du bas de l'image est notée pour la relecture : elle ne départage pas
    une scène nocturne violette (Noé) d'une scène claire (Mila), donc elle ne décide pas."""
    im = Image.open(path).convert("L"); w, h = im.size
    box = (0, int(h * .62), w // 2, h) if side == "left" else (w // 2, int(h * .62), w, h)
    lum = round(sum(im.crop(box).resize((64, 32)).getdata()) / (64 * 32 * 255), 2)
    t = ((s.get("readingThemes") or {}).get(side) or {})
    if all(re.fullmatch(r"#[0-9A-Fa-f]{6}", str(t.get(k, ""))) for k in ("veil", "ink")) and contrast(t["veil"], t["ink"]) >= 4.5:
        return {"veil": t["veil"].upper(), "ink": t["ink"].upper(), "source": "storyboard", "luminosite": lum}
    l = str(s.get("light") or "").lower()
    sombre = any(x in l for x in ("nuit", "night", "soir", "sombre", "dark", "crépus"))
    sous_mer = U.cle_de(snap["histoire"].get("univers")) == "mer"
    base = THEMES["mer_nuit" if sous_mer else "nuit"] if sombre else THEMES["clair"]
    return dict(base, source="lumière de la scène", luminosite=lum)


def luminance(hx):
    c = [int(hx[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + .05) / (lb + .05)


def cache_key(*parts):
    return sha([VERSION, model(), *parts])[:12]


def spread_target(s, snap, portraits, cover, folder, quality):
    """Références et fichier d'un panorama (la clé de cache dit si l'image existe déjà : rien n'est refait ni refacturé).
    Le texte rallongé (texte_livre) n'entre pas dans la clé : rallonger le texte ne refait jamais une image."""
    refs = refs_for(s["presentCharacterIds"], portraits, cover, folder, s["light"], snap)
    s = {k: v for k, v in s.items() if k != "texte_livre"}
    key = cache_key(snap["empreinte"], s, [fsha(f) for _, f in refs], PANO_SIZE, quality)
    return refs, Path(folder) / f"spread-{s['id']}-{key}.png"


def draw_spread(s, snap, b, portraits, cover, folder, quality):
    """Un panorama : clé de cache complète, UNE génération, UN contrôle. Écart bloquant -> livre « à relire », jamais regénéré
    automatiquement. Déjà fait avec les mêmes entrées -> réutilisé sans appel."""
    refs, path = spread_target(s, snap, portraits, cover, folder, quality)
    image_ok(path)
    rapport_p = path.with_suffix(".json")
    if path.exists() and rapport_p.exists():
        return path, json.loads(rapport_p.read_text())
    if not path.exists():
        prompt = pano_prompt(s, snap, b, refs)
        (Path(folder) / "prompts").mkdir(exist_ok=True)
        (Path(folder) / "prompts" / f"{path.stem}.txt").write_text(prompt, encoding="utf-8")
        image(prompt, refs, path, PANO_SIZE, quality, f"prompts/{path.stem}.txt", etape=f"double page {s['id']}")
    v = review(path, s, snap, b)
    rapport = {"retenu": path.name, "bloquants": v["bloquants"], "bloquants_fr": v.get("bloquants_fr", []), "mineurs": v.get("mineurs", []), "essais": [{"fichier": path.name, **v}],
               "element_cache": v.get("element_cache") if isinstance(v.get("element_cache"), dict) else None,
               "controle_impossible": v.get("controle_impossible")}
    rapport_p.write_text(json.dumps(rapport, ensure_ascii=False, indent=1))
    return path, rapport


# ====================================================================== 5. budget du livre (borne haute AVANT tout appel)
def _vision_dims(size):
    w, h = (int(x) for x in size.split("x")); k = min(1.0, 1536 / max(w, h))
    return (int(w * k), int(h * k))


def _p_image(etape, n_refs, size, quality):
    return {"type": "image", "etape": etape, "modele": model(), "prompt_max": "x" * PROMPT_IMAGE_MAX, "refs": n_refs, "size": size, "quality": quality}


def _p_controle(etape, system, size):
    return {"type": "chat", "etape": etape, "modele": G.REVIEW_MODEL, "textes": [system, "x" * FICHE_MAX], "max_tokens": REVIEW_MAX_TOKENS,
            "images": [_vision_dims(size)]}


def _inventes(b):
    return [x for x in b.get("characterBible") or [] if str(x.get("id", "")).startswith("invente_")
            and sum(str(x.get("id")) in s["presentCharacterIds"] for s in b["spreads"]) >= 2 and x.get("visual_en")]


def plan_livre(cfg, folder, essai=None, b=None, snap=None, quality=None, quality_cover=None):
    """Liste des appels qui RESTENT à faire pour ce livre, chacun à son maximum (modèle, taille, qualité, jetons fixés).
    Sans storyboard : tout est compté. Avec storyboard et références déjà là : calcul exact d'après les clés de cache."""
    folder = Path(folder)
    quality = quality or G._m("q_scene", G.SCENE_QUALITY); quality_cover = quality_cover or G._m("q_main", G.IMAGE_QUALITY)
    q_portrait = G._m("q_scene", G.PORTRAIT_QUALITY)
    plan = []
    for c in cfg["personnages"]:
        if not G.portrait_en_cache(c):
            plan.append(_p_image(f"portrait {c['id']}", 4 if c.get("photo") else 3, "1024x1024", q_portrait))   # photo : une référence de plus
        if not G.portrait_en_cache(c) or not Path(str(G.portrait_path(c)) + ".controle.json").exists():
            plan.append(_p_controle(f"contrôle portrait {c['id']}", SYSTEM_REF, "1024x1024"))
    if b is None or pages_courtes(b, snap):
        plan.append({"type": "chat", "etape": "textes rallongés", "modele": G.TEXT_MODEL, "textes": ["x" * RALLONGE_MAX], "max_tokens": RALLONGE_TOKENS})
    if b is None:
        plan.append({"type": "chat", "etape": "histoire", "modele": G.TEXT_MODEL, "textes": ["x" * TEXTE_MAX], "max_tokens": G.TEXT_MAX_TOKENS})
        plan.append({"type": "chat", "etape": "histoire (révision)", "modele": G.TEXT_MODEL, "textes": ["x" * REVISION_MAX], "max_tokens": G.TEXT_MAX_TOKENS})
        plan += [_p_image(f"personnage inventé {i + 1}", 1, "1024x1024", q_portrait) for i in range(MAX_INVENTES)]
    else:
        plan += [_p_image(f"personnage inventé {x['id']}", 1, "1024x1024", q_portrait) for x in _inventes(b)
                 if not (folder / f"portrait_{x['id']}.png").exists()]
    ids = [c["id"] for c in cfg["personnages"]] + ([x["id"] for x in _inventes(b)] if b else [])
    portraits = {i: folder / f"portrait_{i}.png" for i in ids}
    if b is None or snap is None or not all(p.exists() for p in portraits.values()):
        plan.append(_p_image("couverture", 3, COVER_SIZE, quality_cover))
        for i in range(1 if essai == "apercu" else 9):
            plan.append(_p_image(f"double page {i + 1}", 3, PANO_SIZE, quality))
            plan.append(_p_controle(f"contrôle double page {i + 1}", SYSTEM_PANO, PANO_SIZE))
        return plan
    crefs = refs_for(b["coverCharacterIds"], portraits, None, folder, "couverture", snap)
    cover = folder / f"couverture-{cache_key(snap['empreinte'], b['coverBrief'], b['coverCharacterIds'], [fsha(f) for _, f in crefs], COVER_SIZE, quality_cover)}.png"
    if not cover.exists():
        plan.append(_p_image("couverture", len(crefs), COVER_SIZE, quality_cover))
    for s in (b["spreads"][:1] if essai == "apercu" else b["spreads"]):
        refs, path = spread_target(s, snap, portraits, cover if cover.exists() else STYLE["couverture"], folder, quality)
        done = cover.exists() and path.exists()
        if not done:
            plan.append(_p_image(f"double page {s['id']}", len(refs), PANO_SIZE, quality))
        if not (done and path.with_suffix(".json").exists()):
            plan.append(_p_controle(f"contrôle double page {s['id']}", SYSTEM_PANO, PANO_SIZE))
    return plan


def livre_id(folder):
    """Identifiant stable du livre pour le budget : la commande (toutes ses versions partagent les mêmes 3 $)."""
    f = Path(folder) / ".commande"
    return (f.read_text().strip() if f.exists() else "") or Path(folder).name


def verrou_libre(folder):
    """True si aucun processus ne fabrique ce livre (sert au redémarrage pour classer les réservations orphelines)."""
    import fcntl
    p = Path(folder) / ".fabrication.lock"
    if not p.exists():
        return True
    with open(p, "a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); fcntl.flock(f, fcntl.LOCK_UN); return True
        except OSError:
            return False


class _Verrou:
    """Verrou de fabrication par livre (fichier, non bloquant) : double clic, double webhook, deux processus -> un seul travail."""
    def __init__(self, folder):
        self.p = Path(folder) / ".fabrication.lock"; self.f = None
    def __enter__(self):
        import fcntl
        self.f = open(self.p, "a+")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.close()
            raise ProcedeError("Fabrication déjà en cours pour ce livre (double demande ignorée)")
        return self
    def __exit__(self, *a):
        import fcntl
        fcntl.flock(self.f, fcntl.LOCK_UN); self.f.close()


def resume_finalise(folder):
    """Livre finalisé : on renvoie ce qui est enregistré. Aucun appel, aucun recalcul."""
    man = json.loads((Path(folder) / "final.json").read_text(encoding="utf-8"))
    return {"pdf": man["pdf_lecture"], "titre": man["titre"], "controle": [], "mineurs": man.get("mineurs", []), "pages": man.get("pages"),
            "phase": "ready", "cout": man.get("cout_api_usd"), "finalise": True}


# ====================================================================== 6. chaîne complète
def run(form, cfg, refs, folder, job, progress, essai=None):
    """Fabrication complète, dans le budget du livre (plafond 3 $). Renvoie le résumé pour le suivi de la commande."""
    import fabrication as F
    folder = Path(folder)
    if F.est_finalise(folder):
        return resume_finalise(folder)
    with _Verrou(folder):
        livre = livre_id(folder)
        jeton = BU.LIVRE.set(livre)
        try:
            return _run(form, cfg, refs, folder, job, progress, essai, livre)
        finally:
            BU.LIVRE.reset(jeton)


CORPS_AGE = {"0-2": 1.15}          # livres des tout-petits : texte plus grand (moins de mots par page)


def _run(form, cfg, refs, folder, job, progress, essai, livre):
    """Police et taille du texte du parcours appliquées dès le contrôle des textes (avant toute illustration)."""
    pc = form.get("parcours") or {}
    j1, j2 = M.POLICE.set(pc.get("police")), M.CORPS.set(CORPS_AGE.get(pc.get("age_lecteur"), 1.0))
    try:
        return _run2(form, cfg, refs, folder, job, progress, essai, livre)
    finally:
        M.POLICE.reset(j1); M.CORPS.reset(j2)


def _run2(form, cfg, refs, folder, job, progress, essai, livre):
    import fabrication as F
    def etat(e, step, pct):
        job["phase"] = e; progress(step, pct)
    def save(name, data):
        (folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    old = lambda n: json.loads((folder / n).read_text(encoding="utf-8")) if (folder / n).exists() else None

    etat("queued", "Instantané de la configuration", 2)
    disque_ok(folder)
    check_model()
    dep = BU.depense(livre)
    if dep["incertain"] > 0 or dep["reserve"] > 0:
        raise ProcedeError(f"Appel(s) au résultat incertain pour ce livre ({dep['incertain'] + dep['reserve']:.3f} $ réservés) : "
                           "vérifie l'usage sur platform.openai.com et règle-les dans l'admin avant toute reprise (rien n'est renvoyé à l'aveugle).")
    snap = snapshot(form, cfg)
    ecarts = check_snapshot(snap, form)
    if ecarts:
        raise ProcedeError("Les fiches ne correspondent pas à la commande : " + " ; ".join(ecarts))
    prev = old("instantane.json")
    if prev and prev["empreinte"] != snap["empreinte"]:          # configuration changée : rien de l'ancien livre n'est repris
        for f in list(folder.glob("spread-*")) + list(folder.glob("couverture-*")) + [folder / "storyboard.json"]:
            if f.exists(): f.unlink()
    save("instantane.json", snap)
    numero = int(form.get("volume_number") or snap["histoire"].get("numero") or 1)
    quality_cover = G._m("q_main", G.IMAGE_QUALITY); quality = G._m("q_scene", G.SCENE_QUALITY)

    # borne haute de tout ce qui reste à faire, AVANT le premier appel
    b = old("storyboard.json")
    if b and b.get("_empreinte") != snap["empreinte"]:
        b = None
    lignes, borne = BU.verifier_lancement(plan_livre(cfg, folder, essai, b, snap, quality, quality_cover), livre)
    save("budget.json", {"livre": livre, "plafond_usd": BU.PLAFOND, "marge": BU.MARGE, "borne_lancement_usd": borne, "detail_lancement": lignes,
                         "deja_engage_usd": round(dep["total"], 4), "tarifs": BU.etat_tarifs()})

    etat("references", "Références des personnages", 6)
    portraits, rapport_refs = references(snap, cfg, refs, folder, lambda s: progress(s))
    save("references.json", rapport_refs)
    bloq_refs = {k: fr(v) for k, v in rapport_refs.items() if v["bloquants"]}

    etat("storyboard", "Histoire et storyboard (9 doubles pages)", 14)
    if not b:
        b = storyboard(snap); b["_empreinte"] = snap["empreinte"]; save("storyboard.json", b)
    if pages_courtes(b, snap):                         # textes trop courts (même après révision) : UN appel pour les rallonger
        if not (folder / "storyboard_avant_rallonge.json").exists():
            save("storyboard_avant_rallonge.json", b)
        b = rallonger(b, snap); save("storyboard.json", b)

    inventes = _inventes(b)
    if len(inventes) > MAX_INVENTES:
        raise ProcedeError(f"Le storyboard demande {len(inventes)} personnages inventés récurrents ({MAX_INVENTES} prévu au budget) : à relire")
    for x in inventes:                                   # personnage inventé récurrent : une référence fixe, elle aussi
        cid = str(x["id"])
        progress(f"Référence : {x.get('name', cid)}")
        src = G.draw_invented({"id": cid, "type": "invente", "role": "personnage inventé", "nom": str(x.get("name") or cid), "style": None if style_cle(snap) == "gouache" else style_cle(snap),
                               "desc": x["visual_en"]}, etape=f"personnage inventé {cid}")
        portraits[cid] = folder / f"portrait_{cid}.png"; shutil.copy(src, portraits[cid])
        rapport_refs[cid] = {"fichier": portraits[cid].name, "empreinte": fsha(portraits[cid]), "invente": True, "bloquants": [], "mineurs": []}
    save("references.json", rapport_refs)

    # second contrôle, exact (clés de cache connues) avant la première illustration
    lignes2, borne2 = BU.verifier_lancement(plan_livre(cfg, folder, essai, b, snap, quality, quality_cover), livre)
    bj = old("budget.json"); bj.update(borne_illustrations_usd=borne2, detail_illustrations=lignes2, engage_avant_illustrations_usd=round(BU.depense(livre)["total"], 4))
    save("budget.json", bj)

    etat("illustrating", "Couverture", 22)
    crefs = refs_for(b["coverCharacterIds"], portraits, None, folder, "couverture", snap)
    ckey = cache_key(snap["empreinte"], b["coverBrief"], b["coverCharacterIds"], [fsha(f) for _, f in crefs], COVER_SIZE, quality_cover)
    cover = folder / f"couverture-{ckey}.png"
    pre = Path(str(form.get("couverture_apercu") or ""))
    apercus_dir = (Path(os.getenv("DATA_DIR", Path(__file__).parent / "data")) / "apercus").resolve()
    if form.get("couverture_apercu") and pre.is_file() and apercus_dir in pre.resolve().parents:
        cover = folder / f"couverture-apercu-{fsha(pre)[:12]}.png"       # la couverture vue avant le paiement : ce qu'on a vu, on le reçoit
        if not cover.exists():
            shutil.copy(pre, cover)
    if not cover.exists():
        prompt = cover_prompt(b, snap, crefs)
        (folder / "prompts").mkdir(exist_ok=True); (folder / "prompts" / f"{cover.stem}.txt").write_text(prompt, encoding="utf-8")
        image(prompt, crefs, cover, COVER_SIZE, quality_cover, f"prompts/{cover.stem}.txt", etape="couverture")

    spreads = b["spreads"]
    etat("illustrating", "Panorama pilote (double page 1)", 28)
    results = {1: draw_spread(spreads[0], snap, b, portraits, cover, folder, quality)}
    if results[1][1]["bloquants"]:                    # le pilote ne passe pas : on n'engage pas les 8 autres
        save("controle.json", {"etat": "needs_review", "pilote": results[1][1], "references": rapport_refs})
        raise ProcedeError("Panorama pilote non conforme : " + " ; ".join(fr(results[1][1])) +
                           " (relecture humaine : aucune régénération automatique)")
    todo = [s for s in spreads[1:]] if essai != "apercu" else []
    done = [1]
    def one(s):
        r = draw_spread(s, snap, b, portraits, cover, folder, quality)
        done[0] += 1; progress(f"Panoramas {done[0]}/9", 28 + 7 * done[0])
        return s["id"], r
    with ThreadPoolExecutor(max_workers=G.WORKERS) as ex:
        futs = [ex.submit(contextvars.copy_context().run, one, s) for s in todo]
        errs = []
        for f in futs:                                # chaque résultat déjà reçu est gardé, même si un autre appel échoue
            try:
                sid, r = f.result(); results[sid] = r
            except Exception as e:
                errs.append(e)
        if errs:
            raise errs[0]

    etat("reviewing", "Contrôles", 92)
    pages = []
    for s in spreads:
        if s["id"] not in results:
            pages += [None, None]; continue
        path = results[s["id"]][0]
        for side, key in (("left", "leftText"), ("right", "rightText")):
            t = reading_theme(path, s, snap, side)
            pages.append({"text": (s.get("texte_livre") or {}).get(side) or s[key], "veil": t["veil"], "ink": t["ink"], "theme": t})
    titre = b["title"]
    lines = [x for x in b.get("coverTitleLines") or [] if str(x).strip()] or [titre]
    pc = parcours(snap)
    book = {"title": titre, "collection": "Mon Héros du Mois", "ageLabel": pc.get("age_label") or b.get("ageLabel") or "4–7 ans",
            "cover": cover.name, "coverTitle": {"lines": lines, "numero": numero, "serie": snap["serie"]},
            "volumeNumber": numero, "cadeau": snap.get("cadeau"),
            "spreads": [results[s["id"]][0].name if s["id"] in results else None for s in spreads],
            "pages": pages, "backTitle": b["backTitle"], "backText": b["backText"],
            "backColor": "#171B3A" if (pages[14] or {}).get("veil", "#171B3A") != THEMES["clair"]["veil"] else "#163E49"}
    if pc.get("police"):
        book["police"] = pc["police"]
    if CORPS_AGE.get(pc.get("age_lecteur")):
        book["corps"] = CORPS_AGE[pc["age_lecteur"]]
    if (form.get("parcours") or {}).get("dedicace", {}).get("texte"):
        book["dedicace"] = form["parcours"]["dedicace"]
    if cherche_item(snap):
        book["cherche"] = {"element": pc.get("cherche_nom") or pc.get("cherche"), "solutions": [
            {"double_page": k, "ou": ((r.get("element_cache") or {}).get("ou") or "").strip() or None} for k, (_, r) in sorted(results.items())]}
    save("livre.json", book)

    etat("assembling", "Assemblage du PDF", 95)
    name = re.sub(r"[^\w\-]+", "-", titre, flags=re.U).strip("-")[:80] or "livre"
    fab, apercus_ = None, {}
    if essai == "apercu":
        pdf = folder / "apercu.pdf"
        rep = M.render(book, pdf, base=folder, work=folder / "rendu", pages=[0, 1])
    else:
        pdf = folder / f"{name}.pdf"
        rep = M.render(book, pdf, base=folder, work=folder / "rendu")
        fab = fabrication_files(book, folder, pdf, numero, snap["prenom"])
        apercus_ = fab.pop("apercus")
    for i, sheet in enumerate(rep.get("planches", [])):          # planches contact visibles depuis l'admin
        shutil.copy(folder / "rendu" / sheet, folder / f"planche_contact_{i + 1}.jpg")
    bloquants = [f"double page {k} : {x}" for k, (_, r) in sorted(results.items()) for x in fr(r)]
    bloquants += [f"référence {k} : {x}" for k, v in bloq_refs.items() for x in v]
    bloquants += rep.get("problemes_rendu", [])
    mineurs = [f"double page {k} : {x}" for k, (_, r) in sorted(results.items()) for x in r.get("mineurs", [])]
    impossibles = [f"double page {k} : contrôle visuel impossible ({r['controle_impossible']})" for k, (_, r) in results.items() if r.get("controle_impossible")]
    impression = (fab or {}).get("couverture", {}).get("problemes", [])
    phase = "needs_review" if (bloquants or impossibles) else "ready"
    dep = BU.depense(livre)
    cout = round(dep["regle"], 4)
    controle = {"etat": phase, "instantane": snap["empreinte"], "modele_image": model(), "tailles": {"panorama": PANO_SIZE, "couverture": COVER_SIZE},
                "references": rapport_refs, "storyboard": b.get("controle", []), "panoramas": {k: r for k, (_, r) in results.items()},
                "rendu": rep, "bloquants": bloquants, "mineurs": mineurs, "controles_impossibles": impossibles,
                "volumeNumber": numero, "fabrication": fab, "impression_bloquee": impression, "cout_api_usd": cout, "budget": dep}
    save("controle.json", controle)
    job["phase"] = phase
    res = {"pdf": pdf.name, "titre": titre, "controle": bloquants + impossibles, "mineurs": mineurs + impression, "pages": rep.get("pages"),
           "phase": phase, "cout": cout}
    if phase == "ready" and essai != "apercu":
        finaliser(folder, book, pdf, numero, res, apercus_)
    return res


def fabrication_files(book, folder, pdf_lecture, numero, prenom):
    """Intérieur d'impression, couverture à plat (gabarit Lulu si disponible), aperçus : tout à partir des fichiers du livre."""
    import fabrication as F
    folder = Path(folder)
    it = F.interieur(book, folder / "impression_interieur.pdf", folder, numero, prenom)
    try:
        dims = F.dimensions_couverture()
    except Exception as e:                               # gabarit indisponible : maquette marquée non confirmée
        dims = None; print("gabarit Lulu indisponible :", e)
    cv = F.couverture_a_plat(book, folder / "impression_couverture.pdf", folder, numero, prenom, dims)
    ap = F.apercus(folder, pdf_lecture, folder / "impression_couverture.pdf", cv)
    return {"interieur": it, "couverture": cv, "apercus": ap}


def finaliser(folder, book, pdf, numero, res, apercus_):
    """Fige le livre : manifeste (empreintes), sauvegarde. Ensuite, consulter / télécharger / réimprimer = fichiers enregistrés."""
    import fabrication as F
    folder = Path(folder)
    fichiers = ([pdf.name, "livre.json", "storyboard.json", "instantane.json", "references.json", "controle.json", "budget.json",
                 "impression_interieur.pdf", "impression_couverture.pdf", book["cover"]] + [x for x in book["spreads"] if x]
                + [p.name for p in folder.glob("portrait_*.png")] + [f"apercus/{v}" for v in apercus_.values()])
    man = F.finaliser(folder, fichiers, {"titre": res["titre"], "pdf_lecture": pdf.name, "volumeNumber": numero, "pages": res["pages"],
                                         "mineurs": res["mineurs"], "cout_api_usd": res["cout"], "appels_api": BU.appels(livre_id(folder)),
                                         "apercus": apercus_})
    try:
        F.sauvegarder(folder, Path(os.getenv("SAUVEGARDE_DIR") or BU.DATA / "sauvegardes"))
    except Exception as e:
        print("sauvegarde du livre impossible :", e)
    res["finalise"] = True
    return man


def finaliser_apres_relecture(folder):
    """Admin, après relecture humaine d'un livre « à relire » : fige les fichiers déjà produits. Aucun appel IA."""
    import fabrication as F
    folder = Path(folder)
    if F.est_finalise(folder):
        return json.loads((folder / "final.json").read_text(encoding="utf-8"))
    book = json.loads((folder / "livre.json").read_text(encoding="utf-8"))
    ctl = json.loads((folder / "controle.json").read_text(encoding="utf-8"))
    if not ctl.get("fabrication") or None in book["spreads"]:
        raise ProcedeError("Livre incomplet (aperçu ou illustration manquante) : rien à finaliser")
    pdfs = [p for p in folder.glob("*.pdf") if not p.name.startswith("impression_") and p.name != "apercu.pdf"]
    ap = {p.stem: p.name for p in (folder / "apercus").glob("*.png")}
    res = {"titre": book["title"], "pages": (ctl.get("rendu") or {}).get("pages"), "mineurs": ctl.get("mineurs", []) + ctl.get("bloquants", []),
           "cout": ctl.get("cout_api_usd")}
    return finaliser(folder, book, pdfs[0], book.get("volumeNumber") or 1, res, ap)


def calibrer(folder):
    """UN appel de calibrage (accord de l'admin) : jetons facturés pour UNE image de référence de 1024 px (cas le plus lourd
    après normalisation), et vérification de la formule des jetons de sortie. Coût maximal réservé : ~0,17 $."""
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    ref = BU.normaliser_ref(STYLE["couverture"], folder, 1024)
    im = Image.open(ref).convert("RGB")
    if im.size != (1024, 1024):                           # carré de 1024 px : le plus de jetons possible pour une référence normalisée
        im = im.resize((1024, 1024)); im.save(ref)
    m = model(); t = BU._modele(m)
    prompt = "Paint a small calm watercolour sky. No text."
    maximum = (BU.jetons_texte_max(prompt) * t["texte_entree"] + 20000 * t["image_entree"] + BU.jetons_sortie_image("1024x1024", "low", m) * t["sortie_image"]) / 1e6
    def call():
        with open(ref, "rb") as fh:
            return G._client().images.edit(model=m, image=[fh], prompt=prompt, size="1024x1024", quality="low", n=1)
    jeton = BU.LIVRE.set("calibrage-" + time.strftime("%Y%m%d-%H%M%S"))
    try:
        r = BU.appel("calibrage jetons image en entrée", m, maximum, call, "image")
    finally:
        BU.LIVRE.reset(jeton)
    u = BU._usage_dict(getattr(r, "usage", None)) or {}
    det = u.get("input_tokens_details") or {}
    img = det.get("image_tokens"); out = u.get("output_tokens"); attendu = BU.jetons_sortie_image("1024x1024", "low", m)
    if not img:
        raise ProcedeError(f"Calibrage impossible : l'API n'a pas renvoyé le détail des jetons ({u})")
    rapport = {"usage": u, "jetons_image_entree": img, "jetons_sortie": out, "jetons_sortie_formule": attendu,
               "formule_sortie_ok": out is not None and out <= attendu}
    if not rapport["formule_sortie_ok"]:
        raise ProcedeError(f"Jetons de sortie {out} > formule {attendu} : borne de coût invalide, fabrication bloquée ({rapport})")
    tr = BU.tarifs(); tr["modeles"]["gpt-image-2"]["jetons_image_entree_max"] = math.ceil(img * 1.1)
    tr["calibrage"] = dict(rapport, le=time.strftime("%Y-%m-%d %H:%M"), marge=1.1)
    BU.enregistrer_tarifs(tr)
    return rapport


def demo(folder, progress):
    """Sans clé OpenAI : le livre de Noé du kit, assemblé par le même moteur (aucun appel payant)."""
    folder = Path(folder)
    progress("Mode démo : livre de Noé (kit), sans appel API", 30)
    book = json.loads((KIT / "noe-demo.json").read_text(encoding="utf-8"))
    rep = M.render(book, folder / "Noe-et-la-poussiere-d-etoiles.pdf", base=KIT, work=folder / "rendu")
    for i, sheet in enumerate(rep.get("planches", [])):
        shutil.copy(folder / "rendu" / sheet, folder / f"planche_contact_{i + 1}.jpg")
    return {"pdf": "Noe-et-la-poussiere-d-etoiles.pdf", "titre": book["title"], "controle": rep["problemes_rendu"],
            "mineurs": [], "pages": rep["pages"], "phase": "ready"}
