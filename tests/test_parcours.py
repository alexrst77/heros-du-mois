"""Parcours « Créer son livre » de bout en bout, sans aucun appel payant (ni OpenAI, ni Stripe, ni Lulu).
Lancement :  python3 tests/test_parcours.py   (base de données temporaire, jamais celle du site)"""
import os, sys, json, time, io, shutil, tempfile
from pathlib import Path
RACINE = Path(__file__).resolve().parent.parent
os.environ.update(DATA_DIR=tempfile.mkdtemp(prefix="mhm-test-"), OPENAI_API_KEY="", STRIPE_SECRET_KEY="", PUBLIC_URL="", RAILWAY_ENVIRONMENT="")
sys.path.insert(0, str(RACINE)); os.chdir(RACINE)
import app as A, boutique as B, parcours as PC, commandes as db, procede as P, paiement, moteur_livre as M
from PIL import Image
c = A.app.test_client()
ok = lambda cond, m: print(("OK  " if cond else "ÉCHEC ") + m) or (cond or FAILS.append(m))
FAILS = []

cat = c.get("/api/catalogue").get_json()
ok(len(cat["themes"]) == 8 and len(cat["polices"]) == 8 and [s["cle"] for s in cat["styles"]] == ["gouache"], "catalogue : 8 thèmes, 8 polices, styles vendables = gouache")
ok(cat["prix"]["numerique"] == 990 and cat["prix"]["relie"] == 2790 and cat["prix"]["complement"] == 1800, "prix : numérique 9,90, relié 27,90, complément 18,00 (tarifs existants)")
ok(c.get("/creer").data.find(b"creer") > 0 and b"Choisir ce style" in c.get("/creer").data, "/creer : nouveau configurateur")
ok(b"Ton h\xc3\xa9ros" in c.get("/creer?formule=pack3").data or b"index" in c.get("/creer?formule=pack3").data or c.get("/creer?formule=pack3").status_code == 200, "/creer?formule=pack3 : ancien créateur (packs)")
ok(b"creer.html" not in c.get("/creer?commande=abc").data and b"Choisir ce style" not in c.get("/creer?commande=abc").data, "retour de paiement ancien : ancien créateur")

# brouillon
r = c.post("/api/projets", json={"donnees": {"age_lecteur": "3-5"}, "etape": "theme"}).get_json()
pid, J = r["id"], r["jeton"]; H = {"X-Projet-Jeton": J}
ok(c.get(f"/api/projets/{pid}").status_code == 404, "projet sans jeton : 404")
ok(c.get(f"/api/projets/{pid}?j=mauvais").status_code == 404, "projet avec un autre jeton : 404")
d = {"age_lecteur": "3-5", "theme": "aventure", "sujet": "pirates", "message": "courage", "style": "gouache", "police": "manuscrite", "cherche": "coccinelle", "langue": "fr",
     "heros": {"prenom": "Lina", "age": "5", "genre": "fille", "voie": "avatar", "passions": "dessin", "plat": "crêpes",
               "avatar": {"genre": "fille", "peau": "p3", "coiffure": "couettes", "couleur_cheveux": "roux", "yeux": "vert", "lunettes": "rondes", "couleur_lunettes": "bleu", "taches": "oui", "tenue": "salopette", "couleur_tenue": "bleu"}},
     "personnages": [{"type": "animal", "relation": "animal de compagnie", "nom": "Pistache", "avatar": {"type": "chat", "taille": "petit", "couleur": "roux", "motif": "raye", "couleur2": "blanc", "yeux": "verts", "collier": "rouge"}},
                     {"type": "personne", "relation": "grand-mère", "nom": "Mamie Jo", "age": "70", "voie": "description", "desc": "cheveux gris en chignon, lunettes rondes"}],
     "evenements": {"types": ["Vacances"], "texte": "Les vacances à l'île de Ré"}, "dedicace": {"de": "Papa et Maman", "texte": "Pour toi, Lina.\nQue chaque page te fasse rêver."}}
r = c.put(f"/api/projets/{pid}", json={"donnees": d, "etape": "recap"}, headers=H).get_json()
ok(r["ok"] and r["a_revoir"] == [], "sauvegarde du brouillon complet, rien à revoir")
# changement de thème : sujet devenu incompatible signalé, le reste gardé
d2 = dict(d, theme="famille")
r = c.put(f"/api/projets/{pid}", json={"donnees": d2, "etape": "theme"}, headers=H).get_json()
ok(r["a_revoir"] == ["sujet"], "thème changé : seul le sujet est à revoir")
p = c.get(f"/api/projets/{pid}", headers=H).get_json()
ok(p["donnees"]["heros"]["prenom"] == "Lina" and p["donnees"]["style"] == "gouache" and p["etape"] == "theme", "reprise du brouillon : choix conservés, étape gardée")
c.put(f"/api/projets/{pid}", json={"donnees": d, "etape": "recap"}, headers=H)
# dédicace
r = c.post(f"/api/projets/{pid}/dedicace", json={"i": 3}, headers=H).get_json()
ok("courageuse" in r["texte"] and "Lina" in r["texte"], "« Aidez-moi à écrire » : dédicace accordée au féminin")

# photo : dépôt, recadrage, accès protégé
buf = io.BytesIO(); Image.new("RGB", (800, 600), (200, 150, 120)).save(buf, "JPEG"); buf.seek(0)
r = c.post(f"/api/projets/{pid}/photos", data={"photo": (buf, "p.jpg"), "role": "heros", "consentement": "non"}, headers=H)
ok(r.status_code == 400, "photo sans consentement : refusée")
buf = io.BytesIO(); Image.new("RGB", (800, 600), (200, 150, 120)).save(buf, "JPEG"); buf.seek(0)
r = c.post(f"/api/projets/{pid}/photos", data={"photo": (buf, "p.jpg"), "role": "heros", "consentement": "oui", "x": ".1", "y": "0", "w": ".75", "h": "1"}, headers=H).get_json()
phid = r["id"]
ok(c.get(f"/api/projets/{pid}/photos/{phid}").status_code == 404, "photo sans jeton : 404")
r2 = c.get(f"/api/projets/{pid}/photos/{phid}", headers=H)
ok(r2.status_code == 200 and "no-store" in r2.headers["Cache-Control"], "photo avec jeton : servie, jamais en cache")
im = Image.open(io.BytesIO(r2.data)); ok(im.size == (600, 600) and not im.info.get("exif"), "photo recadrée (600×600), sans métadonnées")
other = c.post("/api/projets", json={"donnees": {}}).get_json()
ok(c.get(f"/api/projets/{pid}/photos/{phid}", headers={"X-Projet-Jeton": other["jeton"]}).status_code == 404, "photo d'un autre projet : 404")

