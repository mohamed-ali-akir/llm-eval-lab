"""Texte découpé en jetons comparables : nombres (en chiffres ou en lettres, français et anglais), unités, mots.

Deux écritures d'une même valeur donnent les mêmes jetons : « 1 290 € », « 1290 euros » et « mille deux cent
quatre-vingt-dix euros ». Une écriture ambiguë garde toutes ses lectures (« 1,500 » : 1,5 ou 1 500).
"""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cache

ESPACES = " \u00a0\u202f\u2009\u2007"
_MOINS = "-\u2212\u2013"


@dataclass(frozen=True)
class Jeton:
    forme: str  # mot sans accent ni majuscule, unité (« € »), signe ; vide pour un nombre
    brut: str
    valeurs: tuple[float, ...] = ()  # lectures possibles d'un nombre, la décimale d'abord

    @property
    def est_nombre(self) -> bool:
        return bool(self.valeurs)


type _Regle = tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]]
# LaTeX : espaces fines, séparateurs entre accolades, habillage.
_LATEX: list[_Regle] = [
    (re.compile(r"\\[,;:!]|\\ |(?<=\d)~(?=\d)"), "\u202f"),
    (re.compile(r"\{([.,])\}"), r"\1"),
    (re.compile(r"\\(?:text|textbf|mathrm|mathbf|boxed)\{([^{}]*)\}"), r"\1"),
    (re.compile(r"\\[dt]?frac\{(\d+)\}\{(\d+)\}"), r"\1/\2"),
    (re.compile(r"\\(?:times|cdot)\b"), "×"),
    (re.compile(r"\\([%$€#])"), r"\1"),
    (re.compile(r"\\[()\[\]]"), " "),
    (re.compile(r"(?<![\w$])\$(?=\S)([^$\n]*[^$\s])\$(?!\d)"), r"\1"),
]
_NETTOYAGE: list[_Regle] = [
    # Marqueurs de citation (« [1] », « [2][3] », « 【4†source】 ») : pas des nombres de la réponse.
    (re.compile(r"\[\d+(?:\s*[-,]\s*\d+)*\]|【[^【】]*】"), " "),
    *_LATEX,
    # Markdown, sans perdre une multiplication (« 7*15 »).
    (re.compile(r"(?<=\d) ?\* ?(?=\d)"), "×"),
    (re.compile(r"[*`]|(?<!\w)_++|(?<!_)_++(?!\w)|^#+ ", re.MULTILINE), ""),
    (re.compile(r"[’ʼ]"), "'"),
    (re.compile(r"n't\b", re.IGNORECASE), " not"),
    (re.compile(r"\b(it|that|what|there|here|who|where)'s\b", re.IGNORECASE), r"\1 is"),
    # Homographes une fois l'accent ou l'apostrophe perdus : « né » et « ne », « où » et « ou », « à l'est ». La
    # marque ajoutée est une lettre que personne n'écrit : aucun autre mot ne se confond avec eux.
    (re.compile(r"\b(né|où|l'est)\b", re.IGNORECASE), "\\1\u02b9"),
    (re.compile(r"\bd'après\b", re.IGNORECASE), "selon"),
    # Entre deux nombres, un tiret est une soustraction ou un intervalle.
    (re.compile(r"(?<=\d) ?[-\u2013\u2014] ?(?=\d)"), " \u2212 "),
    (re.compile(r"\.{2,}"), "\u2026"),
    # Sigles à points : « D.C. », « p.m. ».
    (re.compile(r"\b(?:[^\W\d_]\.){2,}"), lambda m: m.group(0).replace(".", "")),
    # « 9.30 am » : le point anglais des heures ; « .5 » : zéro sous-entendu.
    (re.compile(r"\b(\d{1,2})\.(\d{2})(?=\s?[ap]m\b)", re.IGNORECASE), r"\1:\2"),
    (re.compile(r"(?<![\w.,])\.(?=\d)"), "0."),
]
_DECOUPE = re.compile(
    r"(?P<pseudo>\[[A-Z]+-\d+\])"
    r"|(?P<heure>\d{1,2}:\d{2}(?![:\d]))"
    r"|(?P<barre>\d+(?:/\d+)+)"
    rf"|(?P<nombre>(?:(?<![\w)\]%])[{_MOINS}])?"
    rf"(?:\d{{1,3}}(?:[{ESPACES}]\d{{3}})+(?!\d)(?:[.,]\d+)?"
    r"|\d{1,3}(?P<sep>[.,'])\d{3}(?:(?P=sep)\d{3})*(?!\d)(?:[.,]\d+)?"
    r"|\d+(?:[.,]\d+)?))"
    r"|(?P<code>(?<!\d)[^\W\d_]+\d\w*)"
    r"|(?P<mot>[^\W\d_]+(?:'(?=\w))?)"
    r"|(?P<signe>\n|\S)"
)
_GROUPES = re.compile(r"(\d{1,3})([.,'])(\d{3}(?:\2\d{3})*)(?:[.,](\d+))?")


