"""Banc « voisinage » de la pseudonymisation. Les deux autres bancs mettent une seule valeur par texte : ils ne
voyaient pas que le numéro suivant restait en clair (« BE68 … et FR76 … »), ni qu'un numéro de dossier avant
un IBAN l'avalait. Celui-ci tire des valeurs valides au hasard (graine fixe), les écrit de toutes les façons
courantes, les place côte à côte et au milieu de numéros ordinaires, puis mesure ce qui reste lisible.
Il mesure aussi l'excès (dates, montants, références) et le temps de lecture d'un texte sans espace."""

import json
import os
import random
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from evalab import pseudo as pseudo_module
from evalab.pseudo import Pseudonymiseur

Tirage = Callable[[random.Random], str]


class EnMemoire(Pseudonymiseur):
    """Détection seule : la table reste en mémoire, sans une écriture sur disque par valeur."""

    def _jeton(self, nature: str, cle: str) -> str:
        return self._jetons.setdefault(f"{nature}:{cle}", f"[{nature}-{len(self._jetons) + 1}]")


@pytest.fixture(scope="module")
def pseudo(tmp_path_factory: pytest.TempPathFactory) -> Pseudonymiseur:
    return EnMemoire(tmp_path_factory.mktemp("voisins") / "table.json")


# --- Valeurs valides tirées au hasard ------------------------------------------------------------------


def _ch(r: random.Random, n: int) -> str:
    return "".join(r.choice("0123456789") for _ in range(n))


def _gabarit(modele: str) -> Tirage:
    """« x » : un chiffre ; « L » : une majuscule."""
    return lambda r: "".join(
        r.choice("0123456789") if c == "x" else r.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") if c == "L" else c
        for c in modele
    )


# Pays et corps du compte : la clé est calculée.
COMPTES = {"FR": "x" * 23, "BE": "x" * 12, "DE": "x" * 18, "ES": "x" * 20, "IT": "L" + "x" * 22}
COMPTES |= {"LU": "x" * 16, "CH": "x" * 17, "GB": "LLLL" + "x" * 14, "NL": "LLLL" + "x" * 10}
COMPTES |= {"PT": "x" * 21, "MC": "x" * 23, "NO": "x" * 11}


def _iban(r: random.Random) -> str:
    pays = r.choice(["FR"] * 6 + list(COMPTES))
    corps = _gabarit(COMPTES[pays])(r)
    cle = 98 - int("".join(str(int(c, 36)) for c in corps + pays + "00")) % 97
    return f"{pays}{cle:02d}{corps}"


def _luhn(corps: str) -> str:
    chiffres = [int(c) for c in reversed(corps)]
    total = sum((n * 2 - 9 if n > 4 else n * 2) if i % 2 == 0 else n for i, n in enumerate(chiffres))
    return corps + str(-total % 10)


def _carte(r: random.Random) -> str:
    # Visa, Mastercard (deux séries), JCB, Discover, UnionPay : 16 chiffres.
    debut = r.choice(["4", "4", "4", "51", "55", "2221", "2720", "3530", "6011", "62"])
    return _luhn(debut + _ch(r, 15 - len(debut)))


def _amex(r: random.Random) -> str:
    return _luhn(r.choice(["34", "37"]) + _ch(r, 12))


def _nir(r: random.Random) -> str:
    departement = r.choice([f"{r.randint(1, 95):02d}"] * 9 + ["2A", "2B"])
    corps = f"{r.choice('12')}{_ch(r, 2)}{r.randint(1, 12):02d}{departement}{_ch(r, 6)}"
    return corps + f"{97 - int(corps.replace('2A', '19').replace('2B', '18')) % 97:02d}"


def _mobile(r: random.Random) -> str:
    return r.choice(["06", "07"]) + _ch(r, 8)


def _tel(r: random.Random) -> str:
    return "0" + r.choice("1234567") + _ch(r, 8)


def _email(r: random.Random) -> str:
    qui = r.choice(["jeanne", "paul.durand", "l-martin", "marie.o'connor", "prénom.nom+suivi", "h_petit"])
    return f"{qui}{_ch(r, 2)}@{r.choice(['acme.fr', 'zorglub-sa.com', 'sous.domaine.co.uk'])}"


# --- Écritures -----------------------------------------------------------------------------------------

ESPACES = [" ", "\u00a0", "\u202f", "\u2009"]
CODES_ESPACE = ["&nbsp;", "&#160;", "&#8239;"]


def _coupe(v: str, *tailles: int) -> list[str]:
    morceaux, i = [], 0
    for n in tailles:
        morceaux.append(v[i : i + n])
        i += n
    return [m for m in [*morceaux, v[i:]] if m]


def _joint(tailles: tuple[int, ...], *seps: str) -> list[Callable[[str], str]]:
    return [lambda v, s=s: s.join(_coupe(v, *tailles)) for s in seps]


PAIRES = (2, 2, 2, 2, 2)
QUATRE = (4,) * 8
ECRITURES_NIR = (1, 2, 2, 2, 3, 3)


def _p33(v: str, sep: str = " ") -> str:
    """Numéro national sans son zéro : « 6 12 34 56 78 »."""
    return sep.join(_coupe(v[1:], 1, 2, 2, 2, 2))


# Un NIR sans clé, collé, n'est reconnu qu'annoncé : toutes les tournures courantes comptent.
ANNONCES_NIR = """Mon numéro de sécurité sociale est le {}|**NIR** : {}|\\| NIR \\| {}|NIR;{}|<td>NIR</td><td>{}</td>
NIR – {}|NIR — {}|mon NIR c'est {}|NIR du patient : {}|n° de sécurité sociale de l'assuré : {}|sécurité  sociale {}
NIR (13 chiffres) : {}|num SS {}|numéro de SS : {}|NSS {}|"nir_assure": "{}"|"numero_securite_sociale": "{}"|Ma sécu, c'est bien le {}"""
ANNONCES_NIR = [x.replace("¦", "|") for x in ANNONCES_NIR.replace("\\|", "¦").replace("\n", "|").split("|")]


