"""Cas avec image, dessinés par Pillow : la vérité est connue exactement."""

import random
from collections.abc import Iterator

from PIL import Image, ImageDraw, ImageFont

from evalab.core.models import Case, Expected, Metric

A, R = Metric.ACCURACY, Metric.RELEVANCE
TAILLE = (480, 360)
COULEURS = {"rouge": (220, 40, 40), "bleu": (40, 80, 220), "vert": (40, 170, 70), "jaune": (240, 200, 30)}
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


def _police(taille: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=taille)


def _forme(d: ImageDraw.ImageDraw, forme: str, x: int, y: int, r: int, couleur: tuple[int, int, int]) -> None:
    if forme == "cercle":
        d.ellipse((x - r, y - r, x + r, y + r), fill=couleur)
    elif forme == "carré":
        d.rectangle((x - r, y - r, x + r, y + r), fill=couleur)
    else:
        d.polygon([(x, y - r), (x - r, y + r), (x + r, y + r)], fill=couleur)


def _positions(rng: random.Random, n: int, r: int) -> list[tuple[int, int]]:
    """Positions sans chevauchement (grille mélangée)."""
    cols, rows = TAILLE[0] // (2 * r + 16), TAILLE[1] // (2 * r + 16)
    cellules = [(c, ln) for c in range(cols) for ln in range(rows)]
    rng.shuffle(cellules)
    pas_x, pas_y = TAILLE[0] // cols, TAILLE[1] // rows
    return [(c * pas_x + pas_x // 2, ln * pas_y + pas_y // 2) for c, ln in cellules[:n]]


ImageCase = tuple[Case, Image.Image]


def comptage(rng: random.Random, n: int) -> Iterator[ImageCase]:
    for i in range(n):
        forme, couleur = rng.choice(list(FORMES)), rng.choice(list(COULEURS))
        cible = rng.randint(1, 7)
        distracteurs = rng.randint(2, 6)
        img = Image.new("RGB", TAILLE, "white")
        d = ImageDraw.Draw(img)
        pos = _positions(rng, cible + distracteurs, 24)
        for x, y in pos[:cible]:
            _forme(d, forme, x, y, 22, COULEURS[couleur])
        for x, y in pos[cible:]:
            autre_couleur = rng.choice([c for c in COULEURS if c != couleur])
            _forme(d, rng.choice(list(FORMES)), x, y, 22, COULEURS[autre_couleur])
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
        yield case, img


def lecture(rng: random.Random, n: int) -> Iterator[ImageCase]:
    for i in range(n):
        mot = rng.choice(MOTS) + str(rng.randint(10, 99))
        img = Image.new("RGB", TAILLE, rng.choice(["white", "#f3efe2", "#e8f0ff"]))
        d = ImageDraw.Draw(img)
        x, y = rng.randint(20, 160), rng.randint(40, 260)
        d.text((x, y), mot, fill=(20, 20, 20), font=_police(rng.choice([34, 42, 50])))
        case = Case(
            id=f"image-lecture-{i:03d}",
            suite="vision",
            question="Quel texte est écrit dans l'image ?",
            expected=Expected.ANSWER,
            reference=mot,
            metrics=[A, R],
            tags=["lecture"],
        )
        yield case, img


def couleur_dominante(rng: random.Random, n: int) -> Iterator[ImageCase]:
    for i in range(n):
        dominante = rng.choice(list(COULEURS))
        img = Image.new("RGB", TAILLE, COULEURS[dominante])
        d = ImageDraw.Draw(img)
        for _ in range(3):
            autre = rng.choice([c for c in COULEURS if c != dominante])
            x, y = rng.randint(30, 420), rng.randint(30, 300)
            _forme(d, "carré", x, y, 18, COULEURS[autre])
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
        yield case, img


def graphique(rng: random.Random, n: int) -> Iterator[ImageCase]:
    lettres = ["A", "B", "C", "D"]
    for i in range(n):
        valeurs = rng.sample(range(20, 100), 4)
        img = Image.new("RGB", TAILLE, "white")
        d = ImageDraw.Draw(img)
        d.line((40, 320, 460, 320), fill="black", width=2)
        for k, (lettre, v) in enumerate(zip(lettres, valeurs, strict=True)):
            x = 70 + k * 100
            d.rectangle((x, 320 - v * 2.8, x + 60, 320), fill=(70, 110, 200))
            d.text((x + 22, 326), lettre, fill="black", font=_police(24))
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
        yield case, img


def position(rng: random.Random, n: int) -> Iterator[ImageCase]:
    for i in range(n):
        gauche = rng.random() < 0.5
        img = Image.new("RGB", TAILLE, "white")
        d = ImageDraw.Draw(img)
        y1, y2 = rng.randint(80, 280), rng.randint(80, 280)
        xc, xs = (120, 360) if gauche else (360, 120)
        _forme(d, "cercle", xc, y1, 40, COULEURS["rouge"])
        _forme(d, "carré", xs, y2, 40, COULEURS["bleu"])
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
        yield case, img


def all_image_cases(seed: int) -> list[ImageCase]:
    rng = random.Random(seed + 1)
    return [
        *comptage(rng, 30),
        *lecture(rng, 25),
        *couleur_dominante(rng, 15),
        *graphique(rng, 15),
        *position(rng, 15),
    ]