# formulaire de fabrication : tous les choix transmis
p = PC.get(pid)
form, errs = PC.formulaire(p)
ok(not errs, "formulaire de fabrication construit " + str(errs))
pc = form["parcours"]
ok(pc["mots"] == [20, 32] and pc["police"] == "manuscrite" and pc["cherche_en"] and pc["sujet"] == "Pirates" and "Courage" in pc["consigne_message"], "âge, police, cherche et trouve, sujet, valeur transmis")
import generator as G
cfg = G.build_config(form)
ids = [x["id"] for x in cfg["personnages"]]
ok(ids == ["heros", "animal_1", "proche_1"] and not cfg["problemes"], "personnages : héros, chat, grand-mère (proche) " + str(ids))
snap = P.snapshot(form, cfg)
ok(P.word_range("5", snap) == (20, 32) and P.cherche_item(snap) and "pirate" in P.monde(snap), "instantané : mots, élément caché, décor")
# photo du héros : référence d'identité réellement envoyée
d3 = json.loads(json.dumps(d)); d3["heros"]["voie"] = "photo"; d3["heros"]["photo"] = phid; d3["photo_ok"] = True
c.put(f"/api/projets/{pid}", json={"donnees": d3, "etape": "recap"}, headers=H)
form, errs = PC.formulaire(PC.get(pid)); cfg = G.build_config(form)
ok(cfg["personnages"][0].get("photo", "").endswith(".jpg") and "PHOTO" in cfg["personnages"][0]["desc"], "voie photo : photo en référence du portrait")
pr = G.portrait_prompt(cfg["personnages"][0], True, False, has_photo=True)
ok("IDENTITY reference only" in pr, "prompt du portrait : photo comme référence d'identité")
# style non gouache : prompt et clé de cache changent ; gouache : identiques à avant
old_form = {"prenom": "Noé", "age": "5", "avatar": form["avatar"], "theme": "x", "univers": "La jungle"}
k1 = G.build_config(old_form)["personnages"][0]["cle"]
ok(k1 == G.portrait_key({k: v for k, v in G.build_config(old_form)["personnages"][0].items() if k != "cle"}), "ancienne commande : clé de portrait inchangée")
snap_old = P.snapshot(old_form, G.build_config(old_form))
ok("parcours" not in snap_old["histoire"] and P.prompt_image(snap_old) == P.PROMPT_IMAGE, "ancienne commande : instantané et prompt identiques")

# achat numérique (sans Stripe : mode test)
r = c.post(f"/api/projets/{pid}/acheter", json={"formule": "ebook", "email": "test@exemple.fr", "cgv": True}, headers=H)
ok(r.status_code == 400, "achat sans renonciation : refusé")
r = c.post(f"/api/projets/{pid}/acheter", json={"formule": "ebook", "email": "test@exemple.fr", "cgv": True, "renonce_retractation": True}, headers=H).get_json()
oid = r["id"]; o = db.get(oid)
ok(o["formule"] == "ebook" and o["montant"] == 990 and o["statut"] == "attente_paiement", "commande numérique 9,90 €, en attente de paiement (rien de lancé)")
ok(c.put(f"/api/projets/{pid}", json={"donnees": d}, headers=H).status_code == 409, "projet figé après le passage au paiement")
st = c.get(f"/api/mon-livre/{pid}", headers=H).get_json()
ok(st["etat"]["etat"] == "attente_paiement", "suivi : attente de paiement")
st = c.get(f"/api/mon-livre/{pid}?annule=1", headers=H).get_json()
ok(PC.get(pid)["statut"] == "brouillon", "paiement annulé : brouillon de nouveau modifiable")
r = c.post(f"/api/projets/{pid}/acheter", json={"formule": "ebook", "email": "test@exemple.fr", "cgv": True, "renonce_retractation": True}, headers=H).get_json()
oid = r["id"]

# paiement confirmé deux fois (webhook + retour) : un seul crédit, une seule fabrication
started = []
orig = B.start_book
B.start_book = lambda b, auto=False, reprise=False: started.append(b)
a1 = B.confirm_paid(oid); a2 = B.confirm_paid(oid)
B.start_book = orig
with db._db() as cx:
    n_cred = cx.execute("select count(*) from credits where projet_id=?", (pid,)).fetchone()[0]
ok(a1 and not a2 and started == [oid] and n_cred == 1, "notification reçue deux fois : un seul crédit, une seule génération")
st = c.get(f"/api/mon-livre/{pid}", headers=H).get_json()
ok(st["etat"]["etat"] == "en_cours" and st["etat"]["atteint"] == "paye", "suivi : paiement confirmé, état réel")

# fabrication simulée (aucun appel IA) : livre du kit avec la police et la dédicace du parcours
job = oid; folder = A.OUT / job; folder.mkdir(parents=True, exist_ok=True)
book = json.loads((P.KIT / "noe-demo.json").read_text())
for f in [book["cover"]] + book["spreads"]:
    shutil.copy(P.KIT / f, folder / Path(f).name)
book["cover"] = Path(book["cover"]).name; book["spreads"] = [Path(x).name for x in book["spreads"]]
book["police"] = form["parcours"]["police"]; book["dedicace"] = form["parcours"]["dedicace"]; book["volumeNumber"] = 1
book.setdefault("coverTitle", {"lines": ["Lina", "et les pirates"], "numero": 1})
(folder / "livre.json").write_text(json.dumps(book, ensure_ascii=False))
pdf = folder / "Lina.pdf"
rep = M.render(book, pdf, base=folder, work=folder / "rendu")
ok(rep["pages"] == 21 and not rep["problemes_rendu"], "PDF de lecture : 21 pages (dédicace), police du parcours")
fab = P.fabrication_files(book, folder, pdf, 1, "Lina"); ap = fab.pop("apercus")
P.finaliser(folder, book, pdf, 1, {"titre": book["title"], "pages": 21, "mineurs": [], "cout": 0}, ap)
db.update(oid, job_id=job, pdf=pdf.name, titre=book["title"], statut="expediee")
import fitz
ok(len(fitz.open(folder / "impression_interieur.pdf")) == 24, "intérieur d'impression : 24 pages (dédicace en page 2)")

st = c.get(f"/api/mon-livre/{pid}", headers=H).get_json()
ok(st["etat"]["etat"] == "pret" and len(st["pages"]) == 18 and st["credit"]["montant"] == 990, "Mon livre : prêt, 18 pages, crédit de 9,90 €")
ok(c.get(st["pdf"]).status_code == 200 and c.get(st["couverture"]).status_code == 200, "PDF et images servis avec le jeton")
ok(c.get(f"/api/mon-livre/{pid}/livre.pdf").status_code == 404, "PDF sans jeton : 404")

# correction d'une page : nouvelle version, images inchangées, v1 conservée
pages = list(st["pages"]); pages[2] = "Lina regarde la mer. Le bateau danse sur l'eau. « On y va ! » dit-elle en riant."
r = c.post(f"/api/mon-livre/{pid}/textes", json={"pages": pages}, headers=H).get_json()
st2 = c.get(f"/api/mon-livre/{pid}", headers=H).get_json()
ok(r.get("version") == 2 and st2["pages"][2] == pages[2] and st2["doubles"] == st["doubles"] and (folder / "livre.json").exists() and json.loads((folder / "livre.json").read_text())["pages"][2]["text"] != pages[2],
   "correction d'une page : version 2, images inchangées, version 1 conservée")