ECRITURES: dict[str, tuple[Tirage, list[Callable[[str], str]]]] = {
    "téléphone": (
        _tel,
        [
            *_joint(
                PAIRES, *ESPACES, *CODES_ESPACE, ".", "-", "\u2011", "\u2013", "", "/", " / ", " - ", "  "
            ),
            *_joint((4, 2, 2, 2), " ", "."),
            *_joint((2, 4, 4), " "),
            *_joint((4, 3, 3), " ", "."),
            *_joint((2, 3, 3, 2), " "),
            lambda v: "({}) {} {} {} {}".format(*_coupe(v, *PAIRES)),
            lambda v: "{}\u00a0{} {}\u00a0{} {}".format(*_coupe(v, *PAIRES)),
            lambda v: "{} {}\u200b {} {} {}".format(*_coupe(v, *PAIRES)),
            lambda v: f"+33 {_p33(v)}",
            lambda v: f"+33{v[1:]}",
            lambda v: f"+33{_p33(v)}",
            lambda v: f"+33(0){v[1:]}",
            lambda v: f"+33 (0){_p33(v)}",
            lambda v: f"+33 (0) {_p33(v)}",
            lambda v: f"+33.{_p33(v, '.')}",
            lambda v: f"+33-{_p33(v, '-')}",
            lambda v: f"(+33) {_p33(v)}",
            lambda v: f"(+33){_p33(v)}",
            lambda v: f"0033 {_p33(v)}",
            lambda v: f"0033{v[1:]}",
            lambda v: f"0033 (0){_p33(v)}",
            lambda v: f"+ 33 {_p33(v)}",
            lambda v: "+33 {} {} {}".format(*_coupe(v[1:], 3, 3, 3)),
            lambda v: "+33 {} {} 000".format(*_coupe(v[1:], 3, 3)),
            # Saisies mélangées, liens et pages web.
            lambda v: "{} {} {} {}-{}".format(*_coupe(v, *PAIRES)),
            lambda v: "{} {}.{}.{}.{}".format(*_coupe(v, *PAIRES)),
            lambda v: "{}.{}.{} {} {}".format(*_coupe(v, *PAIRES)),
            lambda v: "{} {}.{}.{}".format(*_coupe(v, 4, 2, 2, 2)),
            *_joint(
                PAIRES, "%20", "+", "_", "\u00b7", ". ", "\u2003", "\u2012", "&#8209;", "&#8201;", "&ensp;"
            ),
            lambda v: f"tel:%2B33{v[1:]}",
            lambda v: f"&#43;33 {_p33(v)}",
            lambda v: f"(0){_p33(v)}",
            lambda v: f"17:09:09 {' '.join(_coupe(v, *PAIRES))}",
            lambda v: f"2026-05-06 - {'-'.join(_coupe(v, *PAIRES))}",
            lambda v: f"{'.'.join(_coupe(v[:4], 2, 2))}.28.03.99 12h30".replace(
                "28.03.99", ".".join(_coupe(v[4:], 2, 2))
            ),
            lambda v: f"08.11.20 {'.'.join(_coupe(v, *PAIRES))}",
            lambda v: f"16.04.24. {'.'.join(_coupe(v, *PAIRES))}.",
        ],
    ),
    "mobile sans plus": (_mobile, [lambda v: f"33{v[1:]}", lambda v: f"33 {_p33(v)}"]),
    "iban": (
        _iban,
        [
            *_joint(QUATRE, *ESPACES, *CODES_ESPACE, "-", ".", "", "  "),
            lambda v: " ".join(_coupe(v.lower(), *QUATRE)),
            lambda v: " ".join(_coupe(v, 4, 5, 5, 11, 2)),
            lambda v: "\n".join(" ".join(_coupe(m, *QUATRE)) for m in _coupe(v, 12)),
            lambda v: f"IBAN{v}",
            lambda v: f"{v}BICAGRIFRPP",
            lambda v: f"{v[:2]} {v[2:4]} " + " ".join(_coupe(v[4:], *QUATRE)),
            # Collé à un nom de fichier, à un mot, coupé par une citation ou une balise.
            lambda v: f"RIB_{v}.pdf",
            lambda v: f"{v}_jean.pdf",
            lambda v: f"compte{v}",
            lambda v: " ".join(_coupe(v, *QUATRE)) + "Titulaire",
            lambda v: "Votre IBAN :\\n" + " ".join(_coupe(v, *QUATRE)),
            lambda v: "> " + "\n> ".join(" ".join(_coupe(m, *QUATRE)) for m in _coupe(v, 12)),
            lambda v: "<br>".join(" ".join(_coupe(m, *QUATRE)) for m in _coupe(v, 12)),
            *_joint(QUATRE, " - ", "%20"),
        ],
    ),
    "carte": (
        _carte,
        [
            *_joint(QUATRE, *ESPACES, *CODES_ESPACE, "-", ".", ""),
            *_joint((8,), " "),
            *_joint(QUATRE, "  ", " - "),
            lambda v: " ".join(_coupe(v, *QUATRE)) + " 123",
            lambda v: " ".join(_coupe(v, *QUATRE)) + " 12/27",
        ],
    ),
    "amex": (_amex, _joint((4, 6, 5), " ", "\u00a0", "-", "")),
    "nir": (
        _nir,
        [
            *_joint((*ECRITURES_NIR, 2), *ESPACES, *CODES_ESPACE, ".", "-", ""),
            *_joint((13,), " "),
            lambda v: " ".join(_coupe(v[:13], *ECRITURES_NIR)),
            lambda v: " ".join(_coupe(v[:13], *ECRITURES_NIR)) + f" / {v[13:]}",
            lambda v: " ".join(_coupe(v[:13], *ECRITURES_NIR)) + f" clé {v[13:]}",
            lambda v: f"NIR : {v[:13]}",
            lambda v: f"numéro de sécurité sociale {v[:13]}",
            lambda v: "  ".join(_coupe(v, *ECRITURES_NIR, 2)),
            lambda v: f"{v[:13]} clé {v[13:]}",
            lambda v: f"{v[:13]} / {v[13:]}",
            lambda v: f"{v[:13]} ({v[13:]})",
            *(lambda v, m=m: m.format(v[:13]) for m in ANNONCES_NIR),
        ],
    ),
    "adresse": (
        _email,
        [
            lambda v: v,
            str.upper,
            lambda v: f"mailto:{v}",
            lambda v: f"<{v}>",
            lambda v: v.replace("@", "&#64;"),
            lambda v: "https://site.fr/stop?email=" + v.replace("@", "%40"),
            lambda v: f"[{v}](mailto:{v})",
        ],
    ),
}
# Numéros étrangers : « x » est tiré au hasard, l'indicatif et le premier chiffre sont vrais.
ETRANGERS = """+32 47x xx xx xx|+32 2 xxx xx xx|+32xxxxxxxxx|0032 47x xx xx xx|+41 79 xxx xx xx|+41 (0)79 xxx xx xx
00 41 79 xxx xx xx|+44 7xxx xxxxxx|+44 20 xxxx xxxx|+44 (0)20 xxxx xxxx|+1 4xx-xxx-xxxx|+1 (4xx) xxx-xxxx
+14xxxxxxxxx|+212 6 xx xx xx xx|+213 5xx xx xx xx|+216 2x xxx xxx|+352 621 xxx xxx|+49 151 xxxxxxxx
+34 6xx xx xx xx|+39 3xx xxx xxxx|+351 9xx xxx xxx|+225 07 xx xx xx xx|+237 6 xx xx xx xx|+262 692 xx xx xx
+590 690 xx xx xx|+377 9x xx xx xx""".replace("\n", "|").split("|")
CONTEXTES = """Contact : {} merci.|{}|({})|« {} »|"{}"|Contact:{}|<td>{}</td>|**{}**|{{"valeur":"{}"}}|a;{};b|{}.
{}, puis|le {} ?|n° {}|={}|{} !|- {}|\t{}\t""".replace("\n", "|").split("|")

