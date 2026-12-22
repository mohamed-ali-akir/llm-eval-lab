"""Banc « voisinage » de la pseudonymisation. Les deux autres bancs mettent une seule valeur par texte : ils ne
voyaient pas que le numéro suivant restait en clair (« BE68 … et FR76 … »), ni qu'un numéro de dossier avant
un IBAN l'avalait. Celui-ci tire des valeurs valides au hasard (graine fixe), les écrit de toutes les façons
courantes, les place côte à côte et au milieu de numéros ordinaires, puis mesure ce qui reste lisible.
Il mesure aussi l'excès (dates, montants, références) et le temps de lecture d'un texte sans espace."""

import random
import re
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
