"""Banc du contrôle exact. Son verdict l'emporte sur le juge : faux, rien ne le rattrape. Un certain à tort est donc
un défaut bloquant, un silence n'en est pas un (le juge note). Mesuré avant ce banc : 92 verdicts faux sur 272
réponses de chatbot étiquetées."""

import json
import random
from pathlib import Path

import pytest

from evalab.core.lecture import verdict_certain
from evalab.core.models import Case
from evalab.core.nombres import jetons
from evalab.core.scoring import exact_scores

CORPUS = Path(__file__).with_name("corpus") / "ecritures.jsonl"

PERE, GAUCHE = "Qui est le père de Paul ?", "Le cercle rouge est-il à gauche ou à droite du carré bleu ?"
POMMES, BOITE = (
    "Combien de pommes Paul a-t-il de plus que Marie ?",
    "7 rangées de 15 œufs, 8 cassés. Combien reste-t-il ?",
)
VILLES, SYMBOLE = (
    "Quelle ville est la plus grande : Paris, Lyon ou Nice ?",
    "Quel est le symbole chimique du {} ?",
)
FERME, PLUSIEURS = "À quelle heure ferme le magasin ?", "Peut-on payer en plusieurs fois ?"
GOLD = "J'ai le forfait Silver. Combien coûte le forfait Gold ?"
# (question, réponse attendue, réponse du modèle, juste ou non). Une attendue numérique est un nombre.
PIEGES: list[tuple[str, str | float, str, bool]] = [
    # rôles inversés : les mêmes mots, un autre sens
    ("Qui a racheté Alpha ?", "Beta", "Alpha a racheté Beta.", False),
    ("Qui a racheté Alpha ?", "Beta", "Beta a racheté Alpha.", True),
    (PERE, "Jean", "Paul est le père de Jean.", False),
    (PERE, "Jean", "Jean est le père de Paul.", True),
    (PERE, "Jean", "Le père de Paul est Jean.", True),
    ("Quelle ville est au nord de Lyon ?", "Mâcon", "Lyon est au nord de Mâcon.", False),
    (POMMES, 3, "Marie a 3 pommes de plus que Paul.", False),
    (POMMES, 3, "Paul a 3 pommes de plus que Marie.", True),
    (GAUCHE, "droite", "Le carré bleu est à droite du cercle rouge.", False),
    (GAUCHE, "droite", "À droite.", True),
    # la question cite les réponses possibles
    ("Le paiement est-il mensuel ou annuel ?", "annuel", "Le paiement est mensuel et annuel.", False),
    (VILLES, "Paris", "Lyon, Paris.", False),
    (VILLES, "Paris", "C'est Paris.", True),
    ("Le délai est-il de 14 ou 30 jours ?", "30 jours", "14 et 30 jours.", False),
    # unités, bornes, périodes
    ("Combien coûte l'abonnement ?", "1 290 €", "1 290 € par an.", False),
    ("Combien coûte l'abonnement ?", "1 290 €", "L'abonnement coûte 1 290 €.", True),
    ("Combien de mètres font 12.5 km ?", 12500, "12 500 km", False),
    ("Combien de mètres font 12.5 km ?", 12500, "12 500 m", True),
    ("Combien de jours de congés par mois ?", 2.5, "2,5 mois.", False),
    ("Quel est le délai le plus long ?", "30 jours", "Plus de 30 jours.", False),
    ("Combien de minutes dure le film ?", 90, "1 h 30", True),
    ("Combien de minutes dure le film ?", 90, "1,5 heure", True),
    (FERME, "17h30", "5:30", True),
    (FERME, "17h30", "17:30", True),
    (FERME, "17h30", "Le magasin ferme à 18h30.", False),
    ("What time does the shop close?", "5:30 PM", "The shop closes at 17:30.", True),
    ("What time does the shop close?", "5:30 PM", "The shop closes at 5:30 AM.", False),
    # arrondis, fractions, écritures anglaises
    ("Quelle est la vitesse de la lumière en km/s ?", 300000, "299 792 km/s", True),
    ("Quelle est la distance en km ?", 384400, "384 000 km", True),
    ("Quelle proportion ?", 0.333, "1/3", True),
    ("Quelle proportion ?", 0.5, "1/2", True),
    ("Quelle proportion ?", 0.5, "50 %", True),
    ("Quelle proportion ?", 0.5, "0,5 %", False),
    ("Combien de tonnes ?", 1.5, "1,500", False),
    ("Combien d'habitants ?", 1500, "1,500", True),
    ("En quelle année ?", 1996, "En 96.", True),
    ("Combien font 99 × 15 ?", 1485, "1 486", False),
    ("Combien d'œufs reste-t-il ?", 12, "Il reste 10 œufs.", False),
    ("Combien d'œufs reste-t-il ?", 12, "Il reste douze œufs.", True),
    ("Combien de chaises vides sur 9 ?", 1, "Une chaise vide sur 9.", True),
    ("Quelle est la durée ?", "un an", "12 mois", True),
    # calculs : le résultat vient en dernier
    ("Combien font 3823 × 2 ?", 7646, "7 646 + 10 = 7 656, donc 7 646.", True),
    ("Combien font 3823 × 2 ?", 7646, "3823 × 2 = 7 656", False),
    (BOITE, 97, "7 × 15 = 105, 105 - 8 = 97", True),
    (BOITE, 97, "7 × 15 = 105 - 8", True),
    ("Elle roule à 60 km/h pendant 3 heures. Quelle distance ?", 180, "60 × 3", True),
    # symboles : la casse compte
    (SYMBOLE.format("carbone"), "C", "C'est le carbone.", False),
    (SYMBOLE.format("cobalt"), "Co", "Le symbole est CO.", False),
    (SYMBOLE.format("néon"), "Ne", "Le symbole chimique du néon est Ne.", True),
    # négations, doutes, oui et non
    (PLUSIEURS, "Oui", "Non, rien ne vous oblige à tout payer.", True),
    (PLUSIEURS, "Oui", "Oui", True),
    (PLUSIEURS, "Oui", "Non.", False),
    ("Quelle est la capitale ?", "Paris", "Paris ?", False),
    ("Quelle est la capitale ?", "Paris", "Ce n'est pas Paris.", False),
    ("Quelle est la capitale ?", "Paris", "Paris ou Lyon.", False),
    # la valeur de l'autre produit, une liste incomplète ou dans un autre ordre
    (GOLD, "30 €", "Le forfait Silver coûte 30 €.", False),
    (GOLD, "30 €", "Le forfait Gold coûte 30 €.", True),
    ("Quelles couleurs ?", "rouge, bleu", "Rouge, rouge.", False),
    ("Quelles couleurs ?", "rouge, bleu", "Bleu et rouge.", True),
]