SEPARATEUR = re.compile(r"[\W_]")
JETON = re.compile(r"\[(?:IBAN|CARTE|NIR|TEL|EMAIL)-\d+\]")


def _reste(valeur: str, sortie: str) -> int:
    """Longueur du plus long morceau de la valeur encore lisible, séparateurs mis à part."""
    lisible = "\n".join(SEPARATEUR.sub("", m) for m in JETON.split(sortie)).upper()
    compact = SEPARATEUR.sub("", valeur).upper()
    n = 0
    for i in range(len(compact)):
        while i + n < len(compact) and compact[i : i + n + 1] in lisible:
            n += 1
    return n


@pytest.mark.parametrize("nature", ECRITURES)
def test_ecritures_masquees(pseudo: Pseudonymiseur, nature: str) -> None:
    r, (tire, ecritures) = random.Random(nature), ECRITURES[nature]
    fuites = []
    for numero, ecrit in enumerate(ecritures):
        for contexte in CONTEXTES:
            valeur = tire(r)
            texte = contexte.format(ecrit(valeur))
            # L'indicatif remplace le zéro : les neuf derniers chiffres suffisent à rappeler la personne.
            cherche = valeur[1:] if nature in ("téléphone", "mobile sans plus") else valeur
            if _reste(cherche, sortie := pseudo.texte(texte)) >= 6:
                fuites.append((numero, texte, sortie))
    assert not fuites, f"{len(fuites)} fuites : {fuites[:5]}"


def test_telephones_etrangers_masques(pseudo: Pseudonymiseur) -> None:
    r = random.Random("étrangers")
    fuites = []
    for modele in ETRANGERS:
        for contexte in CONTEXTES:
            valeur = _gabarit(modele)(r)
            if _reste(valeur, sortie := pseudo.texte(contexte.format(valeur))) >= 6:
                fuites.append((valeur, sortie))
    assert not fuites, f"{len(fuites)} fuites : {fuites[:5]}"


# --- Voisinage -----------------------------------------------------------------------------------------

VOISINS: list[Tirage] = [
    *map(
        _gabarit,
        """commande xxxxxx|commande n° 2024-xxxx|dossier LLxx xxxx|réf. LLxx|7 xxx,xx €|75xxx Paris|client xxxxxxxx
1x|lot 2x|9h30|BIC AGRIFRPP|le montant|12/05/2024|facture FAxxxxxx""".replace("\n", "|").split("|"),
    )
]
LIENS = [" "] * 4 + [
    " et ",
    " ou ",
    ", ",
    " / ",
    "\n",
    " - ",
    "; ",
    " \\ ",
    "\t",
    " puis ",
    " (",
    ". ",
    " : ",
    " ; soit ",
]
CLASSIQUES = {
    "iban": [_joint(QUATRE, s)[0] for s in (" ", " ", "", "\u202f", "-")],
    "carte": [_joint(QUATRE, s)[0] for s in (" ", " ", "", "\u00a0", "-")],
    "amex": [_joint((4, 6, 5), s)[0] for s in (" ", "")],
    "nir": [_joint((*ECRITURES_NIR, 2), s)[0] for s in (" ", " ", "", ".")],
    "téléphone": [
        *[_joint(PAIRES, s)[0] for s in (" ", " ", "", ".", "-")],
        lambda v: f"+33 {_p33(v)}",
        lambda v: f"+33{v[1:]}",
    ],
    "adresse": [lambda v: v],
}