trop = list(pages); trop[0] = " ".join(["mot"] * 200)
ok(c.post(f"/api/mon-livre/{pid}/textes", json={"pages": trop}, headers=H).status_code == 400, "texte trop long pour la page : refusé")
r = c.post(f"/api/mon-livre/{pid}/correction-image", json={"double_page": 3, "demande": "Ses cheveux devraient être roux"}, headers=H).get_json()
ok(r["restantes"] == 1, "demande de retouche d'illustration enregistrée (limite affichée)")

# livre relié avec déduction
dv = c.post(f"/api/mon-livre/{pid}/devis-relie", json={"quantite": 1, "pays": "FR"}, headers=H).get_json()
ok(dv["deduction"] == 990 and dv["port"] == 790 and dv["total"] == 2790 - 990 + 790, "devis relié : 27,90 − 9,90 + 7,90 = 25,80 €")
dv3 = c.post(f"/api/mon-livre/{pid}/devis-relie", json={"quantite": 3, "pays": "FR"}, headers=H).get_json()
ok(dv3["deduction"] == 990 and dv3["total"] == 3 * 2790 - 990 + 990, "3 exemplaires : déduction appliquée une seule fois")
adr = {"nom": "Alex Test", "adresse1": "1 rue du Port", "code_postal": "75001", "ville": "Paris", "pays": "FR", "telephone": "0601020304"}
ok(c.post(f"/api/mon-livre/{pid}/commander-relie", json={"quantite": 1, "adresse": adr, "cgv": True}, headers=H).status_code == 400, "commande reliée sans validation du contenu : refusée")
r = c.post(f"/api/mon-livre/{pid}/commander-relie", json={"quantite": 2, "adresse": adr, "cgv": True, "valide": True}, headers=H).get_json()
nid = r["id"]; on = db.get(nid)
ok(on["montant"] == 2 * 2790 - 990 + 990 and on["quantite"] == 2 and on["job_id"].endswith("-p" + nid), "commande reliée : 2 exemplaires, montant serveur, fichier figé")
gel = A.OUT / on["job_id"]
import fabrication as F
ok(F.est_finalise(gel) and json.loads((gel / "livre.json").read_text())["pages"][2]["text"] == pages[2], "version figée = version relue (v2), finalisée")
# double usage de la déduction : seconde commande pendant que la première est réservée
r2 = c.post(f"/api/mon-livre/{pid}/commander-relie", json={"quantite": 1, "adresse": adr, "cgv": True, "valide": True}, headers=H).get_json()
ok(db.get(r2["id"])["montant"] == 2790 + 790, "deuxième commande simultanée : pas de seconde déduction")
B.confirm_paid(nid)
with db._db() as cx:
    cr = dict(cx.execute("select * from credits where projet_id=?", (pid,)).fetchone())
ok(cr["statut"] == "utilise" and cr["commande_papier"] == nid and db.get(nid)["statut"] == "a_verifier", "paiement relié confirmé : déduction consommée, commande à vérifier")
# correction APRÈS la commande reliée : le fichier envoyé ne change pas
pages[4] = "Une autre phrase toute neuve pour Lina, qui rit très fort sur le pont du bateau."
c.post(f"/api/mon-livre/{pid}/textes", json={"pages": pages}, headers=H)
ok(json.loads((gel / "livre.json").read_text())["pages"][4]["text"] != pages[4], "correction ultérieure : le fichier de la commande reliée ne change pas")
dv = c.post(f"/api/mon-livre/{pid}/devis-relie", json={"quantite": 1, "pays": "FR"}, headers=H).get_json()
ok(dv["deduction"] == 0 and dv["credit_deja_utilise"], "après usage : plus de déduction")
# session expirée : crédit libéré (autre projet)
ok(PC.credit_de(pid)["statut"] == "utilise", "crédit utilisé une seule fois")

# anciennes commandes et produits intacts
oc = c.post("/api/commandes", json={"prenom": "Léo", "age": "5", "theme": "La peur du noir", "univers": "La jungle",
     "commande": {"formule": "pack3", "email": "a@b.fr", "cgv": True, "adresse": adr}})
ok(oc.status_code == 200 and db.get(oc.get_json()["id"])["formule"] == "pack3", "ancien créateur : commande de pack inchangée")
ok(c.get(f"/mon-livre/{pid}").status_code == 404 and c.get(f"/mon-livre/{pid}?j={J}").status_code == 200, "page Mon livre protégée par le jeton")
ok(PC.admin_stats()["achats_numeriques"] >= 1, "statistiques : achats numériques comptés")

# retouche publiée par l'admin : nouvelle version avec UNE image changée
with db._db() as cx:
    corr = dict(cx.execute("select * from corrections where projet_id=?", (pid,)).fetchone())
fold, bk, vv = PC.livre_courant(PC.get(pid))
shutil.copy(fold / bk["spreads"][0], fold / f"spread-3-retouche-{corr['id']}.png")
with db._lock, db._db() as cx:
    cx.execute("update corrections set statut='a_valider', fichier=? where id=?", (f"spread-3-retouche-{corr['id']}.png", corr["id"]))
r = c.post(f"/admin/api/corrections/{corr['id']}/publier").get_json()
st3 = c.get(f"/api/mon-livre/{pid}", headers=H).get_json()
ok(r["version"] == vv + 1 and "retouche" in st3["doubles"][2] and st3["doubles"][1] == st["doubles"][1], "retouche publiée : seule la double page 3 change, nouvelle version")
ok("retouche" not in json.dumps(json.loads((gel / "livre.json").read_text())), "retouche : la commande reliée déjà passée garde son fichier")
# ---------------- tarif actuel : livre imprimé payé directement (ce que propose le configurateur), e-book en option
r = c.post("/api/projets", json={"donnees": d, "etape": "recap"}).get_json()
pid2, J2 = r["id"], r["jeton"]; H2 = {"X-Projet-Jeton": J2}
c.put(f"/api/projets/{pid2}", json={"donnees": d, "etape": "recap"}, headers=H2)
q = c.post(f"/api/projets/{pid2}/devis", json={"pays": "FR"}, headers=H2).get_json()
ok(q["total"] == paiement.total("livre", "FR") == 2790 + 790, f"devis livre imprimé : {q['total']} = 27,90 + 7,90 (tarif actuel)")
q = c.post(f"/api/projets/{pid2}/devis", json={"pays": "FR", "ebook": True}, headers=H2).get_json()
ok(q["total"] == paiement.total("livre", "FR", ebook=True), "devis avec e-book en option : même calcul que l'ancien créateur")
ok(c.post(f"/api/projets/{pid2}/acheter", json={"email": "t@exemple.fr", "cgv": True}, headers=H2).status_code == 400, "livre imprimé sans adresse : refusé")
ok(c.post(f"/api/projets/{pid2}/acheter", json={"email": "t@exemple.fr", "cgv": True, "adresse": adr, "ebook": True}, headers=H2).status_code == 400, "e-book en option sans renonciation : refusé")
r = c.post(f"/api/projets/{pid2}/acheter", json={"email": "t@exemple.fr", "cgv": True, "adresse": adr}, headers=H2).get_json()
o2 = db.get(r["id"])
ok(o2["formule"] == "livre" and o2["montant"] == paiement.total("livre", "FR") and o2["adresse"]["ville"] == adr["ville"], "commande livre imprimé : formule livre, montant et adresse")
started = []
orig = B.start_book
B.start_book = lambda b, auto=False, reprise=False: started.append(b)
B.confirm_paid(o2["id"])
B.start_book = orig
with db._db() as cx:
    n2 = cx.execute("select count(*) from credits where projet_id=?", (pid2,)).fetchone()[0]
