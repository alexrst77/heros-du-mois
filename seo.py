# -*- coding: utf-8 -*-
"""Pages d'atterrissage pour Google : une page par recherche (livre personnalisé, Noël, anniversaire, doudou, calendrier…).

Chaque page a son titre, sa description, son H1, un vrai contenu (ce qu'on reçoit, comment ça marche, questions) et des liens vers
la création et vers les autres pages. Aucun avis, aucun chiffre inventé ; les prix affichés viennent de la grille du paiement (`prix_livre`)."""
import functools
from pathlib import Path
import os, re, json, time
from html import escape
from flask import Blueprint, Response, request

bp = Blueprint("seo", __name__)
MAJ = "2026-12-28"        # date de dernière modification du contenu (sitemap)


def base():
    return (os.getenv("PUBLIC_URL") or request.host_url).rstrip("/")


IA = ("Les illustrations sont créées avec l'intelligence artificielle à partir de l'avatar que vous composez, puis vérifiées et "
      "retravaillées par notre équipe page par page avant l'impression : ce qui ne va pas est refait.")

PAGES = {
    "livre-personnalise-enfant": dict(
        titre="Livre personnalisé dont il est le héros",
        desc="Un vrai livre illustré dont votre enfant est le héros, avec son prénom, son doudou et ses animaux. Avatar ou photo facultative, couverture rigide, livré chez vous.",
        h1="Le livre personnalisé où votre enfant est le héros",
        kicker="Livre personnalisé enfant",
        intro="Son prénom, son visage dessiné d'après l'avatar que vous composez, son doudou, son chat ou son chien : tout le monde a sa place dans une vraie histoire illustrée, imprimée et reliée, que vous lisez ensemble le soir.",
        image=("/static/vitrine/photo_04.webp", "Un livre personnalisé Mon Héros du Mois tenu à deux mains"),
        cta=("Créer son avatar gratuitement", "/creer?formule=livre"),
        sections=[
            ("Un vrai livre, pas un simple prénom collé", [
                "Dans beaucoup de livres « personnalisés », seul le prénom change. Ici, l'histoire est écrite pour votre enfant : son âge, ses compagnons, le thème que vous choisissez et l'univers de l'aventure.",
                "<ul><li>18 pages d'histoire illustrées, dans un livre de 24 pages</li><li>Couverture rigide, format carré de 21,6 cm</li><li>Des phrases adaptées à l'âge du lecteur, à lire à voix haute. Idéal de 3 à 8 ans (<a href=\"/livre-personnalise-par-age\">voir selon l'âge</a>)</li><li>Son doudou et jusqu'à trois animaux, ses frères et sœurs s'il le souhaite</li></ul>"]),
            ("Avec un avatar, ou une photo si vous préférez", [
                "Vous composez son avatar en quelques minutes : coiffure, couleur des cheveux et des yeux, teint, lunettes, tenue. Vous voyez le résultat en direct, et c'est lui qui sert de modèle aux illustrations : aucune photo n'est nécessaire.",
                "Vous pouvez aussi <a href=\"/livre-personnalise-photo\">utiliser une photo</a> : elle sert seulement de modèle à l'illustrateur, n'est jamais imprimée dans le livre, et elle est effacée automatiquement après la fabrication."]),
            ("Un thème qui lui parle", [
                "La peur du noir, l'arrivée d'un petit frère, la rentrée, les émotions, le partage, ou simplement une aventure pour rire : vous choisissez le thème, et l'univers où il part (la forêt enchantée, l'espace, le fond de la mer, les dinosaures, les pirates…)."]),
            ("Comment c'est fait", [IA, "Vous voyez gratuitement l'aperçu de sa couverture avant de payer. Le livre est ensuite imprimé par Lulu, imprimeur professionnel, et livré chez vous en 7 à 15 jours ouvrés."]),
        ],
        faq=[("Pour quel âge ?", "Le livre est idéal de 3 à 8 ans. Il existe aussi en version tout-petits (0 à 2 ans, textes très courts) et 10 ans et plus : vous choisissez l'âge du lecteur, qui règle la longueur des textes, le vocabulaire et la complexité de l'histoire."),
             ("Faut-il envoyer une photo ?", "Non. Vous composez son avatar sur le site. La photo est une option, pour ceux qui le souhaitent."),
             ("Peut-on commander plusieurs livres ?", "Oui : chaque livre a son propre thème et son propre univers, avec le même héros. Ils sont imprimés et expédiés ensemble, dans un seul colis."),
             ("Existe-t-il une version à lire sur tablette ?", "Oui, le livre existe aussi en e-book (PDF), seul ou en plus du livre imprimé.")],
        liens=["livre-doudou-personnalise", "livre-personnalise-noel", "livre-anniversaire-personnalise", "livre-emotions-enfant"]),

    "livre-personnalise-noel": dict(
        titre="Livre personnalisé de Noël pour enfant",
        desc="Un livre de Noël où votre enfant vit la magie de Noël avec son doudou et ses animaux. Illustré, relié, livré chez vous. [NOEL_DESC]",
        h1="Un livre de Noël dont votre enfant est le héros",
        kicker="Cadeau de Noël personnalisé",
        intro="Sous le sapin, un livre qui parle de lui : votre enfant, son doudou et ses animaux vivent la magie de Noël dans une histoire illustrée, imprimée et reliée à son prénom.",
        image=("/static/vitrine/univ/noel.webp", "Illustration de l'univers « La magie de Noël » d'un livre personnalisé"),
        cta=("Créer son livre de Noël", "/creer?fete=noel"),
        sections=[
            ("[NOEL_TITRE]", [
                "Chaque livre est créé après votre commande, relu par notre équipe, puis imprimé et expédié. [NOEL_PHRASE]"]),
            ("Ce que contient le livre", [
                "<ul><li>Une histoire de Noël écrite pour son âge, avec son prénom</li><li>Ses compagnons : son doudou, ses animaux, ses frères et sœurs</li><li>18 pages illustrées, couverture rigide</li><li>Votre petit mot imprimé au dos si c'est un cadeau</li></ul>"]),
            ("À offrir avec le reste de son univers", [
                "Avec le même avatar, vous pouvez ajouter son <a href=\"/calendrier-personnalise-enfant\">calendrier de l'année</a> et son <a href=\"/cahier-coloriage-personnalise\">cahier de coloriage</a> : tout part dans le même colis."]),
            ("Comment c'est fait", [IA]),
        ],
        faq=[("Peut-on l'offrir de la part des grands-parents ?", "Oui : cochez « C'est pour offrir », indiquez de la part de qui et un petit mot, imprimé au dos du livre."),
             ("Jusqu'à quand commander pour Noël ?", "[NOEL_FAQ]"),
             ("Le livre parle-t-il seulement de Noël ?", "Oui, l'histoire se passe pendant les fêtes. Vous pouvez aussi commander d'autres aventures dans d'autres univers, avec le même héros.")],
        liens=["cadeau-personnalise-enfant", "livre-personnalise-enfant", "calendrier-personnalise-enfant"]),

    "livre-anniversaire-personnalise": dict(
        titre="Livre d'anniversaire personnalisé",
        desc="Pour son anniversaire, un livre illustré dont il est le héros : son prénom, son âge, son doudou et ses animaux. Couverture rigide, livré chez vous.",
        h1="Un livre d'anniversaire où il est le héros de sa fête",
        kicker="Cadeau d'anniversaire",
        intro="Pour ses 3, 5 ou 7 ans, une histoire où c'est lui qu'on fête : son prénom, son âge, son doudou et ses animaux, dans un vrai livre illustré à garder.",
        image=("/static/vitrine/univ/anniversaire.webp", "Illustration de l'univers « Mon anniversaire » d'un livre personnalisé"),
        cta=("Créer son livre d'anniversaire", "/creer?fete=anniversaire"),
        sections=[
            ("Une histoire pour son âge", [
                "Indiquez sa date d'anniversaire : l'histoire est écrite pour l'âge qu'il aura, avec des phrases à sa mesure, à lire à voix haute."]),
            ("Un cadeau qu'on garde", [
                "Couverture rigide, 18 pages illustrées, son prénom sur la couverture. Si c'est un cadeau, votre petit mot est imprimé au dos du livre."]),
            ("Les fêtes de toute l'année", [
                "Il existe aussi une formule de six livres de fête : son anniversaire et cinq fêtes que vous choisissez (Noël, Pâques, Halloween, la galette des rois, le Nouvel An chinois, Hanoukka, Diwali, l'Aïd…)."]),
            ("Comment c'est fait", [IA]),
        ],
        faq=[("Combien de temps pour le recevoir ?", "7 à 15 jours ouvrés après la commande : pensez-y au moins trois semaines avant la fête."),
             ("Peut-on y mettre son doudou ?", "Oui : son doudou a un nom et devient un vrai personnage de l'histoire, comme ses animaux.")],
        liens=["livre-personnalise-enfant", "cadeau-personnalise-enfant", "livre-doudou-personnalise"]),

    "livre-doudou-personnalise": dict(
        titre="Livre personnalisé avec son doudou",
        desc="Son doudou, son chien ou son chat deviennent les compagnons de son aventure dans un livre illustré personnalisé. Sans photo, livré chez vous.",
        h1="Son doudou et ses animaux, héros de son histoire",
        kicker="Livre avec son doudou",
        intro="Le lapin tout râpé qu'il emmène partout, le chat de la maison, le chien du week-end : dans ses livres, ils ont un nom, une couleur, une place dans l'aventure. Et ils peuvent même être le héros du livre.",
        image=("/static/vitrine/photo_08.webp", "Un livre ouvert illustré, l'enfant et son ours en peluche dans l'espace"),
        cta=("Composer son équipe", "/creer"),
        sections=[
            ("Son doudou, tel qu'il est", [
                "Lapin, ours, chat, chien ou éléphant : vous choisissez le type, la couleur et l'accessoire (nœud, écharpe), et vous lui donnez son vrai nom. Dans l'histoire, il reste une peluche : il accompagne l'enfant, il ne devient pas un animal vivant."]),
            ("Jusqu'à trois animaux", [
                "Chat, chien (labrador, berger australien, bouledogue français, jack russell…), lapin, hamster, oiseau, tortue ou poisson, avec sa couleur, son pelage et son collier. Vous pouvez aussi ajouter un frère ou une sœur."]),
            ("Le héros du livre, c'est vous qui choisissez", [
                "Par défaut, l'enfant est le héros et ses compagnons l'accompagnent. Mais vous pouvez faire de son doudou ou de son chien le héros de l'aventure."]),
            ("Comment c'est fait", [IA]),
        ],
        faq=[("Faut-il une photo du doudou ?", "Non, vous le composez sur le site en choisissant son type, sa couleur et son accessoire."),
             ("Combien de compagnons au maximum ?", "Son doudou, plus quatre compagnons au total entre les animaux (trois au plus) et les frères et sœurs (deux au plus).")],
        liens=["livre-personnalise-enfant", "livre-emotions-enfant", "cadeau-personnalise-enfant"]),

    "livre-emotions-enfant": dict(
        titre="Livre enfant : peur du noir et émotions",
        desc="Un livre personnalisé pour accompagner votre enfant : peur du noir, colère, arrivée d'un petit frère, rentrée, propreté. Il est le héros de l'histoire.",
        h1="Peur du noir, colère, émotions : un livre dont il est le héros",
        kicker="Livres pour accompagner",
        intro="Quand l'enfant se reconnaît dans le héros, il entre plus facilement dans l'histoire. Choisissez le sujet qu'il vit en ce moment : l'histoire l'aborde avec douceur, à sa hauteur.",
        image=("/static/vitrine/photo_03.webp", "Un parent et son enfant lisent ensemble un livre illustré"),
        cta=("Choisir le thème de son livre", "/creer"),
        sections=[
            ("Les thèmes proposés", [
                "<ul><li>La peur du noir, les cauchemars, dormir dans son grand lit</li><li>Les émotions, gérer la colère, la confiance en soi</li><li>L'arrivée d'un petit frère ou d'une petite sœur</li><li>La rentrée à l'école, le premier jour à la crèche, oser se faire des amis</li><li>Devenir propre, dire au revoir à la tétine, se brosser les dents</li><li>Aller chez le médecin ou le dentiste, un déménagement, quand papa et maman se séparent</li><li>Ou simplement une aventure pour rire</li></ul>"]),
            ("Un mot pour nous", [
                "À la commande, vous pouvez nous dire ce qu'il vit en ce moment (« il a peur des bruits de la nuit, mais adore chanter ») : l'histoire en tient compte."]),
            ("Comment c'est fait", [IA, "Ces livres ne remplacent pas l'avis d'un professionnel : ce sont des histoires pour en parler ensemble, le soir."]),
        ],
        faq=[("Peut-on combiner un thème et un univers ?", "Oui : par exemple la peur du noir dans une forêt enchantée, ou la rentrée chez les dinosaures."),
             ("Peut-on commander plusieurs thèmes ?", "Oui, un livre par thème, avec le même héros. Les livres d'une commande partent dans le même colis.")],
        liens=["livre-personnalise-enfant", "livre-doudou-personnalise"]),

    "calendrier-personnalise-enfant": dict(
        titre="Calendrier personnalisé pour enfant",
        desc="Un calendrier mural où votre enfant, son doudou et ses animaux illustrent chaque mois. Son anniversaire et vos dates de famille imprimés. Spirale, 28 × 22 cm.",
        h1="Le calendrier de son année, illustré avec lui",
        kicker="Calendrier personnalisé",
        intro="La neige en janvier, les flaques d'avril, la plage en juillet, les feuilles d'automne : chaque mois, votre enfant et ses compagnons dans une illustration de saison, avec son anniversaire et vos dates de famille sur la grille.",
        image=("/static/vitrine/cal_photo_1.webp", "Un enfant tient son calendrier personnalisé à son prénom"),
        cta=("Créer son calendrier", "/creer?produit=calendrier"),
        sections=[
            ("Ce que contient le calendrier", [
                "<ul><li>12 mois illustrés avec votre enfant, son doudou et ses animaux</li><li>Format paysage 28 × 22 cm, reliure à spirale, à accrocher</li><li>Le premier mois de votre choix : janvier, ou n'importe quel mois à venir</li><li>Son mois d'anniversaire devient sa fête illustrée, et le jour J est marqué</li><li>Les jours fériés, les fêtes que vous cochez et vos dates de famille imprimés sur la grille</li></ul>"]),
            ("Seul ou avec ses livres", [
                "Le calendrier se commande seul, ou en plus de ses livres et de son <a href=\"/cahier-coloriage-personnalise\">cahier de coloriage</a> : même avatar, même colis."]),
            ("Comment c'est fait", [IA]),
        ],
        faq=[("Peut-on ajouter les anniversaires de la famille ?", "Oui, jusqu'à 15 dates de famille (anniversaire de Mamie, rentrée, vacances…), qui reviennent chaque année à la même date."),
             ("Pour quelle année ?", "Il couvre les 12 mois qui suivent le premier mois que vous choisissez.")],
        liens=["cahier-coloriage-personnalise", "cadeau-personnalise-enfant", "livre-personnalise-noel"]),

    "cahier-coloriage-personnalise": dict(
        titre="Cahier de coloriage personnalisé",
        desc="30 pages de coloriages et de jeux où votre enfant est le héros : coloriages à son prénom, coloriages magiques, points à relier, labyrinthes.",
        h1="Le cahier de coloriage dont il est le héros",
        kicker="Coloriage personnalisé",
        intro="Astronaute, pompier, pirate, à la plage ou à Noël : votre enfant, son doudou et ses animaux dessinés au trait, prêts à colorier, avec un titre à son prénom sur chaque page.",
        image=("/static/vitrine/colo_photo_1.webp", "Un cahier de coloriage personnalisé ouvert, avec des crayons"),
        cta=("Créer son cahier", "/creer?produit=coloriage"),
        sections=[
            ("30 pages de coloriages et de jeux", [
                "<ul><li>18 coloriages que vous choisissez parmi près de 70 idées</li><li>5 coloriages magiques (une couleur par numéro)</li><li>3 points à relier, 2 labyrinthes, un dessin à terminer, une page « Dessine ton doudou »</li><li>Une page « Ce cahier appartient à » et une page de solutions</li></ul>"]),
            ("Fait pour les feutres", [
                "Grand format 21,6 × 27,9 cm à spirale, imprimé au recto seulement : les feutres ne traversent pas sur le dessin suivant."]),
            ("Comment c'est fait", [IA, "Les jeux (labyrinthes, points à relier, coloriages magiques) sont construits et vérifiés par programme : chaque labyrinthe a bien une solution."]),
        ],
        faq=[("À partir de quel âge ?", "Les dessins ont de grandes zones à colorier ; les labyrinthes et les points à relier s'adaptent à l'âge de l'enfant."),
             ("Peut-on choisir les pages ?", "Oui, ou garder notre sélection variée, ou compléter au hasard.")],
        liens=["calendrier-personnalise-enfant", "cadeau-personnalise-enfant", "livre-personnalise-enfant"]),


    "livre-grand-frere-grande-soeur": dict(
        titre="Livre grand frère, grande sœur",
        desc="Un bébé arrive ? Offrez à l'aîné un livre dont il est le héros, qui parle de son nouveau rôle de grand frère ou de grande sœur. Illustré et relié.",
        h1="Un livre pour l'aîné qui devient grand frère ou grande sœur",
        kicker="Arrivée d'un bébé",
        intro="Quand un bébé arrive, tout le monde pense à lui. L'aîné, lui aussi, mérite d'être au centre de l'histoire : un livre où il est le héros, qui parle avec douceur de ce qui change et de la place qu'il garde.",
        image=("/static/vitrine/photo_05.webp", "Un livre personnalisé ouvert sur une double page illustrée"),
        cta=("Créer son livre de grand frère ou grande sœur", "/creer"),
        sections=[
            ("Une histoire pour ce qu'il vit", [
                "Choisissez le thème « L'arrivée d'un petit frère ou d'une petite sœur ». L'histoire parle des émotions de l'aîné, de la jalousie qui peut venir, de la fierté et de tout ce qu'il pourra montrer au bébé, sans jamais lui faire la leçon.",
                "À la commande, un petit mot nous aide à coller à votre situation : le prénom du bébé, la date prévue, ce que l'aîné attend avec impatience."]),
            ("Le bébé dans l'histoire ?", [
                "Vous pouvez ajouter le petit frère ou la petite sœur à son équipe : l'aîné reste le héros du livre."]),
            ("Un vrai livre à garder", [
                "<ul><li>18 pages illustrées, couverture rigide</li><li>Son doudou et ses animaux dans l'aventure</li><li>Votre petit mot imprimé au dos si c'est un cadeau</li></ul>"]),
            ("Comment c'est fait", [IA]),
        ],
        faq=[("À offrir avant ou après la naissance ?", "Les deux fonctionnent : avant, pour préparer l'aîné ; à la naissance, pour qu'il ait lui aussi son cadeau."),
             ("Faut-il une photo ?", "Non, vous composez son avatar sur le site. Une photo peut servir de modèle si vous le souhaitez, elle n'est jamais imprimée.")],
        liens=["livre-emotions-enfant", "livre-doudou-personnalise", "cadeau-personnalise-enfant"]),

    "livre-paques-personnalise": dict(
        titre="Livre personnalisé de Pâques pour enfant",
        desc="Une chasse aux œufs dont votre enfant est le héros, avec son doudou et ses animaux. Un livre illustré personnalisé pour Pâques, livré chez vous.",
        h1="Un livre de Pâques dont votre enfant est le héros",
        kicker="Cadeau de Pâques",
        intro="Une chasse aux œufs dans un jardin en fleurs, avec son doudou et ses animaux : à Pâques, offrez-lui une histoire qui parle de lui plutôt qu'un chocolat de plus.",
        image=("/static/vitrine/univ/paques.webp", "Illustration de l'univers « La chasse aux œufs de Pâques » d'un livre personnalisé"),
        cta=("Créer son livre de Pâques", "/creer?fete=paques"),
        sections=[
            ("Ce que contient le livre", [
                "<ul><li>Une histoire de Pâques écrite pour son âge, avec son prénom</li><li>Ses compagnons : son doudou, ses animaux, ses frères et sœurs</li><li>18 pages illustrées, couverture rigide</li></ul>"]),
            ("Pensez au délai", [
                "Chaque livre est créé après la commande, vérifié et retravaillé, puis imprimé : comptez 7 à 15 jours ouvrés. Commandez au moins trois semaines avant Pâques."]),
            ("Toutes les fêtes de l'année", [
                "La formule des six livres de fête réunit son anniversaire et cinq fêtes de votre choix : Pâques, Noël, Halloween, la galette des rois, le carnaval, le Nouvel An chinois, Hanoukka, Diwali, l'Aïd…"]),
            ("Comment c'est fait", [IA]),
        ],
        faq=[("Peut-on commander pour plusieurs enfants ?", "Oui, un avatar et une commande par enfant."),
             ("Le livre parle-t-il de religion ?", "Non, l'histoire reste sur la fête de famille : la chasse aux œufs, le printemps, le partage.")],
        liens=["livre-personnalise-noel", "livre-anniversaire-personnalise", "cadeau-personnalise-enfant"]),

    "livre-personnalise-par-age": dict(
        titre="Livre personnalisé selon l'âge",
        desc="Un livre personnalisé écrit pour l'âge de votre enfant : phrases courtes pour les petits, plus d'histoire pour les grands. Quatre niveaux de lecture.",
        h1="Un livre personnalisé écrit pour son âge",
        kicker="Par âge",
        intro="Nos livres sont idéaux de 3 à 8 ans, et existent aussi pour les tout-petits et les 10 ans et plus. Vous choisissez l'âge du lecteur : la longueur des textes, le vocabulaire et la complexité de l'histoire s'adaptent. Les illustrations restent grandes et pleines de détails à chercher, à tout âge.",
        image=("/static/vitrine/photo_03.webp", "Un parent et son enfant lisent ensemble un livre illustré"),
        cta=("Créer son livre", "/creer"),
        sections=[
            ("0 à 2 ans : des textes très courts", [
                "Environ 8 à 16 mots par page, en plus grands caractères : une seule action, des mots du quotidien, des sons à répéter. À lire par un adulte."]),
            ("3 à 5 ans : une aventure simple et rassurante", [
                "Environ 20 à 32 mots par page : un seul problème à résoudre, des dialogues courts, des émotions nommées simplement. C'est aussi l'âge des thèmes qui accompagnent : la peur du noir, l'arrivée d'un bébé, l'école."]),
            ("6 à 9 ans : plus d'histoire", [
                "Environ 30 à 44 mots par page : des rebondissements, un peu d'humour, des dialogues vivants. À lire avec lui, ou à lui laisser lire tout seul."]),
            ("10 ans et plus : un récit plus construit", [
                "Environ 38 à 52 mots par page : un suspense doux, des personnages plus nuancés, un vocabulaire plus riche."]),
            ("Comment c'est fait", [IA]),
        ],
        faq=[("Et si son anniversaire arrive bientôt ?", "Indiquez l'âge qu'il aura le jour où vous lui offrirez le livre."),
             ("Mon enfant ne sait pas encore lire, est-ce adapté ?", "Oui, les histoires sont écrites pour être lues à voix haute par un adulte.")],
        liens=["livre-personnalise-enfant", "idees-histoires", "livre-emotions-enfant"]),
    "cadeau-personnalise-enfant": dict(
        titre="Cadeau personnalisé pour enfant",
        desc="Un cadeau personnalisé où l'enfant est le héros : livre illustré, calendrier, cahier de coloriage, gourde, tasse, sac à dos. Un seul avatar, sans photo.",
        h1="Un cadeau personnalisé où l'enfant est le héros",
        kicker="Idées cadeaux",
        intro="Composez son avatar une fois, avec son doudou et ses animaux : il devient le héros de ses livres, de son calendrier, de son cahier de coloriage et de ses objets de tous les jours. Pour Noël, un anniversaire, ou sans occasion.",
        image=("/static/vitrine/photo_10.webp", "Plusieurs livres personnalisés Mon Héros du Mois"),
        cta=("Créer son avatar gratuitement", "/creer"),
        sections=[
            ("Toutes les idées, avec le même héros", [
                "<ul><li><a href=\"/livre-personnalise-enfant\">Ses livres d'aventures</a> : une vraie histoire illustrée, couverture rigide</li><li><a href=\"/calendrier-personnalise-enfant\">Son calendrier</a> : 12 mois illustrés avec lui</li><li><a href=\"/cahier-coloriage-personnalise\">Son cahier de coloriage</a> : 30 pages de coloriages et de jeux</li><li>Sa gourde, sa tasse émaillée, son sac à dos, illustrés à son prénom</li></ul>"]),
            ("Offert de votre part", [
                "Cochez « C'est pour offrir » : votre nom et votre petit mot sont imprimés au dos des créations. Les livres, le calendrier et le cahier partent ensemble dans un seul colis."]),
            ("Pour les occasions", [
                "Un <a href=\"/livre-personnalise-noel\">livre de Noël</a>, un <a href=\"/livre-anniversaire-personnalise\">livre d'anniversaire</a>, ou des histoires pour l'accompagner dans <a href=\"/livre-emotions-enfant\">ce qu'il vit en ce moment</a>."]),
            ("Comment c'est fait", [IA]),
        ],
        faq=[("Faut-il une photo de l'enfant ?", "Non, son avatar suffit : vous le composez sur le site en quelques minutes. Pour le livre, une photo peut servir de modèle si vous préférez."),
             ("Peut-on tout recevoir en une fois ?", "Les livres, le calendrier et le cahier arrivent dans un même colis ; les objets arrivent dans un colis à part, dans les mêmes délais.")],
        liens=["livre-personnalise-noel", "livre-anniversaire-personnalise", "calendrier-personnalise-enfant", "cahier-coloriage-personnalise"]),
}