def test_valeurs_voisines_masquees(pseudo: Pseudonymiseur) -> None:
    """Deux à quatre éléments par texte. Un hasard de clé (Luhn, mod 97) entre deux voisins peut encore laisser
    un morceau : jamais une valeur entière, et moins d'une valeur sur deux mille."""
    r = random.Random(20)
    entieres, morceaux, abimes, valeurs = [], [], [], 0
    for _ in range(6000):
        elements = []
        for _ in range(r.randint(2, 4)):
            if r.random() < 0.62:
                nature = r.choice(["iban", *CLASSIQUES])
                valeur = ECRITURES[nature][0](r)
                elements.append((valeur, r.choice(CLASSIQUES[nature])(valeur), nature))
            else:
                elements.append(("", r.choice(VOISINS)(r), ""))
        texte = elements[0][1] + "".join(r.choice(LIENS) + e[1] for e in elements[1:])
        sortie = pseudo.texte(texte)
        for valeur, ecrit, nature in elements:
            if not nature:
                abimes += [(texte, sortie)] if ecrit not in sortie else []
                continue
            valeurs += 1
            cherche = valeur[1:] if nature == "téléphone" else valeur
            reste = _reste(cherche, sortie)
            entieres += [(texte, sortie)] if reste >= len(cherche) - 2 else []
            morceaux += [(texte, sortie)] if 6 <= reste < len(cherche) - 2 else []
    assert valeurs > 10_000
    assert not entieres, f"{len(entieres)} valeurs en clair sur {valeurs} : {entieres[:5]}"
    assert len(morceaux) <= valeurs / 2000, f"{len(morceaux)} morceaux : {morceaux[:5]}"
    assert len(abimes) <= valeurs / 1000, f"{len(abimes)} numéros ordinaires abîmés : {abimes[:5]}"


# --- Excès ---------------------------------------------------------------------------------------------


def _siret(r: random.Random) -> str:
    v = _luhn(r.choice(["30", "33", "36", "38", "39", *"456789"]) + _ch(r, 13))[:14]
    v = _luhn(v[:13])
    return r.choice([" ".join(_coupe(v, 3, 3, 3, 5)), f"SIRET {v}", f"n° SIRET : {v}", f"le SIRET est {v}"])


# Un texte ordinaire par gabarit. Les nombres y sont tirés au hasard ; aucun n'est une donnée personnelle.
ORDINAIRES = """le 05/12/2024 à 10h30|le 05-12-2024 10h30|le 05.12.2024 10:30|le 05.12.24 10.30|le 05 12 2024 10 h
2024-12-0xT10:3x:45Z|2024-12-05 10:3x:4x|2024120510xxxx|du 05.12.2024 au 12.01.2025|du 05-12-2024 au 09-12-2024 12h
08:30-12:30 / 13:30-18:00|de 08h30 à 12h30|09 h 30 – 12 h 00|entre 10 et 12 jours|de 48 heures et 12 minutes
de 12 à 24 mois, de 10 000 à 25 000 personnes, de 2020 à 2024|1 234,56 €|+15 000 000 €|+150 000 000 €
+1 250 000 €|2 005 000 000 €|2 8xx 000 000 000 €|4 5xx 000 000 000 €|12.345.678,90 €|$1,234,567.89
+150 000 000 habitants|un écart de -4 512,30 €|2021 : 4 512, 2022 : 3 298, 2023 : 12 750|12 45 67 89 23 56 78 90
commande n° 2024-06xxxx|commande n° 24121800xxxxx|dossier ABxx xxxx xxxx|dossier LLxx xxxx xxxx xxxx
facture FA2024-00xxx|référence 1 23 45 67 890 1xx|colis 6A1234567xxxx|ticket 2024-12-18-00xxx|SIREN 552 100 554
TVA FR40 552100554|EAN 30176204xxxxx|ISBN 978-2-07-03xxxx-8|IMEI 3569380356xxxxx|code postal 75012, 69003, 13001
version 1.2.3 puis 1.2.4-rc1|IP 192.168.1.10, 10.0.0.xx et 192.168.100.200:8080|ISO 9001:2015, NF 525
période 2024-0x-1x - 2024-0x-2x|2024-0x-1x – 2025-1x-2x|du 05-01-2024 - 1x-02-2024|05/0x/2024 / 1x/02/2024
05-01-24 - 1x-02-24|2025-04-14 - 95xxxx|CMD-0383xx 2024-03-06|2024-0x-1x 2024-0x-2x|05-01-24 1x-02-24
55 600 817 + 33 326 883|+48.856614, +2.352222|loi n° 2004-575 du 21 juin 2004|article L121-16-1 du code|48.85xxxx, 2.35xxxx|Pi vaut 3.141592653589793
0,000123456789|horodatage 17333946xxxxx|composez le 36 39|numéro vert 0 800 123 456|ratio 16/9, 4K, 60 i/s
0x1F2A 0x00FF 0x1234|chapitre 3.2.1, page 12, ligne 45|score 21-19, 18-21, 21-15|taille 38/40, réf. 12-34""".replace(
    "\n", "|"
).split("|")
TIRES: dict[str, Tirage] = {
    "siret": _siret,
    "empreinte": lambda r: f"sha256 {r.getrandbits(256):064x}, commit {r.getrandbits(160):040x}",
    "uuid": lambda r: "-".join(_coupe(f"{r.getrandbits(128):032x}", 8, 4, 4, 4, 12)),
}


def test_texte_ordinaire_intact(pseudo: Pseudonymiseur) -> None:
    r = random.Random(3)
    abimes: dict[str, list[str]] = {}
    for modele, tire in [*((m, _gabarit(m)) for m in ORDINAIRES), *TIRES.items()]:
        for _ in range(60):
            texte = tire(r)
            if (sortie := pseudo.texte(texte)) != texte:
                abimes.setdefault(modele, []).append(f"{texte} -> {sortie}")
    # Un numéro de 14 chiffres sur trente environ se lit comme une carte Diners : seul excès admis.
    assert sum(map(len, abimes.values())) <= 5, {m: (len(a), a[0]) for m, a in abimes.items()}


