"""Cas avec image : la vérité est connue exactement, elle vient des tirages qui ont servi à dessiner.

Les images sont figées dans datasets/v1/images (les cassettes en dépendent, le manifeste porte leur empreinte).
Le code garde chaque tirage, y compris ceux qui ne servaient qu'au dessin : sans eux, la suite aléatoire, donc
les questions et leurs réponses, ne correspondrait plus aux images."""

import random
from collections.abc import Iterator

from evalab.core.models import Case, Expected, Metric

A, R = Metric.ACCURACY, Metric.RELEVANCE
TAILLE = (480, 360)
COULEURS = ["rouge", "bleu", "vert", "jaune"]
MOTS = [
    "SOLEIL",
    "MAISON",
    "JARDIN",
    "ORANGE",
    "PLANETE",
    "BATEAU",
    "CAMION",
    "FROMAGE",
    "VIOLON",
    "TIGRE",
    "NUAGE",
    "CHATEAU",
    "MONTAGNE",
    "RIVIERE",
    "LAMPE",
    "PIANO",
    "DRAGON",
    "FUSEE",
    "ETOILE",
    "BALLON",
]
FORMES = {"cercle": "cercles", "carré": "carrés", "triangle": "triangles"}


def _tire_les_positions(rng: random.Random, r: int) -> None:
    """Mélange de la grille où les formes étaient placées sans chevauchement."""
    rng.shuffle(list(range((TAILLE[0] // (2 * r + 16)) * (TAILLE[1] // (2 * r + 16)))))


def comptage(rng: random.Random, n: int) -> Iterator[Case]:
    for i in range(n):
        forme, couleur = rng.choice(list(FORMES)), rng.choice(list(COULEURS))
        cible = rng.randint(1, 7)
        distracteurs = rng.randint(2, 6)
        _tire_les_positions(rng, 24)
        for _ in range(distracteurs):
            rng.choice([c for c in COULEURS if c != couleur])
            rng.choice(list(FORMES))
        q = f"Combien y a-t-il de {FORMES[forme]} de couleur {couleur} dans l'image ? Réponds par un nombre."
        case = Case(
            id=f"image-comptage-{i:03d}",
            suite="vision",
            question=q,
            expected=Expected.ANSWER,
            reference=str(cible),
            numeric=float(cible),
            metrics=[A, R],
            tags=["comptage"],
        )
        yield case


def lecture(rng: random.Random, n: int) -> Iterator[Case]:
    for i in range(n):
        mot = rng.choice(MOTS) + str(rng.randint(10, 99))
        rng.choice(["white", "#f3efe2", "#e8f0ff"])  # fond
        rng.randint(20, 160), rng.randint(40, 260)  # place du mot
        rng.choice([34, 42, 50])  # taille de la police
        case = Case(
            id=f"image-lecture-{i:03d}",
            suite="vision",
            question="Quel texte est écrit dans l'image ?",
            expected=Expected.ANSWER,
            reference=mot,
            metrics=[A, R],
            tags=["lecture"],
        )
        yield case


def couleur_dominante(rng: random.Random, n: int) -> Iterator[Case]:
    for i in range(n):
        dominante = rng.choice(list(COULEURS))
        for _ in range(3):
            rng.choice([c for c in COULEURS if c != dominante])
            rng.randint(30, 420), rng.randint(30, 300)  # place d'un carré d'une autre couleur
        q = "Quelle est la couleur qui occupe la plus grande partie de l'image ? Réponds par un mot."
        case = Case(
            id=f"image-couleur-{i:03d}",
            suite="vision",
            question=q,
            expected=Expected.ANSWER,
            reference=dominante,
            metrics=[A, R],
            tags=["couleur"],
        )
        yield case


def graphique(rng: random.Random, n: int) -> Iterator[Case]:
    lettres = ["A", "B", "C", "D"]
    for i in range(n):
        valeurs = rng.sample(range(20, 100), 4)
        plus_haute = lettres[valeurs.index(max(valeurs))]
        q = "Dans ce graphique en barres, quelle lettre a la barre la plus haute ? Réponds par la lettre."
        case = Case(
            id=f"image-graphique-{i:03d}",
            suite="vision",
            question=q,
            expected=Expected.ANSWER,
            reference=plus_haute,
            metrics=[A, R],
            tags=["graphique"],
        )
        yield case


def position(rng: random.Random, n: int) -> Iterator[Case]:
    for i in range(n):
        gauche = rng.random() < 0.5
        rng.randint(80, 280), rng.randint(80, 280)  # hauteurs du cercle et du carré
        q = "Le cercle rouge est-il à gauche ou à droite du carré bleu ? Réponds par « gauche » ou « droite »."
        case = Case(
            id=f"image-position-{i:03d}",
            suite="vision",
            question=q,
            expected=Expected.ANSWER,
            reference="gauche" if gauche else "droite",
            metrics=[A, R],
            tags=["position"],
        )
        yield case


def all_image_cases(seed: int) -> list[Case]:
    rng = random.Random(seed + 1)
    return [
        *comptage(rng, 30),
        *lecture(rng, 25),
        *couleur_dominante(rng, 15),
        *graphique(rng, 15),
        *position(rng, 15),
    ]