def _eur(c):
    return f"{c / 100:.2f}".replace(".", ",") + " €"


def prix_livre():
    """Prix du livre relié, de sa livraison en France métropolitaine, du total livré et du PDF : calculés par les mêmes fonctions que le paiement."""
    import paiement as P
    livre, port = P.FORMULES["livre"]["prix"], P.frais_port("livre", "FR")
    return {"livre": _eur(livre), "port": _eur(port), "livre_total": _eur(livre + port), "pdf": _eur(P.PRIX_EBOOK)}


# Pages du calendrier et du cahier : (nom affiché devant le prix, précision sous le prix)
PRIX_EXTRA = {"calendrier": ("Calendrier seul", "12 mois à partir du mois de votre choix."),
              "coloriage": ("Cahier seul", "")}


def prix_extra(quoi):
    """Prix du calendrier ou du cahier commandé seul, sa livraison en France métropolitaine et le total : mêmes fonctions que le paiement."""
    import paiement as P
    prix, port = P.FORMULES[quoi]["prix"], P.frais_port(quoi, "FR")
    return {"prix": _eur(prix), "port": _eur(port), "total": _eur(prix + port)}


# Pages avec un accès au feuilletage de l'accueil : (livre ouvert à l'arrivée ou None = le choix des trois livres, texte du bouton)
FEUILLETER = {"livre-anniversaire-personnalise": (None, "Feuilleter un exemple"),
              "livre-emotions-enfant": ("leo", "Feuilleter « Léo », sur la peur du noir"),
              "livre-doudou-personnalise": ("noe", "Feuilleter « Noé » et son ours en peluche")}