ok(started == [o2["id"]] and n2 == 0 and PC.get(pid2)["statut"] == "generation", "paiement : fabrication lancée, aucune déduction créée")
st = c.get(f"/api/mon-livre/{pid2}", headers=H2).get_json()
ok(st["papier_inclus"] and not st["pdf_ouvert"], "Mon livre : livre imprimé inclus, pas de PDF sans l'option")
ok(c.post(f"/api/mon-livre/{pid2}/commander-relie", json={}, headers=H2).status_code == 409 and c.post(f"/api/mon-livre/{pid2}/textes", json={}, headers=H2).status_code == 409,
   "livre imprimé déjà commandé : pas de relié avec déduction ni de correction en libre-service")

pa = c.get("/livre-personnalise-par-age").get_data(as_text=True)
ok([a["cle"] for a in cat["ages"]] == ["0-2", "3-5", "6-9", "10+"] and all(a["nom"] + " :" in pa and f"{a['mots'][0]} à {a['mots'][1]} mots" in pa for a in cat["ages"]), "âges : la page « par âge » dit la même chose que le configurateur")

for a_ in cat["ages"]:                                 # chaque tranche va jusqu'au formulaire de fabrication (aucun appel payant)
    f_, e_ = PC.formulaire({"id": pid, "donnees": dict(d, age_lecteur=a_["cle"])})
    ok(not e_ and f_["parcours"]["age_lecteur"] == a_["cle"] and P.word_range(5, {"histoire": {"parcours": f_["parcours"]}}) == tuple(a_["mots"]), f"âge {a_['nom']} : longueur des textes transmise à la fabrication")
cr = c.get("/creer").get_data(as_text=True)
ok(all(f"'{a['cle']}': '" in cr for a in cat["ages"]) and "${a.mots[0]} à ${a.mots[1]} mots par page" in cr and "a.emoji" not in cr and 'href="/livre-personnalise-par-age" target="_blank"' in cr, "/creer : effet de chaque âge, sans emoji, lien vers la page « par âge »")
ok(c.get("/").get_data(as_text=True).split("<footer")[0].count('href="/livre-personnalise-par-age"') == 2 and 'href="/livre-personnalise-par-age">voir' in c.get("/livre-personnalise-enfant").get_data(as_text=True), "accueil et page livre : lien vers la page « par âge »")
ok("Idéal de 3 à 8 ans".lower()[1:] in c.get("/").get_data(as_text=True) and "idéaux de 3 à 8 ans" in pa and "idéaux de 3 à 8 ans" in cr, "âges : cible principale 3 à 8 ans annoncée partout")

# prix livré et feuilletage (accueil et pages) : toujours calculés avec la grille du paiement
import seo
px = seo.prix_livre(); acc = c.get("/").get_data(as_text=True)
ok(px["livre_total"] == seo._eur(paiement.FORMULES["livre"]["prix"] + paiement.frais_port("livre", "FR")) and px["livre_total"] + " livré" in acc and "__PX_" not in acc, "accueil : prix livré calculé, aucun repère oublié")
ok('href="#feuilleter">Feuilleter un exemple' in acc and 'name="genre" value="fille"' in acc, "accueil : feuilleter un exemple, à côté du bouton de création")
for s_ in seo.PAGES:
    h = c.get("/" + s_).get_data(as_text=True)
    ok((px["livre_total"] + " livré" in h) == (seo.PRODUIT_DE.get(s_) == "livre") and ("class=\"btn ghost\" href=\"/" in h) == (s_ in seo.FEUILLETER), f"/{s_} : prix livré et feuilletage là où il faut")

# lot 3 : parcours sans photo jusqu'à l'aperçu (fabrication de l'image remplacée : aucun appel IA), entrées et icônes
import apercu, re
r = c.post("/api/projets", json={"donnees": {"heros": {"genre": "garcon"}}, "etape": "age"}).get_json()
pid3, H3 = r["id"], {"X-Projet-Jeton": r["jeton"]}
d_av = {"age_lecteur": "0-2", "theme": "emotions", "sujet": "peur_noir", "message": "courage", "style": "gouache", "police": "conte", "cherche": "non", "langue": "fr",
        "heros": {"prenom": "Testo", "age": "6", "genre": "garcon", "voie": "avatar", "avatar": {"genre": "garcon", "peau": "p2", "coiffure": "court", "couleur_cheveux": "chatain", "yeux": "marron",
                  "lunettes": "aucune", "taches": "non", "tenue": "tshirt", "couleur_tenue": "jaune"}}, "personnages": [], "evenements": {"types": [], "texte": ""}, "dedicace": {"de": "", "texte": ""}}
c.put(f"/api/projets/{pid3}", json={"donnees": d_av, "etape": "recap"}, headers=H3)
v = c.post(f"/api/projets/{pid3}/verifier", json={}, headers=H3).get_json()
f3, _ = PC.formulaire(PC.get(pid3))
ok(v["ok"] and f3["parcours"]["photo_heros"] is None and f3["age"] == "6" and f3["parcours"]["mots"] == [8, 16], "sans photo : avatar accepté, âge du héros (6 ans) distinct de l'âge du lecteur (0 à 2 ans)")
vus, vrai_run, vrai_env = [], apercu._run, apercu.lancer_form
apercu._run = lambda pid_, *a: (vus.append(pid_), Image.new("RGB", (64, 64)).save(apercu.fichier(pid_).with_name("apercu.jpg")), apercu._maj(pid_, statut="pret"))
apercu.lancer_form = lambda A_, form_, vis_: apercu._lancer(A_, form_, {}, vis_)
a3 = c.post(f"/api/projets/{pid3}/apercu", json={}, headers=H3).get_json(); time.sleep(.5)
apercu._run, apercu.lancer_form = vrai_run, vrai_env
ok(vus == [a3.get("id")] and c.get("/api/apercu/" + a3["id"]).get_json()["statut"] == "pret" and c.get(f"/api/apercu/{a3['id']}/image.jpg").status_code == 200, "sans photo : l'aperçu de couverture se lance et s'affiche (image simulée)")
sujets = {s["cle"] for t in cat["themes"] for s in t["sujets"]}
suite = dict(re.findall(r"(leo|noe|mila): \['(\w+)', 'Créer", acc))
ok(suite == {"leo": "peur_noir", "noe": "espace", "mila": "ocean"} and set(suite.values()) <= sujets, "exemples : chaque livre mène à un sujet qui existe")
ok(not re.search("[\U0001F000-\U0001FAFF\u2728\u270F]", cr) and ".emoji" not in cr and all(f"    {k['cle']}: '<" in cr or f"ICO.{k['cle']} =" in cr for k in cat["themes"] + cat["messages"]), "/creer : aucun emoji, une icône par thème et par valeur")
ok(acc.count("Photo facultative : un avatar suffit") == 2 and "q.get('genre')" in cr and "la photo est facultative" in cr, "photo facultative annoncée près des boutons, choix fille/garçon repris")
for s_ in seo.PAGES:
    h = c.get("/" + s_).get_data(as_text=True); vieux = "?" in seo.PAGES[s_]["cta"][1]
    if seo.PRODUIT_DE.get(s_) == "livre":
        ok(("Aucune photo demandée : un avatar" in h) == vieux and ("Photo facultative : un avatar" in h) != vieux, f"/{s_} : mention photo conforme au créateur ouvert")