def sans_accents(texte: str) -> str:
    decompose = unicodedata.normalize("NFKD", texte.lower().replace("œ", "oe").replace("æ", "ae"))
    return "".join(c for c in decompose if not unicodedata.combining(c))


def _en_chiffres(brut: str) -> tuple[float, ...]:
    """Lectures d'un nombre écrit en chiffres ; aucune pour un code (« 01.234.567 »)."""
    signe = -1.0 if brut[0] in _MOINS else 1.0
    chiffres = re.sub(f"[{ESPACES}]", "", brut.lstrip(_MOINS))
    m = _GROUPES.fullmatch(chiffres)
    if m is None or m.group(1).startswith("0"):
        if len(re.findall("[.,']", chiffres)) > 1 or "'" in chiffres:
            return ()
        return (signe * float(chiffres.replace(",", ".")),)
    milliers = signe * float(m.group(1) + m.group(3).replace(m.group(2), "") + "." + (m.group(4) or "0"))
    if m.group(2) == "'" or m.group(4) or len(m.group(3)) > 3:
        return (milliers,)
    return (signe * float(f"{m.group(1)}.{m.group(3)}"), milliers)


_PETITS_FR = [
    "zero",
    "un",
    "deux",
    "trois",
    "quatre",
    "cinq",
    "six",
    "sept",
    "huit",
    "neuf",
    "dix",
    "onze",
    "douze",
    "treize",
    "quatorze",
    "quinze",
    "seize",
    "dix sept",
    "dix huit",
    "dix neuf",
]
_DIZAINES_FR = {
    "vingt": 20,
    "trente": 30,
    "quarante": 40,
    "cinquante": 50,
    "soixante": 60,
    "septante": 70,
    "quatre vingt": 80,
    "huitante": 80,
    "octante": 80,
    "nonante": 90,
}
_PETITS_EN = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_DIZAINES_EN = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_FACTEURS = {
    "mille": 10**3,
    "thousand": 10**3,
    "million": 10**6,
    "millions": 10**6,
    "milliard": 10**9,
    "milliards": 10**9,
    "billion": 10**9,
    "billions": 10**9,
}
_MOTS_MAX = 7  # « dix neuf cent quatre vingt dix neuf »


@cache
def _lexique() -> dict[str, int]:
    """Écritures en lettres de 0 à 1999 (français, « dix-neuf cent … » compris) et de 0 à 2099 (anglais)."""
    fr = {mot: n for n, mot in enumerate(_PETITS_FR)} | {"une": 1, "quatre vingts": 80}
    for dizaine, base in _DIZAINES_FR.items():
        fr[dizaine] = base
        for n in range(1, 20 if dizaine in ("soixante", "quatre vingt") else 10):
            fr[f"{dizaine} {_PETITS_FR[n]}"] = base + n
            if n in (1, 11):
                fr[f"{dizaine} et {_PETITS_FR[n]}"] = base + n
        fr[f"{dizaine} une"] = fr[f"{dizaine} et une"] = base + 1
    en = {mot: n for n, mot in enumerate(_PETITS_EN)}
    for rang, dizaine in enumerate(_DIZAINES_EN, start=2):
        en[dizaine] = rang * 10
        en |= {f"{dizaine} {_PETITS_EN[n]}": rang * 10 + n for n in range(1, 10)}
    tout = fr | en
    for centaines in range(1, 20):
        tete = "cent" if centaines == 1 else f"{_PETITS_FR[centaines]} cent"
        tout |= {tete: centaines * 100, f"{tete}s": centaines * 100}
        tout |= {f"{tete} {mot}": centaines * 100 + n for mot, n in fr.items() if n}
        tete = f"{_PETITS_EN[centaines]} hundred"
        tout[tete] = centaines * 100
        for lien in (" ", " and "):
            tout |= {f"{tete}{lien}{mot}": centaines * 100 + n for mot, n in en.items() if n}
    tout["hundred"] = 100
    # Années anglaises : « nineteen eighty-four », « twenty twenty-five ».
    for siecle, mot in enumerate([*_PETITS_EN[13:], "twenty"], start=13):
        tout |= {f"{mot} {fin}": siecle * 100 + n for fin, n in en.items() if n > 9}
    return tout


def _groupe(formes: list[str], i: int) -> tuple[int, int]:
    """Valeur et nombre de mots de la plus longue écriture de 0 à 2099 qui commence en `i` ; (1, 0) sinon."""
    for taille in range(min(_MOTS_MAX, len(formes) - i), 0, -1):
        valeur = _lexique().get(" ".join(formes[i : i + taille]))
        if valeur is not None:
            return valeur, taille
    return 1, 0