def _bouton_feuilleter(slug):
    if slug not in FEUILLETER:
        return ""
    livre, texte = FEUILLETER[slug]
    return f'<a class="btn ghost" href="/{"?exemple=" + livre if livre else ""}#feuilleter">{escape(texte)}</a>'


def _liens_second(slug):
    """Page livre : le parcours pas à pas et les packs, en liens discrets. Le bouton principal ne change pas."""
    if slug != "livre-personnalise-enfant":
        return ""
    return ('<p class="liens-2"><a href="/creer">Personnaliser pas à pas (âge du lecteur, photo facultative)</a>'
            '<a href="/#formules">Plusieurs livres ? Voir les packs</a></p>')


def _sous_cta(slug):
    """Sous le bouton principal : prix livré (pages du livre), et ce qu'on voit gratuitement avant de payer."""
    gratuit = "Gratuit pour commencer, sans inscription. Vous voyez sa couverture avant de payer."
    quoi = PRODUIT_DE.get(slug)
    if quoi in PRIX_EXTRA:
        x, (nom, note) = prix_extra(quoi), PRIX_EXTRA[quoi]
        return (f'<p class="prix-p"><b>{x["total"]} livré</b> en France métropolitaine, hors options<span>{nom} {x["prix"]} + livraison {x["port"]}.'
                f'{" " + note if note else ""}</span></p><p class="ia-l">{gratuit}</p>')
    if quoi != "livre":
        return f'<p class="ia-l">{gratuit}</p>'
    x = prix_livre()
    photo = "Aucune photo demandée : un avatar suffit. " if "?" in PAGES[slug]["cta"][1] else "Photo facultative : un avatar suffit. "   # « ? » : créateur d'origine, sans photo
    gratuit = photo + gratuit
    if slug in FEUILLETER:
        gratuit = photo + "Les livres à feuilleter sont des exemples. L'aperçu de sa couverture à lui est gratuit, sans inscription, avant de payer."
    return (f'<p class="prix-p"><b>{x["livre_total"]} livré</b> en France métropolitaine, hors options<span>Livre relié {x["livre"]} + livraison {x["port"]}. '
            f'Version PDF seule : {x["pdf"]}, envoyée par e-mail.</span></p><p class="ia-l">{gratuit}</p>')