ok('id="pasApas"' in c.get("/creer?formule=livre").get_data(as_text=True), "/creer?formule=livre : lien vers le parcours pas à pas")

# lot 4 : liens secondaires vers le pas à pas et les packs, boutons principaux inchangés
PAP = '<a{}href="/creer">Personnaliser pas à pas (âge du lecteur, photo facultative)</a>'
c1 = acc.split('id="formules"')[1].split("<h3>3 livres</h3>")[0]
ok('href="/creer?formule=livre">Créer ce livre</a>' in c1 and PAP.format(' class="pas-a-pas" ') in c1 and acc.count("Personnaliser pas à pas (") == 1, "accueil, carte 1 livre : bouton inchangé, lien pas à pas dessous")
for s_ in seo.PAGES:
    h = c.get("/" + s_).get_data(as_text=True); n = int(s_ == "livre-personnalise-enfant")
    ok(h.count(PAP.format(" ")) == n and h.count('<a href="/#formules">Plusieurs livres ? Voir les packs</a>') == n, f"/{s_} : liens secondaires " + ("présents" if n else "absents"))
ok('class="btn" href="/creer?formule=livre">Créer son avatar gratuitement</a>' in c.get("/livre-personnalise-enfant").get_data(as_text=True), "page livre : bouton principal inchangé")
ok("if (cible) cible.scrollIntoView()" in acc and "!bouge && !retour" in acc, "accueil : un lien vers une rubrique retombe juste après l'arrivée des cartes")

# lot 5 : carte 6 livres, prix à l'unité et économie lisibles sur le bleu nuit
def lum(h):
    v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]; v = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in v]
    return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]
clair, fond = re.search(r"\.formule\.phare \.f-prix span \{ color:(#\w{6})", acc), re.findall(r"--nuit:(#\w{6})", acc)[-1]
ok(bool(clair) and ".formule.phare { background:var(--nuit)" in acc and (lum(clair[1]) + .05) / (lum(fond) + .05) >= 4.5, "accueil, carte 6 livres : prix à l'unité contrasté (4,5:1 au moins)")

# correction A : anniversaire, l'âge à fêter est repris tel que saisi ; anciennes commandes et créateur d'origine inchangés
def age_fabrique(form_, cree=None):
    vus_, garde = [], (B.db.get, B.load_book, B.enfant_du_livre, A.start_job, B.db.update, B.db.assign_volume, B.fabrication.est_finalise)
    o_ = {"id": "tstage", "job_id": None, "origine": "tstage", "formule": "ebook", "numero": 1, "univers": None, "cree": cree or time.time(), "tentatives": 0}
    B.db.get, B.load_book, B.enfant_du_livre = (lambda i_: dict(o_)), (lambda i_: (dict(form_), [])), (lambda o2: None)
    A.start_job, B.db.update, B.db.assign_volume = (lambda j_, f_, *a, **k: vus_.append(f_)), (lambda *a, **k: None), (lambda i_: 1)
    try: B._start_book("tstage")
    finally: B.db.get, B.load_book, B.enfant_du_livre, A.start_job, B.db.update, B.db.assign_volume, B.fabrication.est_finalise = garde
    return vus_[0]["age"]
def form_age(age, sujet="anniversaire", fete=True):
    t_ = next(x["cle"] for x in cat["themes"] if any(y["cle"] == sujet for y in x["sujets"]))
    d_ = PC.nettoyer({**d_av, "theme": t_, "sujet": sujet, "heros": {**d_av["heros"], "age": age, "age_fete": fete}})
    f_, e_ = PC.formulaire({"id": pid3, "donnees": d_}); assert f_, e_
    return f_
vieux_ = time.time() - 400 * 86400
ok([age_fabrique(form_age(x)) for x in ("1", "6", "17")] == ["1", "6", "17"] and age_fabrique(form_age("6"), vieux_) == "6", "anniversaire : âge à fêter repris tel quel, même refabriqué un an après")
ok(age_fabrique(form_age("6", fete=False)) == "7", "anniversaire : commande d'avant la correction (âge actuel) inchangée, un an de plus")
ok(age_fabrique(form_age("6", "peur_noir")) == "6" and form_age("6", "peur_noir")["parcours"]["age_fete"] is False, "autre sujet : âge inchangé")
ok(age_fabrique({"prenom": "Testo", "age": "6", "univers": "Mon anniversaire"}) == "7", "créateur d'origine : un an de plus, inchangé")

# correction B : 0 à 2 ans, la consigne « 2 phrases très courtes » part vraiment dans la demande d'histoire
def consigne_story(tranche):
    vus_, vrai = [], P.G._chat_json
    def faux(system, user, **k): vus_.append(system); raise RuntimeError("arrêt du test")
    P.G._chat_json = faux
    pc_ = {"age_lecteur": tranche, "mots": C_.par_cle(C_.ages(), tranche)["mots"], "consigne_age": C_.par_cle(C_.ages(), tranche)["pour_histoire"]} if tranche else {}
    try: P.storyboard({"prenom": "Testo", "age": "1", "personnages": [{"id": "heros", "nom": "Testo", "type": "enfant", "role": "héros"}], "histoire": {"univers": "", "parcours": pc_}})
    except RuntimeError: pass
    finally: P.G._chat_json = vrai
    return vus_[0]
import catalogue as C_
s02 = consigne_story("0-2")
ok("soit 2 phrases très courtes" in s02 and "8 à 16 mots" in s02 and "3 ou 4 phrases courtes" not in s02, "0 à 2 ans : 2 phrases très courtes, sans consigne contraire")
ok(all("soit 3 ou 4 phrases courtes" in consigne_story(x) for x in ("3-5", "6-9", "10+", None)), "autres tranches et créateur d'origine : consigne inchangée")