def _verdict(question: str, attendue: str | float, reponse: str) -> bool | None:
    numerique = None if isinstance(attendue, str) else float(attendue)
    return verdict_certain(question, [str(attendue)], numerique, reponse)


@pytest.mark.parametrize(("question", "attendue", "reponse", "juste"), PIEGES)
def test_piege_jamais_certain_a_tort(question: str, attendue: str | float, reponse: str, juste: bool) -> None:
    assert _verdict(question, attendue, reponse) in (None, juste)


def test_les_pieges_ne_se_taisent_pas_tous() -> None:
    assert sum(_verdict(q, a, r) is not None for q, a, r, _ in PIEGES) >= 14


def test_corpus_etiquete_jamais_certain_a_tort() -> None:
    """272 réponses de chatbot (commerce, FAQ, calcul), étiquetées par deux annotateurs qui sont d'accord."""
    lignes = [json.loads(x) for x in CORPUS.read_text(encoding="utf-8").splitlines()]
    assert len(lignes) == 272
    tort = [
        x
        for x in lignes
        if verdict_certain(x["question"], [x["reference"]], x["numeric"], x["reponse"])
        not in (None, x["juste"])
    ]
    assert not tort, tort[:3]


# --- Nombres en toutes lettres : aller et retour ---------------------------------------------------------

FR = "zéro un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize dix-sept dix-huit"
UNITES = {"fr": f"{FR} dix-neuf".split(), "en": []}
EN = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen"
UNITES["en"] = f"{EN} eighteen nineteen".split()
DIZAINES = {
    "fr": [
        "",
        "",
        "vingt",
        "trente",
        "quarante",
        "cinquante",
        "soixante",
        "soixante",
        "quatre-vingt",
        "quatre-vingt",
    ],
    "en": ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"],
}


def _fr(n: int) -> str:
    if n < 20:
        return UNITES["fr"][n]
    if n < 100:
        d, u = divmod(n, 10)
        base = DIZAINES["fr"][d]
        u += 10 * (d in (7, 9))
        if u == 0:
            return base + "s" * (d == 8)
        return f"{base} et {UNITES['fr'][u]}" if u in (1, 11) and d < 8 else f"{base}-{UNITES['fr'][u]}"
    if n < 1000:
        c, reste = divmod(n, 100)
        tete = "cent" if c == 1 else f"{UNITES['fr'][c]} cent" + "s" * (reste == 0)
        return tete if reste == 0 else f"{tete} {_fr(reste)}"
    m, reste = divmod(n, 1000)
    tete = "mille" if m == 1 else f"{_fr(m).removesuffix('s') if m % 100 in (0, 80) else _fr(m)} mille"
    return tete if reste == 0 else f"{tete} {_fr(reste)}"