def _port_lignes(g):
    """Frais de livraison, lus dans la grille de prix (une seule source pour /tarifs et /livraison)."""
    return [("1 livre, un calendrier ou un cahier seul", _eur(g["port_fr"]["1"])), ("2 à 5 livres", _eur(g["port_fr"]["3"])),
            ("6 livres et plus", "offerte"), ("E-book seul", "par e-mail, sans frais"),
            ("La Réunion", "prix réel de l'envoi, sans marge, affiché avant le paiement"),
            ("Belgique, Luxembourg, Monaco", "+ " + _eur(g["supplement_pays"]["BE"])), ("Suisse", "+ " + _eur(g["supplement_pays"]["CH"]))]


def _livraison():
    import paiement as P
    g = P.grille()
    t = "<table class='t'>" + "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in _port_lignes(g)) + "</table>"
    return [("Les délais", ["<ul><li><b>Livres, calendrier, cahier de coloriage</b> : comptez 7 à 15 jours ouvrés après la commande. Ce délai comprend la création, "
                            "la vérification et les retouches par notre équipe, l'impression, puis l'expédition.</li>"
                            "<li><b>Objets</b> (gourde, tasse, sac à dos) : fabriqués par un atelier partenaire, ils arrivent dans un colis à part, dans les mêmes délais.</li>"
                            "<li><b>E-book</b> : envoyé par e-mail sous 48 h, avec un lien de téléchargement (aussi dans « Mon compte »).</li>"
                            "<li><b>Pour Noël</b> : [NOEL_FAQ]</li></ul>"]),
            ("Les frais de livraison", [t, "Un seul colis pour les livres, le calendrier et le cahier de coloriage d'une même commande. Les objets ont la livraison comprise dans leur prix. "
                                           "Le montant exact de la livraison s'affiche toujours avant le paiement."]),
            ("Où livrons-nous ?", ["France métropolitaine, La Réunion, Belgique, Luxembourg, Suisse et Monaco.",
                                   "Pour La Réunion : livres, calendrier et cahier de coloriage (pas encore les objets). Vous payez le prix réel de l'envoi chez notre imprimeur, sans marge "
                                   "et sans livraison offerte ; le délai est plus long qu'en métropole. Des taxes locales (octroi de mer) peuvent être demandées à la réception."]),
            ("Suivre son colis", ["Dès l'expédition, le numéro de suivi est disponible dans <a href=\"/compte\">« Mon compte »</a>."]),
            ("Colis abîmé, défaut, retours", ["Livre abîmé ou défaut d'impression : envoyez-nous une photo dans les 30 jours <a href=\"/#contact\">via le formulaire</a>, "
                                              "nous le réimprimons sans frais.",
                                              "Chaque création étant personnalisée, il n'y a pas de droit de rétractation ni de retour (voir les <a href=\"/cgv\">conditions de vente</a>)."])]


def _tarifs():
    import housses
    import paiement as P
    g = P.grille(); F = g["formules"]
    lignes = lambda rows: "<table class='t'>" + "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in rows) + "</table>"
    livres = [("1 livre", _eur(F["livre"]["prix"])), (f"3 livres ({_eur(F['pack3']['prix_livre'])} le livre)", _eur(F["pack3"]["prix"])),
              (f"6 livres ({_eur(F['pack6']['prix_livre'])} le livre)", _eur(F["pack6"]["prix"])), (f"12 livres ({_eur(F['pack12']['prix_livre'])} le livre)", _eur(F["pack12"]["prix"])),
              ("Les 6 livres de fête", _eur(F["fetes"]["prix"]))]
    livres += [(f"Grand livre A4, {v['livres']} histoires", _eur(v["prix"])) for k, v in sorted(F.items()) if v.get("grand")]
    ebook = [("E-book (PDF) seul", _eur(g["ebook"]["seul"])), ("E-book en plus d'un livre imprimé", _eur(g["ebook"]["ajout"]) + " par livre")]
    autres = [("Calendrier seul", _eur(g["calendrier"]["seul"])), ("Calendrier avec une autre création", _eur(g["calendrier"]["ajout"])),
              ("Cahier de coloriage seul", _eur(g["coloriage"]["seul"])), ("Cahier de coloriage avec une autre création", _eur(g["coloriage"]["ajout"]))]
    autres += [(v["nom"] + ", livraison comprise", _eur(v["prix"])) for v in g["objets"].values()]
    autres += [("<a href='/housses-de-porte'>Housse de porte personnalisée</a> (+ livraison " + _eur(g["housse"]["port"]) + " en France, colis à part)" + ("" if housses.COMMANDES_OUVERTES else "<br>Commandes temporairement suspendues"), _eur(g["housse"]["prix"]))]
    port = _port_lignes(g)
    return [("Ses livres d'aventures", [lignes(livres), "Couverture rigide, 18 pages illustrées. Les livres d'une commande partent ensemble, dans un seul colis."]),
            ("E-book", [lignes(ebook), "Le PDF à lire sur tablette ou téléphone, envoyé par e-mail. Vous pourrez commander la version imprimée plus tard, sans recréer le livre."]),
            ("Calendrier, cahier de coloriage et objets", [lignes(autres)]),
            ("Livraison en France", [lignes(port), "Un seul colis pour les livres, le calendrier et le cahier ; les objets arrivent dans un colis à part, livraison comprise."]),
            ("Ce qui est compris", ["Création de l'avatar, aperçu de sa couverture avant de payer, création des illustrations, vérification et retouches par notre équipe, impression et reliure. Paiement sécurisé par Stripe, en une seule fois, sans abonnement."])]


def _avis():
    import avis
    l = sorted(avis.publies(), key=lambda a: a["date"], reverse=True)
    if not l:
        return [("Les premiers avis arrivent", ["Nous débutons : les avis publiés ici sont uniquement ceux de clients ayant reçu leur commande, avec leurs photos. Nous n'en inventons aucun. "
                                                 "En attendant, vous pouvez <a href=\"/#feuilleter\">feuilleter nos livres</a> et voir sa couverture gratuitement avant de commander."])]
    r = avis.resume()
    cartes = "".join(f"<figure class='av'><div class='et' aria-label='{a['note']} étoiles sur 5'>{'★' * a['note']}{'☆' * (5 - a['note'])}</div>"
                     + "".join(f"<img src='/avis-photo/{p}' alt='Photo du livre reçu' loading='lazy'>" for p in a.get("photos", [])[:2])
                     + f"<blockquote>{escape(a['texte'])}</blockquote><figcaption>{escape(a['nom'])} · {a['date'][8:10]}/{a['date'][5:7]}/{a['date'][:4]}</figcaption></figure>" for a in l)
    return [(f"{r['nombre']} avis vérifiés · {str(r['moyenne']).replace('.', ',')}/5", ["<div class='avs'>" + cartes + "</div>",
            "Avis vérifiés : seuls les clients ayant reçu leur commande peuvent laisser un avis, via un lien personnel. Tous les avis sont publiés, positifs comme négatifs, sauf s'ils sont hors sujet, injurieux ou contiennent des données personnelles."])]