# rallongement des pages trop courtes : 2 phrases très courtes pour les 0 à 2 ans, rien d'autre ne change
def rallonge(tranche, gauche, reponse="mot " * 10, deja=None):
    vus_, vrai = [], P.G._chat_json
    def faux(system, user, **k): vus_.append(system); return {"pages": [{"id": 1, "left": reponse, "right": ""}]}
    pc_ = {"age_lecteur": tranche, "mots": C_.par_cle(C_.ages(), tranche)["mots"]} if tranche else {}
    snap_ = {"prenom": "Testo", "age": "1", "personnages": [], "histoire": {"parcours": pc_}}
    b_ = {"spreads": [{"id": 1, "leftText": gauche, "rightText": "mot " * 40, "scene": "a garden"}], **({"_rallonge": deja} if deja else {})}
    P.G._chat_json = faux
    try: return P.pages_courtes(b_, snap_), P.rallonger(b_, snap_), vus_[0], P.word_range("1", snap_)
    finally: P.G._chat_json = vrai
_, b_, s_, _ = rallonge("0-2", "Miaou fait chat")
ok("8 à 16 mots : 2 phrases très courtes, au présent" in s_ and "3 ou 4" not in s_ and "6 à 12" not in s_, "rallongement 0 à 2 ans : 2 phrases très courtes, 8 à 16 mots, sans consigne contraire")
ok(b_["spreads"][0]["texte_livre"] == {"left": ("mot " * 10).strip()} and b_["spreads"][0]["leftText"] == "Miaou fait chat", "rallongement 0 à 2 ans : page courte remplacée, texte d'origine gardé")
for tr_ in ("3-5", "6-9", "10+", None):
    _, _, s_, (lo_, hi_) = rallonge(tr_, "mot")
    ok(s_ == P.RALLONGE_SYSTEM.format(age="1", lo=lo_, hi=hi_) and "3 ou 4 phrases courtes (6 à 12 mots)" in s_, f"rallongement, lecteur {tr_ or 'non précisé (créateur d origine)'} : consigne inchangée")
ok([bool(rallonge("0-2", "mot " * n)[0]) for n in (4, 5, 8, 16)] == [True, False, False, False], "rallongement 0 à 2 ans : déclenché sous 5 mots seulement")
ok(not rallonge("0-2", "mot", deja="1 pages rallongées")[0], "rallongement : jamais une deuxième fois")
ok("texte_livre" not in rallonge("0-2", "mot", "mot " * 30)[1]["spreads"][0], "rallongement 0 à 2 ans : réponse trop longue refusée, ancien texte gardé")

# correction C : réécriture depuis l'admin, longueur et consigne selon le lecteur (pas le héros)
def consigne_reecriture(tranche, age_heros, saisi=None):
    dos, vus_, garde = Path(tempfile.mkdtemp()), [], (P._chat_ecriture, P._images_livre, P.modele_reecriture)
    pc_ = {"age_lecteur": tranche, "mots": C_.par_cle(C_.ages(), tranche)["mots"]} if tranche else {}
    (dos / "instantane.json").write_text(json.dumps({"prenom": "Testo", "age": age_heros, "personnages": [], "histoire": {"parcours": pc_}}), encoding="utf-8")
    (dos / "livre.json").write_text(json.dumps({"title": "T", "pages": []}), encoding="utf-8")
    def faux(system, texte, *a): vus_.append((system, json.loads(texte)["age"])); raise RuntimeError("arrêt du test")
    P._chat_ecriture, P._images_livre, P.modele_reecriture = faux, (lambda *a: []), (lambda: None)
    try: P.reecrire(dos, "", saisi)
    except RuntimeError: pass
    finally: P._chat_ecriture, P._images_livre, P.modele_reecriture = garde
    return vus_[0]
for tr_, ag_, mots_, cle_ in (("0-2", "6", "8 à 16", "bebe"), ("3-5", "9", "20 à 32", "petit"), ("6-9", "2", "30 à 44", "grand"), ("10+", "4", "38 à 52", "grand"), (None, "6", "26 à 38", "grand"), (None, "1", "14 à 24", "bebe")):
    s_, a_ = consigne_reecriture(tr_, ag_)
    ok(f"{mots_} mots" in s_ and P.CONSIGNES_AGE[cle_] in s_ and a_ == ag_, f"réécriture : lecteur {tr_ or 'non précisé'}, héros de {ag_} ans -> {mots_} mots")
s_, a_ = consigne_reecriture("0-2", "6", "7")
ok("8 à 16 mots" in s_ and a_ == "7", "réécriture pas à pas : l'âge saisi dans l'admin change le héros, pas la longueur")

# lot 6 : étiquette « Notre conseil » lisible sur le framboise
etiq, framb = re.search(r"\.formule\.phare \.etiq \{ background:var\(--framboise\); color:(#\w{6})", acc), re.findall(r"--framboise:(#\w{6})", acc)[-1]
ok(bool(etiq) and (lum(framb) + .05) / (lum(etiq[1]) + .05) >= 5, "accueil, carte 6 livres : étiquette « Notre conseil » contrastée (5:1 au moins)")

# lot 7 : page émotions, H1 qui annonce le sujet et lien descriptif dans la carte « Le thème » de l'accueil
emo = c.get("/livre-emotions-enfant").get_data(as_text=True)
h1s = [re.sub(r"<[^>]+>", "", h).strip() for h in re.findall(r"<h1[^>]*>(.*?)</h1>", emo, re.S)]
ok([h.replace("&#39;", "'").replace("\xa0", " ").replace("&nbsp;", " ") for h in h1s] == ["Peur du noir, colère, émotions : un livre dont il est le héros"], "page émotions : H1 unique qui annonce le sujet")
carte = re.search(r"<b>Le thème</b>.*?</li>", acc, re.S)
ok(bool(carte) and '<a href="/livre-emotions-enfant">Voir le livre sur la peur du noir et les émotions</a>' in carte[0], "accueil, carte « Le thème » : lien vers la page émotions")

# lot 8 : liens descriptifs vers les pages doudou et anniversaire, dans des sections existantes de l'accueil
carte = re.search(r"<b>Ses compagnons</b>.*?</li>", acc, re.S)
ok(bool(carte) and '<a href="/livre-doudou-personnalise">Découvrir le livre avec son doudou</a>' in carte[0], "accueil, carte « Ses compagnons » : lien vers la page doudou")
occ = re.search(r'id="fetes".*?</section>', acc, re.S)
ok(bool(occ) and """<p class="lien-occ"><a href="/livre-anniversaire-personnalise">Découvrir le livre d'anniversaire personnalisé</a></p>""" in occ[0], "accueil, occasions : lien vers la page anniversaire")
ok(all(c.get(u).status_code == 200 for u in ("/livre-doudou-personnalise", "/livre-anniversaire-personnalise")), "pages doudou et anniversaire : réponse 200")