def _en_lettres(formes: list[str], i: int) -> tuple[int, int]:
    """Valeur et nombre de mots du nombre en lettres qui commence en `i` ; (0, 0) s'il n'y en a pas."""
    total = lus = 0
    plafond = 10**12
    while True:
        lien = 1 if lus and formes[i + lus : i + lus + 1] == ["and"] else 0
        valeur, taille = _groupe(formes, i + lus + lien)
        fin = i + lus + lien + taille
        facteur = _FACTEURS.get(formes[fin], 0) if fin < len(formes) else 0
        if facteur and facteur < plafond and (taille or not formes[fin].endswith("s")):
            total, lus, plafond = total + valeur * facteur, fin + 1 - i, facteur
        else:
            if taille and valeur < plafond:
                total, lus = total + valeur, fin - i
            return total, lus


_UNITES = {
    forme: unite
    for unite, formes in {
        "€": "€ euro euros eur",
        "$": "$ dollar dollars usd",
        "£": "£ pound pounds gbp",
        "%": "% pourcent percent pourcentage percentage",
        "h": "h heure heures hour hours hr hrs",
        "min": "min mn minute minutes",
        "seconde": "s sec seconde secondes second seconds",
        "jour": "j jour jours day days",
        "semaine": "semaine semaines week weeks",
        "mois": "mois month months",
        "an": "an ans annee annees year years yr yrs y",
        "km": "km kilometre kilometres kilometer kilometers",
        "m": "m metre metres meter meters",
        "cm": "cm centimetre centimetres centimeter centimeters",
        "mm": "mm millimetre millimetres millimeter millimeters",
        "pouce": "in inch inches pouce pouces",
        "kg": "kg kilo kilos kilogramme kilogrammes kilogram kilograms",
        "g": "g gramme grammes gram grams",
        "tonne": "t tonne tonnes",
        "l": "l litre litres liter liters",
        "go": "go",
        "mo": "mo",
        "°": "° degre degres degree degrees",
    }.items()
    for forme in formes.split()
}
UNITES_CONNUES = frozenset(_UNITES.values())
_ARTICLES = {"un", "une", "one"}
_SEUL = {"seul", "seule", "unique", "single"}
_SEULEMENT = {"only", "just"}
_NEGATIF = {"moins", "minus", "negative"}
_ABREGES = {"k": 10**3, "m": 10**6, "md": 10**9, "bn": 10**9}


_MOIS = {
    mot: rang
    for langue in (
        "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre",
        "january february march april may june july august september october november december",
    )
    for rang, mot in enumerate(langue.split(), start=1)
}


def _date(j: list[Jeton], i: int) -> Jeton | None:
    """Date écrite en toutes lettres en `i` (« 18 février 1921 », « February 18, 1921 »), sous la forme 18/2/1921."""
    trois = [x for x in j[i : i + 4] if x.forme != ","][:3]
    if len(trois) < 3:
        return None
    a, b, annee = trois
    jour, mois = (a, b) if a.est_nombre else (b, a)
    rang = _MOIS.get(mois.forme)
    if rang is None or not jour.est_nombre or not annee.est_nombre or not 1000 <= annee.valeurs[0] < 3000:
        return None
    forme = f"{jour.valeurs[0]:.0f}/{rang}/{annee.valeurs[0]:.0f}"
    return Jeton(forme, forme) if 1 <= jour.valeurs[0] <= 31 else None


def unite(forme: str) -> str:
    """Unité d'un mot (« euros » → « € »), ou le mot lui-même."""
    return _UNITES.get(forme, forme)


def sans_latex(texte: str) -> str:
    return nettoie(texte, _LATEX)


def nettoie(texte: str, regles: list[_Regle] = _NETTOYAGE) -> str:
    """Texte sans son habillage (LaTeX, markdown, marqueurs de citation), homographes levés."""
    for motif, remplace in regles:
        texte = motif.sub(remplace, texte)
    return texte


def _bruts(texte: str) -> list[Jeton]:
    """Jetons du texte tel qu'il est écrit : chiffres lus, mots sans accent."""
    out: list[Jeton] = []
    for m in _DECOUPE.finditer(nettoie(texte)):
        brut = m.group(0)
        if m.lastgroup == "heure":
            heures, minutes = brut.split(":")
            out += [
                Jeton("", heures, (float(heures),)),
                Jeton("h", "h"),
                Jeton("", minutes, (float(minutes),)),
            ]
        elif m.group("nombre"):
            valeurs = _en_chiffres(brut)
            out.append(Jeton("" if valeurs else brut, brut, valeurs))
        elif m.lastgroup == "barre":
            parts = [p.lstrip("0") or "0" for p in brut.split("/")]
            lisible = len(parts) == 2 and parts[1] != "0" and len(brut) < 40
            fraction = (int(parts[0]) / int(parts[1]),) if lisible else ()
            out.append(Jeton("/".join(parts), brut, fraction))
        else:
            out.append(Jeton(sans_accents(brut), brut))
    return out