def _idees():
    import univers as U
    mondes = [u["nom"] for u in U.public() if not u.get("fete")]
    fetes = [u["nom"] for u in U.public() if u.get("fete")]
    themes = ["La peur du noir", "Les cauchemars", "Dormir dans son grand lit", "Les émotions", "Gérer la colère", "La confiance en soi",
              "L'arrivée d'un petit frère ou d'une petite sœur", "La rentrée à l'école", "Le premier jour à la crèche", "Oser se faire des amis",
              "Apprendre à partager", "Apprendre à attendre", "Dire la vérité", "La politesse", "Accepter la différence", "Devenir propre",
              "Dire au revoir à la tétine", "Se brosser les dents", "S'habiller tout seul", "Ranger sa chambre", "Goûter de nouveaux aliments",
              "Aller chez le médecin", "Aller chez le dentiste", "Les écrans : savoir s'arrêter", "Un déménagement", "Quand papa et maman se séparent",
              "Partir en vacances", "Prendre soin de la nature", "Une aventure pour rire"]
    puces = lambda l: "<ul class='puces'>" + "".join(f"<li>{escape(x)}</li>" for x in l) + "</ul>"
    return [(f"{len(themes)} thèmes", [puces(themes), "Et ses passions en plus : les camions, la danse, le foot, les dinosaures… indiquez-les à la commande, l'histoire en tient compte."]),
            (f"{len(mondes)} mondes à explorer", [puces(mondes)]),
            ("Les fêtes de l'année", [puces(fetes)]),
            ("Exemples d'associations", ["<ul><li>La peur du noir dans une forêt enchantée</li><li>La rentrée chez les dinosaures</li><li>L'arrivée d'un bébé au fond de la mer</li><li>La confiance en soi dans la ville des super-héros</li></ul>"])]


CONSTRUIRE = {"livraison": _livraison, "tarifs": _tarifs, "avis-clients": _avis, "idees-histoires": _idees}

PAGES.update({
    "tarifs": dict(titre="Tarifs des livres personnalisés",
                   desc="Tous les prix du livre personnalisé : 1 livre, packs de 3, 6 et 12, e-book, calendrier, coloriage, objets et livraison. Paiement en une fois, sans abonnement.",
                   h1="Nos tarifs, sans surprise", kicker="Tarifs", intro="Vous composez son avatar gratuitement et voyez sa couverture avant de payer. Voici tous les prix, livraison comprise ou non.",
                   image=("/static/vitrine/photo_01.webp", "Quatre livres personnalisés Mon Héros du Mois"), cta=("Créer son avatar gratuitement", "/creer"), sections=[],
                   faq=[("Y a-t-il un abonnement ?", "Non. Tout se paie en une fois, à la commande."), ("Peut-on payer en plusieurs fois ?", "Pas pour l'instant : le paiement se fait en une fois, par carte, via Stripe.")],
                   liens=["livre-personnalise-enfant", "cadeau-personnalise-enfant", "avis-clients"]),
    "avis-clients": dict(titre="Avis clients vérifiés, avec photos",
                         desc="Les avis et les photos des familles qui ont reçu leur livre personnalisé Mon Héros du Mois. Uniquement des avis vérifiés, positifs comme négatifs.",
                         h1="Ce qu'en disent les familles", kicker="Avis vérifiés", intro="Uniquement des clients qui ont reçu leur commande, avec leurs vraies photos.",
                         image=("/static/vitrine/photo_10.webp", "Plusieurs livres personnalisés Mon Héros du Mois"), cta=("Créer son avatar gratuitement", "/creer"), sections=[],
                         faq=[("Comment laisser un avis ?", "Quelques jours après la livraison, nous vous envoyons un lien personnel par e-mail. Le lien est aussi dans « Mon compte »."),
                              ("Les avis sont-ils vérifiés ?", "Oui : seuls les clients dont la commande a été expédiée peuvent en laisser un. Tous les avis conformes sont publiés, positifs comme négatifs.")],
                         liens=["tarifs", "livre-personnalise-enfant", "aide"]),
    "idees-histoires": dict(titre="Idées d'histoires pour livre enfant",
                            desc="Peur du noir, rentrée, arrivée d'un bébé… et des mondes à explorer (espace, dinosaures, pirates) : toutes les idées d'histoires pour son livre personnalisé.",
                            h1="Des idées d'histoires pour son livre", kicker="Inspiration",
                            intro="Un thème qui lui parle, un monde qui le fait rêver : vous choisissez les deux, et ses compagnons partent avec lui.",
                            image=("/static/vitrine/photo_02.webp", "Le livre « Jade et la vallée des dinosaures » posé sur une table"), cta=("Choisir son histoire", "/creer"), sections=[],
                            faq=[("Peut-on proposer sa propre idée ?", "Oui, en partie : indiquez ses passions et un mot pour nous à la commande, l'histoire en tient compte.")],
                            liens=["livre-emotions-enfant", "livre-personnalise-par-age", "livre-personnalise-enfant"]),
    "livraison": dict(titre="Livraison : délais, frais et suivi",
                      desc="Livraison en 7 à 15 jours ouvrés, offerte dès 6 livres en France. Frais par pays, suivi du colis et réimpression sans frais en cas de défaut.",
                      h1="Livraison et retours", kicker="Livraison",
                      intro="Les délais, les frais et ce qui se passe si le colis arrive abîmé.",
                      image=("/static/vitrine/photo_07.webp", "Un livre personnalisé dans sa boîte cadeau"), cta=("Créer son avatar gratuitement", "/creer"), sections=[],
                      faq=[("Les livres d'un pack arrivent-ils ensemble ?", "Oui : les livres, le calendrier et le cahier d'une même commande partent dans un seul colis."),
                           ("Puis-je faire livrer à une autre adresse pour offrir ?", "Oui : indiquez l'adresse du destinataire à la commande et cochez « C'est pour offrir »."),
                           ("Puis-je suivre ma commande ?", "Oui, dans « Mon compte », avec le numéro de suivi dès l'expédition.")],
                      liens=["tarifs", "aide", "cadeau-personnalise-enfant"]),
    "aide": dict(titre="Centre d'aide : commande et livraison",
                 desc="Toutes les réponses : comment créer l'avatar, délais de livraison, paiement, e-book, cadeau, défaut d'impression, données de l'enfant.",
                 h1="Centre d'aide", kicker="Questions fréquentes", intro="Les réponses aux questions les plus fréquentes. Une autre question ? Écrivez-nous, un humain vous répond.",
                 image=("/static/vitrine/photo_07.webp", "Un livre personnalisé dans sa boîte cadeau"), cta=("Nous écrire", "/#contact"), sections=[
                     ("Créer son livre", ["<ul><li>L'avatar se compose sur le site, sans photo, en quelques minutes.</li><li>Vous voyez gratuitement l'aperçu de sa couverture avant de payer.</li><li>Vous choisissez le thème et le monde de chaque livre, ou nous les proposons.</li></ul>"]),
                     ("Livraison", ["Comptez 7 à 15 jours ouvrés : création, vérification et retouches, impression, expédition avec suivi. [NOEL_COURT] Livraison en France, à La Réunion, en Belgique, au Luxembourg, à Monaco et en Suisse."]),
                     ("Paiement", ["Par carte, en une seule fois, via Stripe : nous ne voyons jamais votre carte. Aucun abonnement."]),
                     ("Un souci avec votre livre ?", ["Livre abîmé ou défaut d'impression : envoyez-nous une photo dans les 30 jours, nous le réimprimons sans frais. Le livre étant personnalisé, il n'y a pas de droit de rétractation (voir les <a href=\"/cgv\">conditions de vente</a>)."]),
                     ("Les données de votre enfant", ["Elles servent uniquement à créer ses créations. Nous ne les partageons pas et nous les effaçons après la livraison (voir la <a href=\"/confidentialite\">politique de confidentialité</a>)."]),
                     ("Comment c'est fait", [IA])],
                 faq=[("Puis-je suivre ma commande ?", "Oui, dans « Mon compte », avec le numéro de suivi dès l'expédition."),
                      ("Puis-je offrir le livre ?", "Oui : cochez « C'est pour offrir », votre petit mot est imprimé au dos."),
                      ("L'e-book, c'est quoi ?", "Le PDF de son livre, à lire sur tablette ou téléphone. Vous pouvez commander la version imprimée plus tard, sans recréer le livre.")],
                 liens=["tarifs", "avis-clients", "livre-personnalise-enfant"]),
})