# lot 9 : pages calendrier et cahier, prix seul et total livré sous le premier bouton, calculés comme au paiement
import paiement as PAY_, seo as SEO_, calendrier as CAL_, datetime as DT_
for u_, q_, nom_ in (("/calendrier-personnalise-enfant", "calendrier", "Calendrier seul"), ("/cahier-coloriage-personnalise", "coloriage", "Cahier seul")):
    h_ = c.get(u_).get_data(as_text=True); tete_ = re.search(r'<section class="tete">.*?</section>', h_, re.S)[0]
    e_ = lambda n: f"{n / 100:.2f}".replace(".", ",") + " €"
    prix_, port_, total_ = PAY_.FORMULES[q_]["prix"], PAY_.frais_port(q_, "FR"), PAY_.total(q_, "FR")
    ok(prix_ + port_ == total_ and f"<b>{e_(total_)} livré</b> en France métropolitaine, hors options" in tete_ and f"{nom_} {e_(prix_)} + livraison {e_(port_)}." in tete_, f"{u_} : prix seul et total livré identiques au paiement")
    ok(f'href="/creer?produit={q_}"' in tete_ and tete_.index("/creer?produit=") < tete_.index("prix-p"), f"{u_} : prix sous le premier bouton, lien vers le parcours inchangé")
    ok(("12 mois à partir du mois de votre choix" in tete_) == (q_ == "calendrier"), f"{u_} : mention du premier mois sur le calendrier seulement")
    garde_ = PAY_.FORMULES[q_]["prix"]; PAY_.FORMULES[q_]["prix"] = 1234
    try: ok(SEO_.prix_extra(q_)["prix"] == "12,34 €", f"{u_} : le prix suit la grille")
    finally: PAY_.FORMULES[q_]["prix"] = garde_
dbs_ = CAL_.debuts_possibles(DT_.date(2026, 12, 30))
ok(dbs_[0] == "2027-01" and len(dbs_) == 14 and all(len(CAL_.mois_du_calendrier(d)) == 12 for d in dbs_), "calendrier : premier mois futur au choix, toujours 12 mois")

# suivi : le créateur pas à pas est relié à la source de trafic (étapes, paiement, pas de double compte)
import suivi as SV_, pilotage as PI_, time as TM_
V_ = "ab" * 12
c.set_cookie("mhm-mesure", "oui")                         # visiteur ayant accepté la mesure d'audience
c.post("/api/p", json={"v": V_, "e": "visite", "r": "https://www.exemple-source.fr/x", "u": ""})
av_ = PI_.calculer(1)
q_ = c.post("/api/projets", json={"donnees": d, "etape": "recap"}).get_json(); HQ_ = {"X-Projet-Jeton": q_["jeton"]}
for e_ in ("enfant", "compagnons", "commande"): c.post("/api/p", json={"v": V_, "e": e_, "r": "", "u": ""})
with db._lock, db._db() as x_: x_.execute("update projets set cree=? where id=?", (PI_.LIAISON_CREATEUR + 1, q_["id"]))
ap_ = PI_.calculer(1)
ok(ap_["creations_commencees"] - av_["creations_commencees"] == 1 and ap_["creations_terminees"] - av_["creations_terminees"] == 1, "pilotage : une création du livre comptée une seule fois")
adr_ = {"nom": "Test Fictif", "adresse1": "1 rue du Test", "code_postal": "75001", "ville": "Paris", "pays": "FR", "telephone": "0600000000"}
def achat_(v):
    n_ = c.post("/api/projets", json={"donnees": d, "etape": "recap"}).get_json()
    return c.post(f"/api/projets/{n_['id']}/acheter", json={"v": v, "formule": "livre", "email": "test@example.com", "adresse": adr_, "cgv": True}, headers={"X-Projet-Jeton": n_["jeton"]})
r_ = achat_(V_); o_ = (r_.get_json() or {}).get("id")
ok(r_.status_code == 200 and SV_.origine_commande(o_) == "exemple-source.fr", "achat du livre : commande rattachée à la source du visiteur")
s_ = PI_.calculer(1)["sources"]["exemple-source.fr"]
ok(s_["visiteurs"] == 1 and s_["paiement"] == 1, "pilotage : paiement du livre compté dans sa source")
ok(achat_("n'importe quoi").status_code == 200 and achat_(None).status_code == 200, "achat du livre : identifiant de suivi absent ou invalide, sans effet sur la commande")
src_ = c.get("/creer").get_data(as_text=True)
ok("v: window.parcoursId ? parcoursId() : ''" in src_ and src_.count("noterPalier();") == 2, "/creer : étapes et paiement reliés au suivi interne")

# lot 10 : étape du héros, message d'erreur dans la barre du bouton (toujours à l'écran) et premier champ manquant amené à l'écran
ok(src_.count("m.id = 'herr'; m.setAttribute('role', 'alert'); $('actions').prepend(m);") == 1 and 'id="herr"' not in src_, "/creer : message d'erreur du héros au-dessus du bouton")
ok("if (validerHeros()) suivant(); else montrerManque();" in src_ and "(pointer: coarse)" in src_, "/creer : Continuer amène au premier champ manquant, sans ouvrir le clavier au doigt")
ok(all(x_ in src_ for x_ in ("'son prénom'", "'son âge (0 à 17 ans)'", "'fille ou garçon'", "'avatar ou photo'", "'la photo'", "'Il manque : '")), "/creer : libellés d'erreur du héros inchangés")

# refus du suivi interne : rien d'enregistré sans accord, commande inchangée
import affiliation as AF_, hashlib as HL_
AF_._init()
with db._lock, db._db() as x_:
    x_.execute("insert or ignore into affilies values ('aft','Test','p@example.com','TESTAF',10,0,1,'jt',0,'')")
    x_.execute("insert or replace into relances (cle, envoye, email, sujet) values ('cmd:testrl', 1, 'x@example.com', 's')")
def etat_():
    with db._db() as x_:
        return {t: [tuple(r) for r in x_.execute(f"select * from {t} order by 1,2,3")] for t in ("parcours", "etapes_stats", "affil_clics")} | {
            "clic": [r[0] for r in x_.execute("select clic from relances where cle='cmd:testrl'")], "la": sorted(SV_.EN_LIGNE)}
def tout_(v, ip):
    """Toutes les entrées possibles d'une statistique facultative, puis une commande."""
    h = {"X-Forwarded-For": ip}
    for e in ("visite", "enfant", "compagnons", "commande", "apercu"): c.post("/api/p", json={"v": v, "e": e, "r": "https://autre.example/", "u": "?promo=TESTAF"}, headers=h)
    c.post("/api/la", json={"v": v, "p": "/creer"}, headers=h); c.post("/api/parcours/etape", json={"etape": "theme"}, headers=h)
    c.get("/p/TESTAF", headers=h)
    t = SV_.hmac.new(SV_._secret(), b"rl:cmd:testrl", HL_.sha256).hexdigest()[:16]
    ok(c.get(f"/rl?c=cmd:testrl&t={t}&u=/compte").headers["Location"].endswith("/compte"), "lien de rappel : redirection conservée")
    n = c.post("/api/projets", json={"donnees": d, "etape": "recap"}, headers=h).get_json(); hj = {"X-Projet-Jeton": n["jeton"], **h}
    c.put(f"/api/projets/{n['id']}", json={"donnees": d, "etape": "style"}, headers=hj)
    r = c.post(f"/api/projets/{n['id']}/acheter", json={"v": v, "formule": "livre", "email": "test@example.com", "adresse": adr_, "cgv": True}, headers=hj)
    return r.status_code, db.get(r.get_json()["id"])