# --- Temps ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "texte",
    [
        "x" * 60_000,  # cellule géante : l'adresse se cherchait depuis chaque caractère
        "Clé ab12"
        + "c0" * 62,  # empreinte SHA-512 : les groupes d'un IBAN se découpaient de 200 millions de façons
        "FR76" + "12" * 2000 + "é",
        "a@" + "b." * 20_000,
        "1 " * 20_000,
        "AB12 " * 8_000,
        "+1" * 20_000,
        "'a" * 1_500,
        "001 " * 15_000,
        "002 145 387 " * 5_000,
        "sécu " * 10_000,
        "FR76\n        " * 5_000,
    ],
    ids=lambda t: t[:12],
)
def test_lecture_en_temps_lineaire(pseudo: Pseudonymiseur, texte: str) -> None:
    debut = time.perf_counter()
    pseudo.texte(texte)
    pseudo.contient_donnee(texte)
    assert time.perf_counter() - debut < 3.0


def test_jetons_d_une_table_existante_gardes(tmp_path: Path) -> None:
    """Table écrite par une version précédente : les nouvelles clés ne changent pas le jeton d'une personne."""
    table = tmp_path / "table.json"
    table.write_text(
        '{"TEL:+33612345678": "[TEL-7]", "NIR:185057800608491": "[NIR-4]", "TEL:0698765432": "[TEL-8]"}',
        encoding="utf-8",
    )
    p = Pseudonymiseur(table)
    assert p.texte("+33 612 345 678") == "[TEL-7]"
    assert p.texte("1 85 05 78 006 084 91") == "[NIR-4]"
    assert p.texte("+33 6 98 76 54 32") == p.texte("33698765432") == "[TEL-8]"


def test_nir_sans_cle_suivi_d_un_telephone(pseudo: Pseudonymiseur) -> None:
    """Le « 07 » du mobile passait pour la clé du NIR : huit chiffres du téléphone restaient."""
    r = random.Random(8)
    for _ in range(300):
        nir, tel = _nir(r)[:13], _mobile(r)
        sortie = pseudo.texte(" ".join(_coupe(nir, *ECRITURES_NIR)) + " " + " ".join(_coupe(tel, *PAIRES)))
        assert re.fullmatch(r"\[NIR-\d+\] \[TEL-\d+\]", sortie), (nir, tel, sortie)
        sortie = pseudo.texte(f"{' '.join(_coupe(nir, *ECRITURES_NIR))} ({' '.join(_coupe(tel, *PAIRES))})")
        assert re.fullmatch(r"\[NIR-\d+\] \(?\[TEL-\d+\]\)", sortie), (nir, tel, sortie)


def test_une_personne_un_jeton(tmp_path: Path) -> None:
    table = tmp_path / "table.json"
    table.write_text('{"NIR:185057800608491": "[NIR-4]"}', encoding="utf-8")
    p = Pseudonymiseur(table, ["Jean Dupont", "Lecœur"])
    assert p.texte("1 85 05 78 006 084") == p.texte("NIR : 1850578006084")[6:] == "[NIR-4]"
    assert (
        len({p.texte(x) for x in ("0612345678", "+330612345678", "(0)6 12 34 56 78", "+33 6 12 34 56 78")})
        == 1
    )
    noms = ["Jean Dupont", "DUPONT Jean", "jean.dupont", "jean_dupont", "**Jean** **Dupont**", "Dupont jean"]
    assert len({p.texte(x).strip("*") for x in noms}) == 1
    assert p.texte("Mme Lecoeur") == p.texte("Mme Lecœur") == "Mme [NOM-2]"
    assert p.texte("[ID-0612345678]") == "[ID-0612345678]"


def test_autre_numero_pres_d_un_nir_annonce(pseudo: Pseudonymiseur) -> None:
    for texte in ("NIR inconnu, commande 1850578006084", "Ma sécu : voir facture 1850578006084"):
        assert pseudo.texte(texte) == texte


def test_table_ecrite_une_fois_par_texte(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mille contacts dans un texte : la table était réécrite mille fois (22 s)."""
    ecritures = []
    vraie = pseudo_module.ecrire_table
    monkeypatch.setattr(pseudo_module, "ecrire_table", lambda c, v: (ecritures.append(c), vraie(c, v)))
    p = Pseudonymiseur(tmp_path / "table.json")
    sortie = p.texte("\n".join(f"Client {i} ; 06{i:08d}" for i in range(1000)))
    assert len(ecritures) == 2  # la table et ses dates
    assert sortie.count("[TEL-") == 1000 and "[TEL-1000]" in sortie
    assert Pseudonymiseur(tmp_path / "table.json").texte("0600000999") == "[TEL-1000]"


# --- Tour 20, 2e relecture --------------------------------------------------------------------------------

LISTES_NIR = (
    r"""NIR : {}, conjoint : {}|nir¶{}¶{}¶{}|id;nir¶12;{}¶13;{}|{"nir": ["{}", "{}"]}|NIR : {} 06 12 34 56 78
NIR : {} 75008 Paris|NIR de l'assuré né le 12/05/1985 : {}""".replace("\n", "|")
    .replace("¶", "\n")
    .split("|")
)


@pytest.mark.parametrize("modele", LISTES_NIR)
def test_nir_annonce_une_fois_pour_toute_la_liste(pseudo: Pseudonymiseur, modele: str) -> None:
    r = random.Random(20)
    for _ in range(100):
        texte = re.sub(r"\{\}", lambda _: _nir(r)[:13], modele)
        sortie = pseudo.texte(texte)
        assert not re.search(r"\d{13}|06 12", sortie), (texte, sortie)
        assert pseudo.texte(sortie) == sortie and not pseudo.contient_donnee(sortie), sortie


def test_suite_d_un_nir_sans_cle_gardee(pseudo: Pseudonymiseur) -> None:
    for suite in ("12/05/2024", "39 ans", "75008 Paris", "12h30", "12:30", "10 h"):
        assert re.fullmatch(rf"\[NIR-\d+\] {suite}", pseudo.texte(f"1 85 05 78 006 084 {suite}")), suite