# Pages ajoutées le 22/12/2026 (recherches fréquentes : photo, prénom, grands-parents). Tout ce qui est écrit ici correspond
# au fonctionnement réel du site (configurateur « Créer son livre », politique de confidentialité) ; rien d'inventé.
PAGES.update({
    "livre-personnalise-photo": dict(
        titre="Livre personnalisé avec photo",
        desc="Un livre illustré où votre enfant, dessiné d'après sa photo, est le héros. La photo n'est jamais imprimée et elle est effacée après fabrication.",
        h1="Un livre personnalisé dessiné d'après sa photo",
        kicker="Livre personnalisé avec photo",
        intro="Vous préférez qu'il se reconnaisse du premier coup d'œil ? Envoyez une photo : elle sert de modèle pour dessiner le personnage. L'enfant devient un héros illustré, dans le style du livre, sans que la photo apparaisse nulle part.",
        image=("/static/vitrine/photo_04.webp", "Un livre personnalisé Mon Héros du Mois tenu à deux mains"),
        cta=("Créer son livre", "/creer"),
        sections=[
            ("Comment la photo est utilisée", [
                "Dans « Créer son livre », vous choisissez « Utiliser une photo » au lieu de composer un avatar. La photo sert uniquement de modèle à l'illustrateur pour dessiner le personnage : <b>elle n'est jamais imprimée ni collée dans le livre</b>.",
                "Vous pouvez faire de même pour un frère, une sœur ou un proche ajouté à l'histoire."]),
            ("Ce que devient la photo", [
                "<ul><li>Elle est ré-enregistrée sans ses métadonnées (lieu, appareil)</li><li>Elle est stockée hors de toute page publique, visible seulement par vous et par notre équipe</li><li>Vous pouvez la supprimer à tout moment depuis le configurateur</li><li>Sinon elle est effacée automatiquement 30 jours après que le livre est prêt, ou 60 jours après la dernière modification d'un brouillon non commandé</li></ul>",
                "Les détails sont dans notre <a href=\"/confidentialite\">politique de confidentialité</a>. En envoyant une photo, vous confirmez être autorisé·e à l'utiliser (parent, ou accord de la personne photographiée)."]),
            ("Sans photo, c'est possible aussi", [
                "Vous pouvez composer son avatar à la place : coiffure, couleur des cheveux et des yeux, teint, lunettes, tenue. Beaucoup de parents choisissent cette option, qui ne demande aucune image."]),
            ("Comment c'est fait", [
                "Les illustrations sont créées avec l'intelligence artificielle à partir de la photo ou de l'avatar, puis vérifiées par notre équipe avant l'impression. Vous voyez gratuitement l'aperçu de sa couverture avant de payer."]),
        ],
        faq=[("La photo apparaît-elle dans le livre ?", "Non. Elle sert de modèle pour dessiner le personnage ; le livre ne contient que des illustrations."),
             ("Quelle photo choisir ?", "Une photo nette, de face, bien éclairée, où l'on voit bien son visage et ses cheveux."),
             ("Peut-on supprimer la photo ?", "Oui, à tout moment depuis le configurateur. Sinon elle est effacée automatiquement après la fabrication."),
             ("La photo est-elle obligatoire ?", "Non, vous pouvez composer un avatar à la place.")],
        liens=["livre-personnalise-enfant", "livre-personnalise-prenom", "cadeau-personnalise-enfant"]),

    "livre-personnalise-prenom": dict(
        titre="Livre personnalisé au prénom de l'enfant",
        desc="Plus qu'un prénom collé : une histoire écrite pour votre enfant, avec son âge, son doudou, ses animaux et ses proches. Reliée, livrée chez vous.",
        h1="Un livre à son prénom, écrit pour lui",
        kicker="Livre personnalisé prénom",
        intro="Son prénom sur la couverture, bien sûr. Mais surtout une histoire qui lui ressemble : son âge, ce qu'il aime, son doudou, son chien, sa petite sœur ou sa mamie, et un thème que vous choisissez.",
        image=("/static/vitrine/photo_05.webp", "Un livre personnalisé ouvert sur une double page illustrée"),
        cta=("Créer son livre", "/creer"),
        sections=[
            ("Son prénom, partout où il compte", [
                "Le prénom de votre enfant est dans le titre, sur la couverture et tout au long de l'histoire. Vous voyez gratuitement l'aperçu de sa couverture, avec son prénom, avant de payer."]),
            ("Une histoire, pas un modèle à trous", [
                "L'histoire est écrite pour votre enfant à partir de ce que vous indiquez : son âge (qui guide la longueur des phrases), ses loisirs, son plat préféré, un détail qui le caractérise, ses compagnons et le thème choisi.",
                "<ul><li>18 pages d'histoire illustrées, dans un livre de 24 pages</li><li>Une dédicace de votre main en page 2, si vous le souhaitez</li><li>Son doudou, jusqu'à trois animaux, ses frères et sœurs et jusqu'à deux proches</li></ul>"]),
            ("Plusieurs enfants ?", [
                "Chaque enfant peut avoir son propre livre, à son prénom. Les livres d'une même commande sont imprimés et expédiés ensemble. Les packs de 3, 6 ou 12 livres font baisser le prix par livre (voir les <a href=\"/tarifs\">tarifs</a>)."]),
            ("Comment c'est fait", [IA]),
        ],
        faq=[("Le prénom peut-il être long ou composé ?", "Oui, vous l'écrivez comme vous voulez, avec ses accents et son trait d'union."),
             ("Peut-on vérifier avant l'impression ?", "Oui : l'aperçu de la couverture est offert avant de payer, et vous relisez le livre avant qu'il parte à l'impression."),
             ("Peut-on ajouter une dédicace ?", "Oui, en page 2 du livre.")],
        liens=["livre-personnalise-enfant", "livre-personnalise-photo", "livre-anniversaire-personnalise"]),

    "livre-personnalise-grands-parents": dict(
        titre="Livre personnalisé des grands-parents",
        desc="Offrez à votre petit-enfant un livre illustré dont il est le héros, où papi et mamie ont leur place. Dédicace possible, livré chez vous.",
        h1="Un livre personnalisé à offrir à son petit-enfant",
        kicker="Cadeau des grands-parents",
        intro="Un cadeau qui se lit et se relit, et qui reste : un vrai livre illustré dont votre petit-enfant est le héros. Et si vous le souhaitez, papi et mamie font partie de l'aventure.",
        image=("/static/vitrine/photo_03.webp", "Un adulte et un enfant lisent ensemble un livre illustré"),
        cta=("Créer son livre", "/creer"),
        sections=[
            ("Papi et mamie dans l'histoire", [
                "Dans « Créer son livre », vous pouvez ajouter jusqu'à deux proches à l'histoire : grand-mère, grand-père, oncle, tante… Vous les décrivez avec un avatar, ou avec une photo qui sert seulement de modèle pour les dessiner."]),
            ("Un mot de votre main", [
                "Écrivez votre dédicace : elle est imprimée en page 2 du livre. Vous pouvez aussi indiquer un souvenir familial ou un événement (un anniversaire, des vacances chez vous) pour que l'histoire s'en inspire."]),
            ("Livré où vous voulez", [
                "Vous choisissez l'adresse de livraison : chez vous pour l'offrir en main propre, ou directement chez votre petit-enfant. Les délais sont indiqués sur la page <a href=\"/livraison\">livraison</a>."]),
            ("Comment c'est fait", [IA, "Vous voyez gratuitement l'aperçu de sa couverture avant de payer."]),
        ],
        faq=[("Nous ne connaissons pas tous les détails de son apparence, est-ce grave ?", "Non : un avatar approchant suffit, et une photo peut servir de modèle si vous en avez une. Vous voyez l'aperçu de la couverture avant de payer."),
             ("Peut-on commander pour plusieurs petits-enfants ?", "Oui, un livre par enfant, chacun à son prénom. Les packs font baisser le prix par livre."),
             ("Peut-on l'envoyer directement chez eux ?", "Oui, vous indiquez l'adresse de livraison de votre choix.")],
        liens=["cadeau-personnalise-enfant", "livre-personnalise-prenom", "livre-personnalise-noel"]),
})

COURT = {"livre-personnalise-enfant": "Livre personnalisé enfant", "livre-personnalise-photo": "Livre avec photo", "livre-personnalise-prenom": "Livre à son prénom", "livre-personnalise-grands-parents": "Cadeau des grands-parents", "livre-personnalise-noel": "Livre de Noël personnalisé",
         "livre-anniversaire-personnalise": "Livre d'anniversaire", "livre-doudou-personnalise": "Livre avec son doudou",
         "livre-emotions-enfant": "Peur du noir, émotions, bébé", "calendrier-personnalise-enfant": "Calendrier personnalisé",
         "cahier-coloriage-personnalise": "Cahier de coloriage personnalisé", "cadeau-personnalise-enfant": "Idées cadeaux enfant",
         "livre-grand-frere-grande-soeur": "Grand frère, grande sœur", "livre-paques-personnalise": "Livre de Pâques",
         "livre-personnalise-par-age": "Par âge", "tarifs": "Tarifs", "avis-clients": "Avis clients", "idees-histoires": "Idées d'histoires",
         "aide": "Centre d'aide", "livraison": "Livraison et retours"}