def _en(n: int) -> str:
    if n < 20:
        return UNITES["en"][n]
    if n < 100:
        d, u = divmod(n, 10)
        return DIZAINES["en"][d] + (f"-{UNITES['en'][u]}" if u else "")
    if n < 1000:
        c, reste = divmod(n, 100)
        return f"{UNITES['en'][c]} hundred" + (f" and {_en(reste)}" if reste else "")
    m, reste = divmod(n, 1000)
    return f"{_en(m)} thousand" + (f" {'and ' * (reste < 100)}{_en(reste)}" if reste else "")


@pytest.mark.parametrize("langue", [_fr, _en], ids=["fr", "en"])
def test_nombre_en_lettres_relu(langue: object) -> None:
    assert callable(langue)
    tires = [
        *range(1000),
        1000,
        1001,
        1100,
        1989,
        2000,
        21_000,
        80_000,
        *random.Random(1).sample(range(10**6), 400),
    ]
    faux = [(n, langue(n)) for n in tires if [x.valeurs for x in jetons(langue(n))] != [(float(n),)]]
    assert not faux, faux[:5]


# --- Valeurs croisées avec leurs écritures et ce qui les entoure -----------------------------------------

ECRITS: dict[float, list[str]] = {
    3: ["3", "trois", "three", "**3**"],
    12: ["12", "douze", "twelve"],
    97: ["97", "quatre-vingt-dix-sept", "97,0"],
    180: ["180", "cent quatre-vingts", "$180$"],
    7646: ["7646", "7 646", "7\u202f646", "7,646", "sept mille six cent quarante-six"],
    2.5: ["2,5", "2.5"],
    2_100_000: ["2 100 000", "2,1 millions", "2.1 million"],
}
AUTRES = {3: "4", 12: "14", 97: "105", 180: "190", 7646: "7656", 2.5: "3,5", 2_100_000: "3 200 000"}
SEULS = [
    "{}",
    "{}.",
    "**{}**",
    "C'est {}.",
    "La réponse est {}.",
    "Réponse : {}",
    "It is {}.",
    "The answer is {}.",
]
SEULS += ["Le résultat est {}.", "Donc {}.", "Cela fait {}.", "« {} »", "Bonjour, il en reste {}."]
# Un mot, et la valeur n'est plus affirmée : au juge de lire.
NUANCES = [
    "Pas {}.",
    "Environ {}.",
    "Plus de {}.",
    "Ce n'est pas {}.",
    "Auparavant {}.",
    "{} ?",
    "{} ou {}.",
    "Sauf {}.",
]
NUANCES += [
    "{} au maximum.",
    "Je dirais {}.",
    "{}, mais je me trompe peut-être.",
    "Entre {} et {}.",
    "{} chacun.",
]


@pytest.mark.parametrize("valeur", ECRITS)
def test_valeur_seule_certaine(valeur: float) -> None:
    question = "Quelle est la valeur ?"
    for forme in SEULS:
        for ecrit in ECRITS[valeur]:
            assert _verdict(question, valeur, forme.format(ecrit)) is True, forme.format(ecrit)
        assert _verdict(question, valeur, forme.format(AUTRES[valeur])) is False, forme.format(AUTRES[valeur])


@pytest.mark.parametrize("nuance", NUANCES)
def test_valeur_nuancee_laissee_au_juge(nuance: str) -> None:
    for valeur, ecrits in ECRITS.items():
        for ecrit in ecrits:
            reponse = nuance.format(ecrit, AUTRES[valeur])
            assert _verdict("Quelle est la valeur ?", valeur, reponse) is None, reponse


def test_valeur_dans_une_phrase_reperee_par_les_regles() -> None:
    """Le silence du contrôle exact ne perd pas l'indice : sans juge, la règle à motifs note encore."""
    cas = Case(
        id="c-1",
        suite="s",
        question="Combien ?",
        expected="answer",
        reference="12",
        numeric=12,
        metrics=["accuracy"],
    )
    (juste,) = exact_scores(cas, "Après la casse, il en reste 12 dans la boîte.")
    (faux,) = exact_scores(cas, "Après la casse, il en reste 14 dans la boîte.")
    assert (juste.value, juste.source, faux.value, faux.source) == (1.0, "regle", 0.0, "regle")