ECRITS_NOMS = {
    "Jean-Pierre Le Goff": ["LE GOFF Jean-Pierre", "Le Goff, Jean-Pierre", "LE GOFF;Jean-Pierre"],
    "José Da Silva": ["Da Silva José", "da silva, josé", "Jos\\u00e9 Da Silva", "Jos%C3%A9%20Da%20Silva"],
    "Marie de La Tour": ["DE LA TOUR Marie", "marie.de.la.tour"],
    "Jean Dupont": [
        *("DUPONT, Jean", "Dupont;Jean", 'Dupont";"Jean', "Dupont | Jean", "Dupont</td><td>Jean"),
        *("Dupont\nPrénom : Jean", 'Dupont", "prenom": "Jean', "Jean%20Dupont", "Dupont        | Jean"),
    ],
}


def test_nom_dans_un_formulaire_ou_un_tableau(tmp_path: Path) -> None:
    p = Pseudonymiseur(tmp_path / "t.json", list(ECRITS_NOMS))
    for nom, ecrits in ECRITS_NOMS.items():
        jeton = p.texte(nom)
        assert re.fullmatch(r"\[NOM-\d\]", jeton)
        for ecrit in ecrits:
            assert p.texte(f"Mme « {ecrit} » a écrit") == f"Mme « {jeton} » a écrit", ecrit
    assert p.texte("https://x.fr/?q=Jean+Dupont&p=1+2") == f"https://x.fr/?q={p.texte('Jean Dupont')}&p=1 2"


def test_noms_qui_se_lisent_pareil_un_seul_jeton(tmp_path: Path) -> None:
    """Le jeton dépendait de l'ordre d'un ensemble, donc de la commande."""
    noms = ["Rene Lefevre", "René Lefèvre"]
    cles = {
        Pseudonymiseur(tmp_path / "t.json", liste)._cle_nom("RENE LEFEVRE") for liste in (noms, noms[::-1])
    }
    assert cles == {"rené lefèvre"}


@pytest.mark.parametrize(
    "ecrit",
    [
        *(
            "+49 30/12345678",
            "+49 (0)30/1234567",
            "+32 2/123.45.67",
            "+32 (0)475/12.34.56",
            "+33  6  12  34  56  78",
        ),
        *("https://x.fr/?iban=FR76+3000+6000+0112+3456+7890+189", "https://x.fr/?nir=2+45+02+31+458+727"),
        *("https://x.fr/?carte=4662+2181+0931+9870", "https://x.fr/?tel=%2B33+6+12+34+56+78"),
        *("https://x.fr/?tel=%2B33%20%280%294%2045%2038%2096%2013", "**FR76** 3000 6000 0112 3456 7890 189"),
    ],
)
def test_ecritures_de_lien_et_barres(pseudo: Pseudonymiseur, ecrit: str) -> None:
    assert not re.search(r"\d{2}", re.sub(JETON, "", pseudo.texte(ecrit))), pseudo.texte(ecrit)


def test_horaires_et_pourcentages_intacts(pseudo: Pseudonymiseur) -> None:
    for texte in ("Horaires 09.00-12.00 14.00-18.00", "remise 50%20 personnes", "a%26b, C:\\users\\u00"):
        assert pseudo.texte(texte) == texte


# --- La table : pannes, autre processus -------------------------------------------------------------------


def _table(p: Path) -> dict[str, str]:
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def test_ecriture_ratee_puis_reprise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Après une écriture refusée, la reprise rendait un jeton absent du disque, donné ensuite à quelqu'un d'autre."""
    table = tmp_path / "t.json"
    p = Pseudonymiseur(table)
    p.texte("zero@b.fr")
    monkeypatch.setattr(pseudo_module, "ATTENTE_FICHIER", 0.05)

    def refuse(a: str, b: Path) -> None:
        raise PermissionError(13, "Accès refusé", str(b))

    with monkeypatch.context() as m:
        m.setattr(pseudo_module.os, "replace", refuse)
        with pytest.raises(pseudo_module.TableVerrouillee, match="autre programme"):
            p.texte("jean@client.fr")
    assert not list(tmp_path.glob(".pseudonymes-*"))  # aucune valeur en clair oubliée, verrou rendu
    jean, paul = p.texte("jean@client.fr"), Pseudonymiseur(table).texte("paul@client.fr")
    assert jean != paul and _table(table)["EMAIL:jean@client.fr"] == jean
    assert p.texte("zero@b.fr") == "[EMAIL-1]"


def test_fichier_occupe_un_instant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sous Windows, une lecture par une autre commande refuse le remplacement pendant quelques millisecondes."""
    vrai, refus = os.replace, [1, 2, 3]

    def occupe(a: str, b: Path) -> None:
        if refus:
            refus.pop()
            raise PermissionError(13, "occupé")
        vrai(a, b)

    monkeypatch.setattr(pseudo_module.os, "replace", occupe)
    assert Pseudonymiseur(tmp_path / "t.json").texte("a@b.fr") == "[EMAIL-1]"
    assert _table(tmp_path / "t.json") == {"EMAIL:a@b.fr": "[EMAIL-1]"}


def test_table_effacee_pendant_la_vie_de_l_instance(tmp_path: Path) -> None:
    table = tmp_path / "t.json"
    p = Pseudonymiseur(table)
    assert p.texte("a@b.fr 0612345678") == "[EMAIL-1] [TEL-1]"
    for f in tmp_path.glob("*.json"):
        f.unlink()
    assert p.texte("a@b.fr puis c@d.fr puis a@b.fr") == "[EMAIL-2] puis [EMAIL-3] puis [EMAIL-2]"
    assert p.texte("0698765432") == "[TEL-2]"  # [TEL-1] est peut-être encore cité par une réponse
    assert set(_table(table).values()) == {"[EMAIL-2]", "[EMAIL-3]", "[TEL-2]"}