def _lit_les_lettres(bruts: list[Jeton]) -> list[Jeton]:
    """Nombres en lettres et multiplicateurs lus (« trois mille », « 2,1 millions », « 15 k€ », « $3M »)."""
    # Le trait d'union relie les mots d'un même nombre (« vingt-trois ») ; ailleurs il ne dit rien.
    j = [x for x in bruts if x.forme != "-"]
    formes = [x.forme for x in j]
    seul = [x.forme for x in j if x.forme.isalpha()]
    out: list[Jeton] = []
    i = 0
    while i < len(j):
        suivant = formes[i + 1] if i + 1 < len(j) else ""
        apres = formes[i + 2] if i + 2 < len(j) else ""
        if j[i].est_nombre:
            monnaie = apres in ("€", "$", "£") or (i > 0 and formes[i - 1] in ("€", "$", "£"))
            # « 373 K » sans monnaie : des kelvins.
            abrege = monnaie or (suivant == "k" and j[i + 1].brut == "k")
            facteur = _FACTEURS.get(suivant) or (_ABREGES.get(suivant) if abrege else None)
            valeurs = tuple(v * (facteur or 1) for v in j[i].valeurs)
            out.append(replace(j[i], valeurs=valeurs))
            i += 2 if facteur else 1
            continue
        valeur, lus = _en_lettres(formes, i)
        precede = out[-1].forme if out else ""
        # « un », « une », « one » : article, sauf « un seul », « only one » ou une réponse d'un seul mot.
        article = lus == 1 and formes[i] in _ARTICLES
        if article and not (suivant in _SEUL or precede in _SEULEMENT or len(seul) == 1):
            lus = 0
        # « 50 cents » : la monnaie, pas cent.
        if lus and not (formes[i].startswith("cent") and out and out[-1].est_nombre):
            if precede in _NEGATIF and not (len(out) > 1 and out[-2].est_nombre):
                out.pop()
                valeur = -valeur
            out.append(Jeton("", " ".join(x.brut for x in j[i : i + lus]), (float(valeur),)))
            i += lus
        else:
            out.append(j[i])
            i += 1
    return out


def jetons(texte: str) -> list[Jeton]:
    """Jetons du texte ; l'unité qui suit un nombre (« euros », « h ») ou le précède (« $5 ») prend sa forme
    commune."""
    j = _lit_les_lettres(_bruts(texte))
    out: list[Jeton] = []
    i = 0
    while i < len(j):
        x = j[i]
        avant = out[-1] if out else None
        if (date := _date(j, i)) is not None:
            out.append(date)
            i += 4 if "," in [y.forme for y in j[i : i + 3]] else 3
            continue
        if x.forme in ("am", "pm") and avant and (avant.est_nombre or avant.forme == "h"):
            # « 5:30 PM », « 5 pm » : 17,5 h, 17 h ; « h am/pm » est un format, sans nombre.
            rang = -1 if avant.est_nombre else -2
            heure = next((v for y in out[rang:][:1] for v in y.valeurs), 99.0)
            if 0 < heure < 13:
                out[rang:] = [Jeton("", x.brut, (heure % 12 + 12 * (x.forme == "pm"),)), Jeton("h", "h")]
                i += 1
                continue
        prefixe = x.forme in ("€", "$", "£") and not (avant and avant.est_nombre)
        if prefixe and i + 1 < len(j) and j[i + 1].est_nombre:
            out += [j[i + 1], x]
            i += 2
            continue
        if avant and avant.est_nombre and not x.est_nombre:
            if x.forme in ("pour", "per") and i + 1 < len(j) and j[i + 1].brut.lower() == "cent":
                x = Jeton("%", "%")
                i += 1
            else:
                x = replace(x, forme=unite(x.forme))
        if x.est_nombre and avant and avant.forme == "h" and len(out) > 1 and 0 <= x.valeurs[0] < 60:
            # « 10h30 » est une seule quantité, 10,5 h : « 10h00 » et « 10 h » se valent.
            heures = out[-2]
            if heures.est_nombre and heures.valeurs[0].is_integer() and x.valeurs[0].is_integer():
                out[-2] = Jeton("", f"{heures.brut}h{x.brut}", (heures.valeurs[0] + x.valeurs[0] / 60,))
                suite = j[i + 1].forme if i + 1 < len(j) else ""
                i += 2 if unite(suite) == "min" else 1
                continue
        if avant and avant.forme == "°" and x.forme in ("c", "f"):
            x = replace(x, forme={"c": "celsius", "f": "fahrenheit"}[x.forme])
        out.append(x)
        i += 1
    return out