CSS = """
.top{position:sticky;top:0;z-index:20;background:color-mix(in srgb,var(--ciel) 88%,transparent);backdrop-filter:blur(10px);border-bottom:1px solid var(--trait)}
.top .in{display:flex;align-items:center;gap:16px;height:68px}.top .logo-img{height:46px;width:auto}.top .btn{margin-left:auto}
.ariane{font-size:14px;color:var(--encre-2);margin:18px 0 0}.ariane a{color:var(--encre-2)}
.tete{display:grid;grid-template-columns:1.1fr .9fr;gap:36px;align-items:center;padding:34px 0 50px}
.kick{display:inline-block;font:900 13px/1 var(--texte);letter-spacing:1.4px;text-transform:uppercase;background:var(--encre);color:#fff;padding:8px 12px;border-radius:999px;margin-bottom:14px}
h1{font:400 clamp(32px,4.6vw,52px)/1.08 var(--titre);margin:0 0 16px;letter-spacing:-.4px}
.intro{font-size:19px;color:var(--encre-2);margin:0 0 24px;max-width:56ch}
.tete img{width:100%;height:auto;border-radius:24px;border:2px solid var(--encre);box-shadow:8px 8px 0 var(--luciole);aspect-ratio:1;object-fit:cover}
.ia-l{font:800 14px/1.4 var(--texte);color:var(--encre-2);margin:14px 0 0}
.acts{display:flex;flex-wrap:wrap;gap:14px}
.liens-2{margin:12px 0 0;font:700 15px/1.4 var(--texte)}.liens-2 a{display:block;width:fit-content;padding:6px 0;color:var(--encre);text-underline-offset:3px}.liens-2 a:focus-visible{outline-color:var(--encre)}
.prix-p{margin:18px 0 0;font:700 16px/1.45 var(--texte);color:var(--encre)}.prix-p b{font-size:21px}.prix-p span{display:block;font-weight:600;font-size:15px;color:var(--encre-2)}
.corps{display:grid;grid-template-columns:1fr;gap:6px;max-width:780px;padding-bottom:30px}
.corps h2{font:400 clamp(26px,3vw,34px)/1.15 var(--titre);margin:30px 0 8px}
.corps p,.corps li{color:var(--encre-2)}.corps ul{padding-left:20px}.corps li{margin:4px 0}
.faq{max-width:780px;margin:10px 0 40px}.faq h2{font:400 clamp(26px,3vw,34px)/1.15 var(--titre);margin:30px 0 12px}
.faq details{background:var(--papier);border:1px solid var(--trait);border-radius:16px;padding:14px 18px;margin:0 0 10px}
.faq summary{font-weight:800;cursor:pointer}.faq p{margin:10px 0 0;color:var(--encre-2)}
.fin{background:var(--nuit);color:#fff;border-radius:26px;padding:34px 26px;text-align:center;margin:20px 0 40px}
.fin .fin-t{font:800 clamp(26px,3vw,34px)/1.15 var(--titre);margin:0 0 10px;max-width:none;color:#fff}.fin p{color:#E9E3FF;margin:0 0 20px}
.voir{margin:0 0 50px}.voir h2{font:400 24px/1.2 var(--titre);margin:0 0 12px}
.voir ul{list-style:none;padding:0;margin:0;display:flex;flex-wrap:wrap;gap:10px}
.voir a{display:inline-block;padding:10px 16px;border-radius:999px;background:var(--papier);border:1.5px solid var(--encre);font-weight:800;text-decoration:none}
table.t{width:100%;border-collapse:collapse;background:var(--papier);border:1px solid var(--trait);border-radius:16px;overflow:hidden;margin:6px 0 10px}
table.t td{padding:12px 16px;border-bottom:1px solid var(--trait);color:var(--encre)}table.t td:last-child{text-align:right;font-weight:800;min-width:7.5em}
@media (max-width:520px){table.t td{padding:10px 12px;font-size:15px}}
table.t tr:last-child td{border-bottom:0}
.avs{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:16px;margin:8px 0}
.av{margin:0;background:var(--papier);border:1px solid var(--trait);border-radius:18px;padding:16px}.av img{width:100%;border-radius:12px;margin:8px 0 0}
.av .et{color:#E9A800;letter-spacing:2px}.av blockquote{margin:10px 0;color:var(--encre)}.av figcaption{font-weight:800;font-size:14px;color:var(--encre-2)}
.puces{columns:2;column-gap:28px}@media (max-width:600px){.puces{columns:1}}
@media (max-width:820px){.tete{grid-template-columns:1fr;gap:22px;padding-top:20px}.tete img{max-width:420px}}
"""


@functools.lru_cache(maxsize=64)
def _dims(url):
    """Vraies dimensions d'une image du site (attributs width/height), lues une fois."""
    try:
        from PIL import Image
        return Image.open(Path(__file__).parent / url.split("?")[0].lstrip("/")).size
    except Exception:
        return (800, 800)


PRODUIT_DE = {"livre-personnalise-enfant": "livre", "livre-personnalise-noel": "livre", "livre-anniversaire-personnalise": "livre",
              "livre-doudou-personnalise": "livre", "livre-emotions-enfant": "livre", "livre-grand-frere-grande-soeur": "livre",
              "livre-paques-personnalise": "livre", "livre-personnalise-par-age": "livre", "cadeau-personnalise-enfant": "livre",
              "livre-personnalise-photo": "livre", "livre-personnalise-prenom": "livre", "livre-personnalise-grands-parents": "livre",
              "calendrier-personnalise-enfant": "calendrier", "cahier-coloriage-personnalise": "coloriage"}


def ld_produit(quoi, b):
    """Produit + offre réelle (prix de la grille, livraison France, pas de retour : produit personnalisé) ; note seulement s'il y a de vrais avis."""
    import paiement as P
    g = P.grille()
    info = {"livre": ("Livre personnalisé pour enfant", "Un livre illustré, relié, couverture rigide, dont votre enfant est le héros avec son doudou et ses animaux. Avatar sans photo.",
                      g["formules"]["livre"]["prix"], g["port_fr"]["1"], "/static/vitrine/photo_01.webp"),
            "calendrier": ("Calendrier personnalisé pour enfant", "Un calendrier mural de 12 mois illustrés avec votre enfant, son doudou et ses animaux, ses dates déjà marquées.",
                           g["calendrier"]["seul"], g["calendrier"]["port"], "/static/vitrine/cal_photo_1.webp"),
            "coloriage": ("Cahier de coloriage personnalisé", "30 pages de coloriages et de jeux où votre enfant, son doudou et ses animaux sont dessinés à chaque page.",
                          g["coloriage"]["seul"], g["coloriage"]["port"], "/static/vitrine/colo_photo_1.webp")}[quoi]
    nom, desc, prix, port, img = info
    offre = {"@type": "Offer", "price": f"{prix / 100:.2f}", "priceCurrency": "EUR", "availability": "https://schema.org/InStock",
             "itemCondition": "https://schema.org/NewCondition", "url": f"{b}/creer",
             "shippingDetails": {"@type": "OfferShippingDetails", "shippingRate": {"@type": "MonetaryAmount", "value": f"{port / 100:.2f}", "currency": "EUR"},
                                 "shippingDestination": {"@type": "DefinedRegion", "addressCountry": "FR"}},
             "hasMerchantReturnPolicy": {"@type": "MerchantReturnPolicy", "applicableCountry": "FR",
                                         "returnPolicyCategory": "https://schema.org/MerchantReturnNotPermitted"}}
    d = {"@context": "https://schema.org", "@type": "Product", "name": nom, "description": desc, "image": b + img,
         "brand": {"@type": "Brand", "name": "Mon Héros du Mois"}, "offers": offre}
    try:
        import avis
        r = avis.resume()
        if (r.get("nombre") or 0) >= 1:
            d["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": r["moyenne"], "reviewCount": r["nombre"], "bestRating": 5, "worstRating": 1}
    except Exception:
        pass
    return d


def balises_verification():
    """Balises de vérification de Google Search Console et de Bing Webmaster Tools (variables Railway)."""
    out = []
    for env, nom in (("GOOGLE_SITE_VERIFICATION", "google-site-verification"), ("BING_SITE_VERIFICATION", "msvalidate.01")):
        v = os.getenv(env, "").strip()
        if re.fullmatch(r"[\w\-]{6,100}", v):
            out.append(f'<meta name="{nom}" content="{v}">')
    return "".join(out)


def liens_pied():
    return "".join(f'<a href="/{k}">{escape(v)}</a>' for k, v in COURT.items())


CB = ('<span class="pm" aria-label="Carte bancaire">CB</span><span class="pm visa" aria-label="Visa">VISA</span>'
      '<span class="pm mc" aria-label="Mastercard"><i></i><i></i></span>')