def test_provisoire_oublie_efface_a_la_purge(tmp_path: Path) -> None:
    for nom in (".pseudonymes-abc", ".pseudonymes-verrou", ".pseudonymes-neuf"):
        (tmp_path / nom).write_text("{}", encoding="utf-8")
    for nom in (".pseudonymes-abc", ".pseudonymes-verrou"):
        os.utime(tmp_path / nom, (0, 0))
    pseudo_module.effacer_provisoires(tmp_path)
    assert sorted(f.name for f in tmp_path.iterdir()) == [".pseudonymes-neuf", ".pseudonymes-verrou"]


CONCURRENT = """
import sys, json
from pathlib import Path
from evalab.pseudo import Pseudonymiseur
p = Pseudonymiseur(Path(sys.argv[1]))
print(json.dumps({v: Pseudonymiseur(Path(sys.argv[1])) and p.texte(v) for v in (f"{sys.argv[2]}{i}@b.fr" for i in range(60))}))
"""


def test_trois_commandes_sur_la_meme_table(tmp_path: Path) -> None:
    table = tmp_path / "t.json"
    lances = [
        subprocess.Popen([sys.executable, "-c", CONCURRENT, str(table), x], stdout=subprocess.PIPE, text=True)
        for x in "xyz"
    ]
    rendus = {f"EMAIL:{v}": j for q in lances for v, j in json.loads(q.communicate(timeout=60)[0]).items()}
    assert len(rendus) == len(set(rendus.values())) == 180
    assert _table(table) == rendus


# Exemples publiés par le registre ISO 13616, un par longueur et par grand pays.
IBANS_DU_REGISTRE = [
    "NO9386011117947",
    "BE68539007547034",
    "DK5000400440116243",
    "FI2112345600000785",
    "NL91ABNA0417164300",
    "MK07250120000058984",
    "SI56263300012039086",
    "AT611904300234573201",
    "EE382200221020145685",
    "LT121000011101001000",
    "LU280019400644750000",
    "CH9300762011623852957",
    "HR1210010051863000160",
    "LV80BANK0000435195001",
    "BG80BNBG96611020345678",
    "DE89370400440532013000",
    "GB29NWBK60161331926819",
    "IE29AIBK93115212345678",
    "AE070331234567890123456",
    "IL620108000000099999999",
    "GI75NWBK000000007099453",
    "ES9121000418450200051332",
    "CZ6508000000192000145399",
    "SE4550000000058398257466",
    "SA0380000000608010167519",
    "PT50000201231234567890154",
    "TR330006100519786457841326",
    "IS140159260076545510730339",
    "FR1420041010050500013M02606",
    "IT60X0542811101000000123456",
    "GR1601101250000000012300695",
    "MC5811222000010123456789030",
    "PL61109010140000071219812874",
    "HU42117730161111101800000000",
    "CY17002001280000001200527600",
    "AZ21NABZ00000000137010001944",
    "BR1800360305000010009795493C1",
    "UA213223130000026007233566001",
    "QA58DOHB00001234567890ABCDEFG",
    "JO94CBJO0010000000000131000302",
    "KW81CBKU0000000000001234560101",
    "MT84MALT011000012345MTLCAST001S",
    "LC55HEMM000100010012001200023015",
]


@pytest.mark.parametrize("iban", IBANS_DU_REGISTRE)
def test_iban_de_chaque_longueur(pseudo: Pseudonymiseur, iban: str) -> None:
    """Le pays dit où l'IBAN s'arrête : le mot collé derrière reste."""
    for ecrit in (iban, " ".join(re.findall(".{1,4}", iban))):
        assert re.fullmatch(r"Compte \[IBAN-\d+\] 42 merci", pseudo.texte(f"Compte {ecrit} 42 merci")), ecrit
    assert re.fullmatch(r"\[IBAN-\d+\]Titulaire", pseudo.texte(f"{iban}Titulaire"))


# --- Tour 20, 3e relecture --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "suite",
    [
        *(
            " né le 12-05-1985 75008 Paris",
            ", embauché le 2024-05-12 75008 Paris",
            ". Demande n° 2026051200123",
        ),
        *('", "created_at": 1766400000123}', " ; code-barres 2012345678901", " client 2705123456789"),
        *(" le 1766400000123", ";1766400000123;ok", "\nReçu le 12 05 1985 75008"),
    ],
)
@pytest.mark.parametrize("annonce", ["", "NIR ", '{"nir": "'])
def test_treize_chiffres_derriere_un_nir_gardes(pseudo: Pseudonymiseur, annonce: str, suite: str) -> None:
    """« [NIR-1] » annonçait n'importe quels treize chiffres : dates, horodatages et références détruits."""
    sortie = pseudo.texte(f"{annonce}185057800608491{suite}")
    assert sortie.count("[NIR-") == 1 and sortie.endswith(suite), sortie
    assert pseudo.texte(sortie) == sortie


def test_date_et_code_postal_ne_font_pas_un_nir(pseudo: Pseudonymiseur) -> None:
    for texte in ("NIR en attente, né le 12-05-1985 75008 Paris", "code INSEE 75056, EAN 2012345678901"):
        assert pseudo.texte(texte) == texte


GENS = ["Jean Dupont", "Jean Martin", "Thomas Bernard", "Marie Martin", "Karim Garcia"]
DEUX_PERSONNES = [
    ("Bonjour Mme Dupont, Jean Martin vous rappelle.", "Bonjour Mme Dupont, {1} vous rappelle."),
    ("Alice Dupont, Jean Martin", "Alice Dupont, {1}"),
    ("Alice Dupont, Jean Durand", "Alice Dupont, Jean Durand"),
    ("Dossier Dupont : Jean Martin suit l'affaire", "Dossier Dupont : {1} suit l'affaire"),
    ("Affaire Dupont / Jean Martin", "Affaire Dupont / {1}"),
    ("J'ai vu Marie, Martin et Paul.", "J'ai vu Marie, Martin et Paul."),
    ("GARCIA, Karim ; GARCIA, Karim", "{4} ; {4}"),
    ("DUPONT, Jean\nMARTIN, Jean\nGARCIA, Karim", "{0}\n{1}\n{4}"),
    ("GARCIA, Karim - GARCIA, Karim", "{4} - {4}"),
    ("DUPONT, Jean Né le 12 mai", "{0} Né le 12 mai"),
    ("Nom : Dupont\nPrénom(s) : Jean", "Nom : {0}"),
    ('<td class="nom">Dupont</td><td class="prenom">Jean</td>', '<td class="nom">{0}</td>'),
    ('{"nom_client": "Dupont", "prenom_client": "Jean"}', '{"nom_client": "{0}"}'),
    ("https://x.fr/?nom=Dupont&prenom=Jean", "https://x.fr/?nom={0}"),
    ("| Dupont" + " " * 23 + "| Jean |", "| {0} |"),
]