montants_ = []
for nom_, val_, v_, ip_ in (("aucun choix", None, "c1" * 12, "9.9.9.1"), ("refus", "non", "c2" * 12, "9.9.9.2"), ("valeur inconnue", "x", "c3" * 12, "9.9.9.3")):
    c.delete_cookie("mhm-mesure")
    if val_: c.set_cookie("mhm-mesure", val_)
    a_ = etat_(); st_, o_ = tout_(v_, ip_); b_ = etat_(); montants_.append(o_["montant"])
    ok(a_ == b_, f"{nom_} : aucune visite, étape, présence, source ni clic enregistrés, même avec un identifiant envoyé de force")
    ok(st_ == 200 and o_["statut"] == "attente_paiement" and SV_.origine_commande(o_["id"]) is None, f"{nom_} : commande créée, sans rattachement")
c.set_cookie("mhm-mesure", "oui"); a_ = etat_(); st_, o_ = tout_("c4" * 12, "9.9.9.4"); b_ = etat_(); montants_.append(o_["montant"])
ok(all(a_[k] != b_[k] for k in a_) and SV_.origine_commande(o_["id"]) == "autre.example" and len(b_["affil_clics"]) - len(a_["affil_clics"]) == 1, "accord : tout est mesuré, clic partenaire compté une seule fois")
c.set_cookie("mhm-mesure", "non"); st_, o_ = tout_("c4" * 12, "9.9.9.4"); d_ = etat_()
ok(d_ == b_ and SV_.origine_commande(o_["id"]) is None, "accord puis refus : plus rien n'est ajouté, l'historique reste tel quel")
ok(len(set(montants_)) == 1, "même montant de commande avec ou sans accord")
pr_ = PI_.calculer(1); ok((pr_["conversion_visiteur_commande_pct"] or 0) <= 100, "pilotage : conversion sur les visiteurs mesurés")
cf_ = c.get("/confidentialite").get_data(as_text=True)
ok("Avant votre accord, ou si vous refusez, rien de cela n'est enregistré" in cf_ and "améliorer le site : intérêt légitime" not in cf_ and 'id="cookies"' in cf_, "confidentialité : texte à jour")
ok(all("mesureChoix" in c.get(u).get_data(as_text=True) for u in ("/", "/creer", "/creer/autres-creations", "/compte", "/tarifs", "/housses-de-porte", "/cgv", "/confidentialite")), "lien « Cookies » sur toutes les pages")

# housses de porte : nouvelles commandes suspendues (30/12/2026), catalogue conservé, autres ventes intactes
import housses as HO_
nb_ = lambda: db._db().execute("select count(*) from commandes").fetchone()[0]
adr_ = {"nom": "Test Fictif", "adresse1": "1 rue du Test", "code_postal": "75001", "ville": "Paris", "pays": "FR", "telephone": "0600000000"}
cat_ = HO_.catalogue()["decors"]; g_ = c.get("/housses-de-porte").get_data(as_text=True)
ok(len(cat_) == 6 and all(f"/housses-de-porte/{x['slug']}" in g_ for x in cat_) and HO_.MSG_SUSPENDU in g_ and "29,90 €" in g_, "housses : galerie, 6 décors, prix et message de suspension")
fs_ = [c.get(f"/housses-de-porte/{x['slug']}") for x in cat_]; ft_ = [f.get_data(as_text=True) for f in fs_]
ok(all(f.status_code == 200 for f in fs_) and all(HO_.MSG_SUSPENDU in t and "29,90 €" in t and "id='nom'" in t for t in ft_), "housses : 6 fiches accessibles, prix et aperçu du prénom gardés")
ok(not any(x in t for t in ft_ + [g_] for x in ("id='payer'", "id='commande'", "MadeToOrder", "jours ouvrés")), "housses : ni formulaire, ni bouton de paiement, ni délai annoncé")
hc_ = {"decor": cat_[0]["id"], "prenom": "", "couleur": "conseil", "email": "test@example.com", "cgv": True, "adresse": adr_}
api_, conf_, appels_ = paiement._api, paiement.configured, []
def faux_(*a, **k): appels_.append(a); return {"id": "cs_test_x", "url": "https://exemple.invalid/x", "status": "open"}
paiement._api, paiement.configured = faux_, lambda: True
import commandes as db
ho_ = "abcdef012345"; db.create(id=ho_, formule="housse", email="test@example.com", adresse=adr_, statut="attente_paiement", montant=paiement.total("housse", "FR"), origine=ho_, numero=1, titre="Housse fictive")
(B.STORE / ho_).mkdir(parents=True, exist_ok=True); (B.STORE / ho_ / "livre.json").write_text(json.dumps({"form": {"prenom": "", "formule": "housse", "housse": {"decor": cat_[0]["id"], "nom_decor": cat_[0]["nom"], "prenom": "", "couleur": "conseil", "couleur_hex": None}}, "guides": {}, "apercus": {}, "lignes": []}), encoding="utf-8")
import suivi as SU_
n_ = nb_(); r1_ = c.post("/api/housses/commande", json=hc_); r2_ = c.post("/api/commandes", json={"commande": {"formule": "housse", "email": "test@example.com", "cgv": True, "adresse": adr_}})
r3_ = c.get(f"/reprendre/{ho_}?j={SU_.jeton(ho_)}")
ok(r1_.status_code == r2_.status_code == 409 and r1_.get_json()["erreur"] == HO_.MSG_SUSPENDU and r2_.get_json()["suspendu"], "housses : commande refusée par les deux adresses du serveur")
ok(r3_.status_code == 302 and r3_.location.endswith("/housses-de-porte"), "housses : pas de paiement rouvert depuis un lien de reprise")
ok(nb_() == n_ and not appels_ and db.get(ho_)["statut"] == "attente_paiement", "housses : aucune commande créée, aucun appel Stripe, commande existante inchangée")
HO_.COMMANDES_OUVERTES = True; r4_ = c.post("/api/housses/commande", json=hc_); f4_ = c.get(f"/housses-de-porte/{cat_[0]['slug']}").get_data(as_text=True); HO_.COMMANDES_OUVERTES = False
ok(r4_.status_code == 200 and len(appels_) == 1 and "id='payer'" in f4_ and HO_.MSG_SUSPENDU not in f4_, "housses : suspension réversible (Stripe simulé)")
paiement._api, paiement.configured = api_, conf_
B.confirm_paid(ho_)
for _ in range(50):
    if db.get(ho_)["statut"] == "housse_a_commander": break
    time.sleep(.2)
ok(db.get(ho_)["statut"] == "housse_a_commander" and c.get(f"/api/housses/commande/{ho_}").get_json()["statut"] == "payee", "housses : une commande existante payée suit son cours")
ok("Commandes temporairement suspendues" in c.get("/tarifs").get_data(as_text=True), "tarifs : suspension indiquée, prix gardé")

print("\nÉCHECS :", FAILS if FAILS else "aucun"); sys.exit(1 if FAILS else 0)