PIED_CSS = """
.pied{padding:44px 0 120px;color:var(--encre-2);font-size:15px;border-top:1px solid var(--trait);margin-top:20px}
.pied .cols{display:grid;grid-template-columns:repeat(4,1fr);gap:26px}
.pied .pt{font:900 15px/1.2 var(--texte);color:var(--encre);margin:0 0 10px}
.pied ul{list-style:none;margin:0;padding:0}.pied li{margin:0 0 8px}.pied a{color:var(--encre-2);text-decoration:none}.pied a:hover{text-decoration:underline}
.pied .bas{display:flex;flex-wrap:wrap;gap:14px 24px;align-items:center;justify-content:space-between;margin-top:30px;padding-top:20px;border-top:1px solid var(--trait)}
.pied .paie{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.pied .paie b{color:var(--encre);margin-right:4px}
.pm{display:inline-grid;place-items:center;min-width:46px;height:30px;padding:0 8px;border:1px solid var(--trait);border-radius:7px;background:#fff;font:900 12px/1 var(--texte);color:#1A1F71}
.pm.visa{font-style:italic;letter-spacing:.5px}.pm.mc{position:relative;width:46px}.pm.mc i{position:absolute;top:7px;width:16px;height:16px;border-radius:50%;background:#EB001B}
.pm.mc i+i{left:22px;background:#F79E1B;opacity:.9}.pm.mc i:first-child{left:12px}
@media (max-width:820px){.pied .cols{grid-template-columns:1fr 1fr}}
.barre{position:fixed;left:0;right:0;bottom:0;z-index:50;padding:10px 14px calc(10px + env(safe-area-inset-bottom));background:color-mix(in srgb,var(--ciel) 92%,transparent);
  backdrop-filter:blur(10px);border-top:1px solid var(--trait);transform:translateY(110%);transition:transform .25s}
.barre.on{transform:none}.barre .btn{width:100%;justify-content:center;text-align:center}
@media (min-width:821px){.barre{display:none}}
"""


def pied():
    """Pied de page commun (accueil et pages) : découvrir, occasions, inspiration, service, moyens de paiement."""
    col = lambda t, l: f"<div><p class='pt'>{t}</p><ul>" + "".join(f'<li><a href="{u}">{escape(x)}</a></li>' for x, u in l) + "</ul></div>"
    return ("<footer class='pied'><div class='wrap'><div class='cols'>"
            + col("Découvrir", [("Créer son avatar", "/creer"), ("Feuilleter nos livres", "/#feuilleter"), ("Avis clients", "/avis-clients"), ("Tarifs", "/tarifs"),
                                ("Comment c'est fait", "/#ia")])
            + col("Occasions", [("Noël", "/livre-personnalise-noel"), ("Anniversaire", "/livre-anniversaire-personnalise"), ("Pâques", "/livre-paques-personnalise"),
                                ("Grand frère, grande sœur", "/livre-grand-frere-grande-soeur"), ("Cadeau des grands-parents", "/livre-personnalise-grands-parents"), ("Toutes les idées cadeaux", "/cadeau-personnalise-enfant")])
            + col("Inspiration", [("Idées d'histoires", "/idees-histoires"), ("Par âge", "/livre-personnalise-par-age"), ("Peur du noir, émotions", "/livre-emotions-enfant"),
                                  ("Livre avec son doudou", "/livre-doudou-personnalise"), ("Livre personnalisé enfant", "/livre-personnalise-enfant"),
                                  ("Livre à son prénom", "/livre-personnalise-prenom"), ("Livre avec photo", "/livre-personnalise-photo"),
                                  ("Calendrier personnalisé", "/calendrier-personnalise-enfant"), ("Cahier de coloriage", "/cahier-coloriage-personnalise"),
                                  ("Housses de porte", "/housses-de-porte")])
            + col("Service", [("Livraison et retours", "/livraison"), ("Centre d'aide", "/aide"), ("Mon compte", "/compte"), ("Nous contacter", "/#contact"), ("Conditions de vente", "/cgv"),
                              ("Mentions légales", "/mentions-legales"), ("Confidentialité", "/confidentialite")])
            + "</div><div class='bas'><div class='paie'><b>Paiement sécurisé</b>" + CB + "</div>"
            + "<a href='https://www.instagram.com/monherosdumois/' rel='noopener' target='_blank'>Instagram</a> <a href='#' onclick='window.mesureChoix&amp;&amp;mesureChoix();return false'>Cookies</a></div></div></footer>"
            + "<style>" + PIED_CSS + "</style>")


def barre(href="/creer", texte="Créer son avatar gratuitement"):
    """Bouton fixe en bas de l'écran du téléphone, qui apparaît quand le bouton du haut n'est plus visible."""
    return (f"<div class='barre' id='barreCta'><a class='btn' href='{href}'>{escape(texte)}</a></div>"
            "<script>(function(){var b=document.getElementById('barreCta');function v(){b.classList.toggle('on',scrollY>520&&(innerHeight+scrollY)<document.body.scrollHeight-260)}"
            "addEventListener('scroll',v,{passive:true});v();})();</script>")


def rendre(slug):
    import saisons
    p = saisons.remplacer(PAGES[slug])           # annonces saisonnières selon la date du jour (jamais d'annonce expirée)
    b = base()
    url = f"{b}/{slug}"
    ld = [{"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
              {"@type": "ListItem", "position": 1, "name": "Accueil", "item": f"{b}/"},
              {"@type": "ListItem", "position": 2, "name": COURT[slug], "item": url}]},
          {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
              {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in p["faq"]]}]
    if slug in PRODUIT_DE:
        ld.append(ld_produit(PRODUIT_DE[slug], b))
    if slug in CONSTRUIRE:
        p = dict(p, sections=saisons.remplacer(CONSTRUIRE[slug]()) + p["sections"])
    sections = "".join(f"<h2>{escape(h)}</h2>" + "".join(x if x.startswith("<") else f"<p>{x}</p>" for x in paras) for h, paras in p["sections"])
    faq = "".join(f"<details><summary>{escape(q)}</summary><p>{escape(a)}</p></details>" for q, a in p["faq"])
    voir = "".join(f'<li><a href="/{k}">{escape(COURT[k])}</a></li>' for k in p["liens"])
    html = f"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(p['titre'])} – Mon Héros du Mois</title>
<meta name="description" content="{escape(p['desc'])}">
<link rel="canonical" href="{url}">
{balises_verification()}
<link rel="icon" type="image/png" href="/static/marque/favicon-64.png"><link rel="apple-touch-icon" href="/static/marque/apple-touch-icon.png">
<meta property="og:type" content="website"><meta property="og:site_name" content="Mon Héros du Mois"><meta property="og:locale" content="fr_FR">
<meta property="og:title" content="{escape(p['titre'])}"><meta property="og:description" content="{escape(p['desc'])}">
<meta property="og:url" content="{url}"><meta property="og:image" content="{b}{p['image'][0]}">
<meta name="twitter:card" content="summary_large_image"><meta name="theme-color" content="#2E1A6E">
<link rel="preload" as="image" href="{p['image'][0]}">
<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>
<link rel="stylesheet" href="/static/theme.css">
<script src="/static/mesure.js"></script>
<style>{CSS}</style>
</head>
<body>
<header class="top"><div class="in wrap"><a href="/" aria-label="Mon Héros du Mois, accueil"><img class="logo-img" src="/static/marque/logo-h.webp" alt="Mon Héros du Mois" width="640" height="247"></a>
<a class="btn petit" href="{p['cta'][1]}">Créer son avatar</a></div></header>
<main class="wrap">
<nav class="ariane" aria-label="Fil d'Ariane"><a href="/">Accueil</a> › {escape(COURT[slug])}</nav>
<section class="tete">
  <div><span class="kick">{escape(p['kicker'])}</span><h1>{escape(p['h1'])}</h1><p class="intro">{escape(p['intro'])}</p>
    <div class="acts"><a class="btn" href="{p['cta'][1]}">{escape(p['cta'][0])}</a>{_bouton_feuilleter(slug)}</div>{_liens_second(slug)}
    {_sous_cta(slug)}</div>
  <img src="{p['image'][0]}" alt="{escape(p['image'][1])}" width="{_dims(p['image'][0])[0]}" height="{_dims(p['image'][0])[1]}" fetchpriority="high">
</section>
<section class="corps">{sections}</section>
<section class="faq"><h2>Vos questions</h2>{faq}</section>
<section class="fin"><p class="fin-t">Ce soir, votre enfant est le héros</p><p>Composez son avatar en quelques minutes, puis choisissez ses créations. Vous ne payez qu'à la fin.</p>
  <a class="btn" href="{p['cta'][1]}">{escape(p['cta'][0])}</a></section>
<nav class="voir" aria-label="À voir aussi"><h2>À voir aussi</h2><ul>{voir}</ul></nav>
</main>
{pied()}{barre(p['cta'][1] if p['cta'][1].startswith('/creer') else '/creer')}
</body>
</html>"""
    return Response(html, mimetype="text/html")


def _route(slug):
    return lambda: rendre(slug)


for _s in PAGES:
    bp.add_url_rule(f"/{_s}", f"page_{_s.replace('-', '_')}", _route(_s), methods=["GET"])


@bp.after_app_request
def noindex_hors_domaine(r):
    """L'adresse technique Railway ne doit pas concurrencer le vrai domaine dans Google."""
    if request.host.endswith(".up.railway.app") and request.method == "GET":
        r.headers["X-Robots-Tag"] = "noindex"
    return r