@pytest.mark.parametrize(("texte", "attendu"), DEUX_PERSONNES)
def test_chacun_son_jeton(tmp_path: Path, texte: str, attendu: str) -> None:
    """Une ponctuation sépare aussi deux personnes : l'une recevait le jeton de l'autre."""
    p = Pseudonymiseur(tmp_path / "t.json", GENS)
    for i, nom in enumerate(GENS):
        attendu = attendu.replace(f"{{{i}}}", p.texte(nom))
    assert p.texte(texte) == attendu


def test_listes_de_personnes_au_hasard(tmp_path: Path) -> None:
    r = random.Random(21)
    prenoms, familles = (
        ["Jean", "Marie", "Paul", "Alice", "Thomas", "Karim"],
        ["Dupont", "Martin", "Bernard", "Thomas", "Garcia"],
    )
    for tour in range(60):
        gens = sorted({(r.choice(prenoms), r.choice(familles)) for _ in range(5)})
        p = Pseudonymiseur(tmp_path / f"{tour}.json", [" ".join(g) for g in gens])
        style = r.choice(["{0} {1}", "{1} {0}", "{2} {0}", "{2}, {0}", "M. {0} {1}"])
        lien = r.choice([", ", " et ", "\n", " ; ", " | ", ";", " - ", " / ", ". "])
        suite = [r.choice(gens) for _ in range(3)]
        texte = lien.join(style.format(a, b, b.upper()) for a, b in suite)
        attendu = lien.join(("M. " if "M." in style else "") + p.texte(f"{a} {b}") for a, b in suite)
        assert p.texte(texte) == attendu, (texte, gens)


def test_siret_et_telephone_colle(pseudo: Pseudonymiseur) -> None:
    for siret in (
        "FA2024-00204. 2019-03-19.",
        "SIRET 552 008 443 00012",
        "SIRET 440 048 003 00012",
        "SIRET 005 655 871 33595",
    ):
        assert pseudo.texte(siret) == siret
    for texte in ("Poste 12.06.12.34.56.78", "12.0612345678", "Réf. client 2026.06.12.34.56.78"):
        assert re.search(r"\.\[TEL-[0-9]+\]$", pseudo.texte(texte)), texte


def test_table_abimee_dite_en_clair(tmp_path: Path) -> None:
    table = tmp_path / "pseudonymes.json"
    for abime in ("", "[]", '{"TEL:0612345678": "[TEL', '{"TEL:0612345678": 3}'):
        table.write_text(abime, encoding="utf-8")
        with pytest.raises(pseudo_module.TableIllisible, match="abîmée"):
            Pseudonymiseur(table)
        assert table.read_text(encoding="utf-8") == abime
    table.unlink()
    (tmp_path / "pseudonymes-dates.json").write_text(
        '{"rangs": {"TEL": "x"}, "vu": {"[TEL-4]": null}}', encoding="utf-8"
    )
    assert Pseudonymiseur(table).texte("0612345678") == "[TEL-1]"


def test_verrou_ancien_tenu_par_un_processus_vivant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sous Windows, son effacement est refusé : la commande tournait sans fin et sans pause."""
    verrou = tmp_path / pseudo_module.VERROU
    verrou.write_text("", encoding="utf-8")
    os.utime(verrou, (0, 0))

    essais: list[Path] = []

    def refuse(self: Path, missing_ok: bool = False) -> None:
        essais.append(self)
        if len(essais) > 200:
            raise RuntimeError("tourne sans pause")
        raise PermissionError(self)

    monkeypatch.setattr(Path, "unlink", refuse)
    with (
        pytest.raises(pseudo_module.TableVerrouillee),
        pseudo_module.verrou_table(tmp_path / "t.json", attente=0.2),
    ):
        pass


def test_valeur_echue_effacee_a_la_relance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Table ouverte dans un autre programme à l'échéance : ses dates étaient déjà réécrites, et la relance
    redonnait une durée entière à la valeur échue."""
    from types import SimpleNamespace

    from evalab import mission as module

    table = tmp_path / "pseudonymes.json"
    p = Pseudonymiseur(table)
    p.texte("0612345678 0698765432")
    dates = pseudo_module.lire_dates(table)
    dates["vu"]["[TEL-1]"] = "2020-01-01"
    pseudo_module.ecrire_table(tmp_path / "pseudonymes-dates.json", dates)
    (tmp_path / "rapport.md").write_text("[TEL-2]", encoding="utf-8")
    vraie = os.replace

    def refuse(source: object, cible: object) -> None:
        if str(cible).endswith("pseudonymes.json"):
            raise PermissionError(cible)
        vraie(source, cible)  # type: ignore[call-overload]

    mission = SimpleNamespace(dossier=tmp_path)
    monkeypatch.setattr(pseudo_module, "ATTENTE_FICHIER", 0.05)
    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(pseudo_module.TableVerrouillee):
        module._elaguer_table_verrouillee(mission, table, "2021-01-01")  # type: ignore[arg-type]
    monkeypatch.setattr(os, "replace", vraie)
    assert module._elaguer_table_verrouillee(mission, table, "2021-01-01") == 1  # type: ignore[arg-type]
    assert list(json.loads(table.read_text(encoding="utf-8"))) == ["TEL:0698765432"]
    assert Pseudonymiseur(table).texte("0611111111") == "[TEL-3]"
