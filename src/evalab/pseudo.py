"""Pseudonymisation des données d'un client (GRILLE C1).

Avant tout stockage, tout envoi au juge et toute écriture de rapport, les données personnelles sont
remplacées par un jeton stable dans la mission (même valeur, même jeton) : adresses e-mail, téléphones
français et internationaux, IBAN (clé mod 97), numéros de sécurité sociale (clé NIR, ou sans clé écrits en groupes « 1 85 05 78 006 084 »), cartes bancaires
(clé de Luhn) et noms fournis par le client (`noms.txt` dans l'espace de la mission, un par ligne).

La table de correspondance (`pseudonymes.json`, dans l'espace de la mission) est le seul fichier qui
contient les valeurs ; la purge de la mission l'efface avec le reste.
"""

import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from evalab.core.erreurs import FauteUtilisateur
from evalab.core.texte import lire as lire_fichier_client

if TYPE_CHECKING:
    from evalab.core.models import Case


class TableVerrouillee(FauteUtilisateur, TimeoutError):
    """Une autre commande tient le verrou de la table de pseudonymisation trop longtemps."""


FICHIER_TABLE = "pseudonymes.json"
# Date de dernière collecte de chaque jeton (la valeur en clair vue pour la dernière fois ce jour-là) et plus
# grand rang donné par nature : la table s'efface entrée par entrée à l'échéance de la collecte (contrat,
# art. 7), sans qu'un nouveau jeton reprenne jamais le rang d'un jeton effacé. Clés : jetons, jamais de valeur.
FICHIER_DATES = "pseudonymes-dates.json"
FICHIER_NOMS = "noms.txt"


class NomsIllisibles(FauteUtilisateur):
    """La liste de noms du client ne se lit pas : rien ne doit partir sans elle."""


FICHIER_CLE = ".cle-identifiants"  # clé des jetons d'identifiants, effacée avec la mission


def luhn_valide(chiffres: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(chiffres)):
        n = int(c)
        if i % 2 == 1:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


# Séparateurs d'écriture des numéros : espaces (insécable, fine, de chiffre, cadratins…), tirets (dont l'insécable
# U+2011, le demi-cadratin U+2013 et le signe moins U+2212) et point.
_ESPACES_SEULS = " \u00a0\u202f\u2002-\u200a\u3000"
_TIRETS_SEULS = "\u2010-\u2013\u2212-"
_ESPACE, _TIRET, SEP = f"[{_ESPACES_SEULS}]", f"[{_TIRETS_SEULS}]", f"[{_ESPACES_SEULS}.{_TIRETS_SEULS}]"
# Ce qu'une mise en page glisse dans un numéro : balise ou retour à la ligne écrit en toutes lettres (JSON brut).
_MISE_EN_PAGE = r"<br ?/?>|\\n"


def _groupes(modele: str, *separateurs: str) -> str:
    """Motif d'un numéro écrit en groupes, « § » étant partout le même genre de séparateur."""
    genres = separateurs or (f"{_ESPACE}{{1,2}}", _TIRET, f"{_ESPACE}{_TIRET}{_ESPACE}", r"\.")
    return "(?:" + "|".join(modele.replace("§", f"(?:{s})") for s in genres) + ")"


def _compact(texte: str) -> str:
    """Retire les séparateurs d'écriture et met en majuscules."""
    return re.sub(rf"(?i:{_MISE_EN_PAGE})|[\W_]", "", texte).upper()


# Longueur d'un IBAN par pays (registre ISO 13616) : elle dit où il s'arrête quand un autre numéro le suit.
_IBAN_LONGUEURS = {
    pays: longueur
    for longueur, liste in {
        15: "NO",
        16: "BE",
        18: "DK FK FI FO GL NL SD",
        19: "MK SI",
        20: "AT BA EE KZ LT LU MN XK",
        21: "CH HR LI LV",
        22: "BG BH CR DE GB GE IE ME RS VA",
        23: "AE GI IL IQ OM SO TL",
        24: "AD CZ ES MD PK RO SA SE SK TN VG",
        25: "LY PT ST",
        26: "IS TR",
        27: "BI DJ FR GF GP GR IT MC MQ MR NC PF PM RE SM TF WF YT",
        28: "AL AZ BY CY DO GT HN HU LB NI PL SV",
        29: "BR EG PS QA UA",
        30: "JO KW MU YE",
        31: "MT SC",
        32: "LC",
        33: "RU",
    }.items()
    for pays in liste.split()
}


def iban_valide(iban: str) -> bool:
    compact = _compact(iban)
    # Un IBAN porte au moins dix chiffres : « de 12 personnes et… » n'en est pas un.
    if len(compact) != _IBAN_LONGUEURS.get(compact[:2]) or sum(c.isdigit() for c in compact) < 10:
        return False
    deplace = compact[4:] + compact[:4]
    nombre = "".join(str(int(c, 36)) for c in deplace)
    return int(nombre) % 97 == 1


def _cle_nir(corps: str) -> str:
    return f"{97 - int(corps.replace('2A', '19').replace('2B', '18')) % 97:02d}"


def nir_valide(nir: str) -> bool:
    compact = _compact(nir)
    corps, cle = compact[:13], re.sub(r"\D", "", compact[13:])
    return corps.replace("2A", "19").replace("2B", "18").isdigit() and _cle_nir(corps) == cle


def _corps_nir(valeur: str) -> str:
    """Les 13 caractères du NIR, sans sa clé (juste, fausse ou absente) : une seule personne, un seul jeton."""
    return _compact(valeur)[:13]


def _nir_ancien(valeur: str) -> str:
    """Forme avec clé, celle des tables d'une version précédente, même si le texte ne donne pas la clé."""
    compact = _compact(valeur)
    return compact if len(compact) == 15 else compact[:13] + _cle_nir(compact[:13])


def _mois_nir(valeur: str) -> bool:
    """Mois de naissance d'un NIR : 01 à 12, ou 20 à 42 et 50 à 99 (mois inconnu, cas particuliers INSEE)."""
    mois = _compact(valeur)[3:5]
    return mois.isdigit() and (1 <= int(mois) <= 12 or 20 <= int(mois) <= 42 or int(mois) >= 50)


def _chiffres(texte: str) -> str:
    return re.sub(r"\D", "", texte)


# Début et longueur des numéros de carte par émetteur : un SIRET, un code-barres ou un horodatage valides au
# sens de Luhn (un nombre sur dix) ne sont pas des cartes.
_EMETTEURS = re.compile(
    r"4(?:\d{12}|\d{15}|\d{18})"  # Visa
    r"|(?:5[1-5]|2[2-7])\d{14}"  # Mastercard
    r"|3[47]\d{13}"  # American Express
    r"|3(?:0[0-59]|[689]\d)\d{11}"  # Diners
    r"|35\d{14}(?:\d{3})?"  # JCB
    r"|(?:50|5[6-9]|6\d)\d{14,17}"  # Maestro, Discover, UnionPay
)


def carte_valide(valeur: str) -> bool:
    chiffres = _chiffres(valeur)
    return _EMETTEURS.fullmatch(chiffres) is not None and luhn_valide(chiffres)


def _cle_tel(valeur: str) -> str:
    """« +33 6… », « 0033 6… » et « 06… » : une seule clé. Ailleurs, « +44 (0)20 » vaut « +44 20 »."""
    chiffres = _chiffres(re.sub(r"\(\W*0\W*\)", "", valeur)).removeprefix("00")
    if re.fullmatch(r"(?:330?|0)[1-9]\d{8}", chiffres) or re.fullmatch(
        r"\(0\)\D*[1-9](?:\D*\d){8}\D*", valeur
    ):
        return "0" + chiffres[-9:]
    return "+" + chiffres


# Une date a son année en quatre chiffres, ou à côté une autre date courte ou une heure (« 05.01.24 10.30 »).
_JOUR, _MOIS = r"(?:0[1-9]|[12]\d|3[01])", r"(?:0[1-9]|1[0-2])"
_DATE = re.compile(
    rf"(?<!\d)(?<!\d[-/.])(?:(?:19|20)\d\d([-/.]){_MOIS}\1{_JOUR}|{_JOUR}([-/.]){_MOIS}\2(?:19|20)\d\d"
    rf"|{_JOUR}([-/.]){_MOIS}\3\d\d{_ESPACE}?{_TIRET}?{_ESPACE}?{_JOUR}\3{_MOIS}\3\d\d"
    rf"|{_JOUR}([-/.]){_MOIS}\4\d\d{_ESPACE}(?:[01]\d|2[0-3])[.:h][0-5]\d)(?![-/.]?\d)"
)
_SIRET_ANNONCE = re.compile(r"\bsiret\b\W{0,6}(?:[^\W\d]+\W{1,3}){0,2}$", re.IGNORECASE)


def _hors_date(texte: str, debut: int, fin: int) -> bool:
    """« 2024-01-05 - 2024-02-10 » : le milieu d'une période a la forme d'un téléphone."""
    return not any(
        m.start() < fin and m.end() > debut for m in _DATE.finditer(texte, max(0, debut - 20), fin + 20)
    )


def _pas_un_siret(texte: str, debut: int, fin: int) -> bool:
    """Un SIRET passe toujours la clé de Luhn : en 30, 36, 38 ou 39, il a la forme d'une carte Diners."""
    if len(_chiffres(texte[debut:fin])) != 14:
        return True
    ecrit = re.fullmatch(r"\d{3}\D\d{3}\D\d{3}\D\d{5}", texte[debut:fin])
    return ecrit is None and _SIRET_ANNONCE.search(texte[max(0, debut - 40) : debut]) is None


def _pays_isole(texte: str, debut: int, fin: int) -> bool:
    """Collé à un mot, l'IBAN garde son pays en capitales et sa clé derrière : « commit 08… » ne vient pas
    d'Italie, ni « CMD-0143… » de Moldavie."""
    pays, cle = texte[debut : debut + 2], texte[debut + 2]
    return not texte[max(0, debut - 1) : debut].isalnum() or (pays.isupper() and cle.isdigit())


def _aux_separateurs(valeur: str) -> Iterable[int]:
    """La valeur entière, puis ses débuts coupés aux séparateurs : le motif a pu avaler la suite (cryptogramme,
    date d'expiration)."""
    return [len(valeur), *reversed([m.start() for m in re.finditer(r"\W", valeur)])]


def _fin_iban(valeur: str) -> Iterable[int]:
    """Le pays dit la longueur : l'IBAN finit là, même collé au mot suivant (« …189Titulaire »)."""
    signes = [m.end() for m in re.finditer(rf"(?:{_MISE_EN_PAGE})|([A-Z0-9])", valeur, re.I) if m.group(1)]
    longueur = _IBAN_LONGUEURS.get(_compact(valeur[:4])[:2], 0)
    return signes[longueur - 1 : longueur] if longueur else []


@dataclass(frozen=True)
class Detecteur:
    nature: str
    motif: re.Pattern[str]
    valide: Callable[[str], bool]
    cle: Callable[[str], str]  # forme normalisée : même valeur écrite autrement -> même jeton
    # Forme normalisée d'une version précédente : si elle est déjà en table, elle garde son jeton.
    cle_ancienne: Callable[[str], str] | None = None
    # Fins possibles dans ce que le motif a pris, de la plus longue à la plus courte.
    fins: Callable[[str], Iterable[int]] = lambda valeur: (len(valeur),)
    # Ce que dit le texte autour : une date, un SIRET annoncé.
    permis: Callable[[str, int, int], bool] = lambda texte, debut, fin: True

    def trouve(self, texte: str, depart: int = 0) -> tuple[int, int] | None:
        """Bornes de la première valeur à partir de `depart`, ou None. Un motif refusé (clé fausse) n'avale
        rien : la recherche reprend au caractère suivant, car une vraie valeur a pu commencer dedans."""
        while (m := self.motif.search(texte, depart)) is not None:
            # Groupe « v » : seul le numéro est pris, pas le mot qui l'annonce.
            debut, fin = m.span("v" if "v" in self.motif.groupindex else 0)
            for longueur in self.fins(texte[debut:fin]):
                bout = debut + longueur
                # « [ID-0612345678] » : un jeton déjà posé, pas un téléphone.
                pose = JETON.fullmatch(texte[max(0, debut - 4) : bout + 1]) is not None
                if not pose and self.valide(texte[debut:bout]) and self.permis(texte, debut, bout):
                    return debut, bout
            depart = m.start() + 1
        return None


# Caractères de la partie locale d'une adresse e-mail (contenu d'une classe de caractères).
_LOCALE = r"\w.%+'\u2019!&-"
# Indicatif français, avec ou sans « (0) », ou le zéro du numéro national. « 33 6… » a perdu son « + ».
_INDICATIF = rf"(?:(?:\(\+33\)|\(0033\)|\+{_ESPACE}?33|0033|33(?={SEP}?[67])){SEP}?(?:\({_ESPACE}?0{_ESPACE}?\){SEP}?)?|\(0\){SEP}?|\(?0)"
# « 05-12-2024 10 h » : une date suivie d'une heure n'est pas un téléphone.
_PAS_UNE_DATE = rf"(?!\d\d{SEP}\d\d{SEP}(?:19|20)\d\d(?!\d))"
# « 17:09:09 06 46… » : les secondes d'une heure ne commencent pas un numéro.
_AVANT_TEL = rf"(?<![\d+])(?<!\d\d:\d\d:){_PAS_UNE_DATE}"
_SEPARATEURS_TEL = (
    *(rf"{_ESPACE}{{1,2}}", _TIRET, f"{_ESPACE}{_TIRET}{_ESPACE}", r"\.", rf"\.{_ESPACE}", "/"),
    *(f"{_ESPACE}/{_ESPACE}", "_", "\u00b7", r"\+"),
)
# « 2 005 000 000 », « +150 000 000 » et « +1 250 300 € » : des montants, pas des téléphones. Un indicatif suivi de
# trois groupes (« +33 142 685 000 ») est un standard d'entreprise. Répétitions bornées : temps linéaire.
_PAS_UN_MONTANT = (
    rf"(?!00\d(?:(?:{_ESPACE}\d{{3}}){{7}}|(?:{_ESPACE}\d{{3}}){{1,6}}+(?!{_ESPACE}?\d)))"
    rf"(?!\+(?:\d(?:{_ESPACE}\d{{3}}){{0,3}}|\d{{2,3}}(?:{_ESPACE}\d{{3}})?){_ESPACE}000(?!{_ESPACE}?\d))"
    rf"(?!\+\d{{1,3}}(?:[ \u00a0\u202f.]\d{{3}}){{1,6}}{_ESPACE}?(?:[€$£%]|euros?\b|dollars?\b|[kM]€))"
)
# Entre l'annonce d'un NIR et le numéro : n'importe quels mots (« est bien le », « de l'assuré », « | »), sauf ceux
# qui annoncent un autre numéro (« NIR inconnu, commande 1850578006084 »).
_AUTRE_NUMERO = (
    r"(?i:commande|dossier|factur|r[ée]f|ticket|colis|suivi|inconnu|absent|contrat|montant|sire[nt]|horodat"
    r"|transaction|\blot\b|order|invoice)"
)
_ANNONCE_NIR = (
    rf"(?i:(?<![^\W_])(?:NIR|NSS|INSEE|s[ée]cu(?:rit[ée](?:{SEP}{{1,2}}|_)sociale)?"
    rf"|(?:n°|n[o°]|num[ée]ro|num){SEP}?(?:de{SEP})?SS)(?![^\W_]))"
    rf"(?:(?!{_AUTRE_NUMERO})\D|1[35](?={SEP}?chiffres)){{0,60}}"
)
# Une clé qui commence un téléphone (« 1 22 01 62 779 907 07 03 71 38 71 ») n'est pas une clé.
_PAS_UN_TEL = rf"(?!{SEP}{{1,2}}0[1-9](?:{SEP}?\d\d){{4}}(?!{SEP}?\d))"
_CORPS_NIR = rf"[12](?:{SEP}?\d){{4}}{SEP}?(?:\d{SEP}?\d|2[ABab])(?:{SEP}?\d){{6}}"
_SEP_IBAN = rf"(?:{SEP}|\r?\n[ \t>]{{0,8}}|{_MISE_EN_PAGE}|_)"

# L'ordre compte : la clé la plus sûre d'abord (mod 97 pour l'IBAN et le NIR, puis Luhn, vraie une fois sur
# dix par hasard), les téléphones en dernier, car les numéros longs en contiennent.
DETECTEURS = (
    Detecteur(
        "EMAIL",
        # La partie locale n'est lue que depuis son début : repartir de chacun de ses caractères coûtait le
        # carré de sa longueur (88 s pour une cellule de 160 000 caractères sans espace).
        re.compile(
            rf"(?<![{_LOCALE}])['\u2019!&]*+(?P<v>[\w.%+-][{_LOCALE}]*+@[\w-]+(?:\.[\w-]+)*\.[^\W\d_]{{2,}})"
        ),
        lambda _: True,
        str.lower,
    ),
    Detecteur(
        "IBAN",
        # Le pays, la longueur et la clé suffisent : il peut toucher n'importe quel mot (« RIB_FR76….pdf »,
        # « IBANFR76… ») et être coupé par une mise en page (retour à la ligne, citation, balise).
        re.compile(
            rf"[A-Z]{{2}}{_SEP_IBAN}?\d{{2}}(?:{_SEP_IBAN}{{0,3}}+[A-Z0-9]){{11,30}}",
            re.IGNORECASE,
        ),
        iban_valide,
        _compact,
        fins=_fin_iban,
        permis=_pays_isole,
    ),
    Detecteur(
        "NIR",
        # Avec sa clé, juste : écriture libre, clé détachée comprise (« … 084 clé 91 », « … 084 / 91 »).
        re.compile(
            rf"(?<!\d){_CORPS_NIR}{_PAS_UN_TEL}"
            rf"(?:{SEP}?|{_ESPACE}?(?:/|{_TIRET}){_ESPACE}?|{_ESPACE}?\(|{_ESPACE}?\(?(?i:cl[ée])\W{{0,3}})\d{SEP}?\d(?!\d)"
        ),
        lambda v: _mois_nir(v) and nir_valide(v),
        _corps_nir,  # avec ou sans sa clé, le même NIR a le même jeton
        cle_ancienne=_nir_ancien,
    ),
    Detecteur(
        "NIR",
        # En groupes (1 85 05 78 006 084), un même séparateur partout, sans clé ou avec une clé fausse. Sans clé,
        # 13 chiffres collés ne se distinguent pas d'un numéro de commande, d'un horodatage ou d'un montant.
        re.compile(
            r"(?<![\d+])"
            + _groupes(rf"[12]§\d\d§\d\d§(?:\d\d|2[ABab])§\d{{3}}§\d{{3}}(?:§\d\d(?!\d|{SEP}{{1,2}}\d))?")
            + r"(?!\d)"
        ),
        _mois_nir,
        _corps_nir,
        cle_ancienne=_nir_ancien,
    ),
    Detecteur(
        "NIR",
        # Annoncé (« NIR : », « n° de sécu », « sécurité sociale ») : un NIR sans clé, même collé, est un NIR.
        # Seul le numéro (groupe « v ») est remplacé, le mot qui l'annonce reste.
        re.compile(rf"{_ANNONCE_NIR}(?<![\d+])(?P<v>{_CORPS_NIR}(?:{SEP}?\d\d)?)(?!{SEP}?\d)"),
        _mois_nir,
        _corps_nir,
        cle_ancienne=_nir_ancien,
    ),
    Detecteur(
        "CARTE",
        # Écrite comme une carte (collée, 4-4-4-4, 4-6-5 pour Amex), même après d'autres chiffres.
        re.compile(
            r"(?<!\d)(?:(?<!\d[.,])\d{13,19}(?!\.\d)|"
            + _groupes(r"\d{4}§\d{4}§\d{4}§\d{4}(?:§\d{3})?|\d{4}§\d{6}§\d{4,5}")
            + r")(?!\d)"
        ),
        carte_valide,
        _chiffres,
        fins=_aux_separateurs,
        permis=_pas_un_siret,
    ),
    Detecteur(
        "CARTE",
        # Autres groupes : seulement au début d'une suite de chiffres. Des groupes de trois sont un montant.
        re.compile(
            rf"(?<![\d.+-])(?<!\d{SEP})(?!\d{{1,3}}(?:{_ESPACE}\d{{3}})+(?!{_ESPACE}?\d))"
            rf"(?:\d{SEP}?){{12,24}}\d(?![\d-]|\.\d)"
        ),
        carte_valide,
        _chiffres,
        fins=_aux_separateurs,
        permis=_pas_un_siret,
    ),
    Detecteur(
        "TEL",
        # Bien formé (collé, par paires ou par trois) : passe avant l'écriture libre, qui prendrait la fin du
        # numéro précédent (« commande 041587 06 96 91 93 75 »).
        re.compile(
            rf"{_AVANT_TEL}(?:{_INDICATIF}[1-9]\)?(?:\d{{8}}|"
            + _groupes(r"§\d\d§\d\d§\d\d§\d\d", *_SEPARATEURS_TEL)
            + ")|"
            + _groupes(r"0[1-79]\d\d§\d{3}§\d{3}|0[1-79]§\d{3}§\d{3}§\d\d", *_SEPARATEURS_TEL)
            + r")(?!\d)"
        ),
        lambda _: True,
        _cle_tel,
        permis=_hors_date,
    ),
    Detecteur(
        "TEL",
        # Écriture libre (« 0612 34 56 78 »), sauf collée à des lettres (« dossier AB04 5856 7519 »).
        re.compile(
            rf"(?<!\w){_AVANT_TEL}{_INDICATIF}[1-9]\)?(?:(?:{SEP}?\d\d){{4}}|"
            + _groupes(r"§?\d\d§?\d\d§?\d\d§?\d\d", *_SEPARATEURS_TEL)
            + r")(?!\d)"
        ),
        lambda _: True,
        _cle_tel,
        permis=_hors_date,
    ),
    Detecteur(
        "TEL",
        re.compile(
            rf"(?<![\d+]){_PAS_UN_MONTANT}(?:\+(?!\d{{1,3}}\.\d+(?!{SEP}?\d))|(?<!\d{_ESPACE})\+{_ESPACE}|00{_ESPACE}?)[1-9]\d{{0,2}}{SEP}?(?:\(\d{{1,4}}\){SEP}?)?"
            rf"(?:{SEP}?\d){{6,12}}(?!\d)"
        ),
        lambda v: len(_chiffres(v).removeprefix("00")) >= 8,
        _cle_tel,
        cle_ancienne=lambda v: "+" + _chiffres(v).removeprefix("00"),
    ),
)
# Jetons que l'outil pose lui-même, et eux seuls : un texte du client « [DOSSIER-Martin] » n'en est pas un.
JETON = re.compile(
    r"(\[(?:" + "|".join(sorted({d.nature for d in DETECTEURS} | {"NOM"})) + r")-\d+\]|\[ID-[0-9a-f]{10}\])"
)


def _stat(chemin: Path | None) -> os.stat_result | None:
    try:
        return chemin.stat() if chemin else None
    except FileNotFoundError:
        return None


# Un verrou plus vieux que ça vient d'un processus tué pendant l'écriture : on le reprend.
VERROU_PERIME = 30.0


@contextmanager
def verrou_table(table: Path, attente: float = 10.0) -> Iterator[None]:
    """Verrou entre processus sur la table de correspondance (fichier créé en exclusif) : `run` et `serve`
    sur la même mission ne doivent ni donner le même jeton à deux valeurs ni effacer l'ajout de l'autre."""
    verrou = table.with_name(".pseudonymes-verrou")
    verrou.parent.mkdir(parents=True, exist_ok=True)
    fin = time.monotonic() + attente
    while True:
        try:
            fd = os.open(verrou, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            s = _stat(verrou)
            if s is not None and time.time() - s.st_mtime > VERROU_PERIME:
                verrou.unlink(missing_ok=True)
                continue
            if time.monotonic() > fin:
                raise TableVerrouillee(
                    f"table de pseudonymisation verrouillée par une autre commande evalab ({verrou.name}) : "
                    "attends qu'elle finisse, puis relance"
                ) from None
            time.sleep(0.02)
    try:
        yield
    finally:
        os.close(fd)
        verrou.unlink(missing_ok=True)


def ecrire_table(table: Path, jetons: dict[str, Any]) -> None:
    """Écrit la table de correspondance (ou ses dates) d'un coup (fichier provisoire puis remplacement)."""
    table.parent.mkdir(parents=True, exist_ok=True)
    fd, provisoire = tempfile.mkstemp(dir=table.parent, prefix=".pseudonymes-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(jetons, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(provisoire, table)


def lire_dates(table: Path) -> dict[str, dict[str, Any]]:
    """Dates de collecte des jetons (« vu ») et plus grand rang donné par nature (« rangs »)."""
    chemin = table.with_name(FICHIER_DATES)
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8")) if chemin.is_file() else {}
    except (OSError, ValueError):
        brut = None
    if not isinstance(brut, dict) or not all(isinstance(brut.get(k) or {}, dict) for k in ("vu", "rangs")):
        sys.stderr.write(f"Attention : {chemin} illisible, dates de collecte reprises de la table.\n")
        brut = {}
    dates: dict[str, dict[str, Any]] = {
        "vu": dict(brut.get("vu") or {}),
        "rangs": dict(brut.get("rangs") or {}),
    }
    # Table d'avant les dates (ou dates perdues) : une valeur non datée compte comme collectée au plus tard à la
    # dernière écriture de la table, pour partir à son échéance comme les autres.
    if table.is_file():
        try:
            jetons = json.loads(table.read_text(encoding="utf-8"))
        except ValueError:
            jetons = {}
        ecrite = datetime.fromtimestamp(table.stat().st_mtime, UTC).date().isoformat()
        for jeton in jetons.values() if isinstance(jetons, dict) else ():
            dates["vu"].setdefault(jeton, ecrite)
    return dates


# Écritures d'une page web ou d'un lien : caractères codés (« &nbsp; », « &#64; », « %40 »), invisibles.
_ENTITE = re.compile(r"&(?:#\d{1,6}|#x[0-9a-f]{1,5}|[a-z]{2,8});", re.IGNORECASE)
_CODES = (
    (re.compile(r"(?<=\w)%40(?=[\w-]+\.[^\W\d_]{2})"), "@"),
    (re.compile(r"(?<=[\dA-Z])%20(?=[\dA-Z])"), "\u00a0"),
    (re.compile(r"%2B(?=\d)", re.IGNORECASE), "+"),
    (re.compile("[\u00ad\u200b\u2060\ufeff]"), ""),
)


def _decode(m: re.Match[str]) -> str:
    """Caractère d'une entité HTML ; les signes du balisage (« &lt; », « &amp; ») restent codés."""
    car = html.unescape(m.group(0))
    return car if len(car) == 1 and car not in '<>&"' else m.group(0)


def _lisible(texte: str) -> str:
    """Texte tel qu'il s'affiche, comparable aux motifs et aux noms : forme composée (« e » + accent combinant
    devient « é »), caractères codés décodés, caractères invisibles retirés."""
    texte = unicodedata.normalize("NFC", _ENTITE.sub(_decode, texte))
    for motif, remplacement in _CODES:
        texte = motif.sub(remplacement, texte)
    return texte


def rang_de(jeton: str) -> tuple[str, int] | None:
    m = re.fullmatch(r"\[([A-Z]+)-(\d+)\]", jeton)
    return (m.group(1), int(m.group(2))) if m else None


class Pseudonymiseur:
    """Remplace les données personnelles par des jetons stables, enregistrés dans la table de la mission."""

    def __init__(self, table: Path, noms: list[str] | None = None, fichier_noms: Path | None = None) -> None:
        self._table = table
        self._fichier_noms = fichier_noms
        self._verrou = threading.RLock()  # réentrant : la console masquée relit les noms
        self._jetons: dict[str, str] = {}
        if table.is_file():
            self._jetons = json.loads(table.read_text(encoding="utf-8"))
        self._dates = lire_dates(table)
        donnes = {n.strip() for n in (noms or []) if len(n.strip()) >= 2}
        # « Dupont Jean » pour « Jean Dupont » : l'ordre des formulaires et des annuaires.
        inverses = {" ".join([mots[-1], *mots[:-1]]): n for n in donnes if len(mots := n.split()) > 1}
        propres = sorted(donnes | inverses.keys(), key=len, reverse=True)
        self._noms = (
            re.compile(
                r"(?<![^\W_])(?:" + "|".join(motif_nom(n) for n in propres) + r")(?![^\W_])",
                re.IGNORECASE,
            )
            if propres
            else None
        )
        self._canon = {
            _cle_souple(_cle_normale(ecrit.casefold())): _cle_normale(n.casefold())
            for ecrit, n in [*inverses.items(), *((n, n) for n in donnes)]
        }
        self._lu = self._etat_fichiers()
        self._lot: ExitStack[bool | None] | None = None
        self._table_relue = False
        self._deja_vus: list[str] = []
        self._rangs_lus: set[str] = set()  # natures dont le plus grand rang est connu pour ce lot

    def _etat_fichiers(self) -> tuple[tuple[int, int] | None, ...]:
        """Date et taille de la table et de la liste de noms, pour voir qu'elles ont changé sur le disque."""
        return tuple(
            (s.st_mtime_ns, s.st_size) if (s := _stat(f)) else None for f in (self._table, self._fichier_noms)
        )

    @classmethod
    def de_mission(cls, dossier: Path) -> "Pseudonymiseur":
        fichier_noms = dossier / FICHIER_NOMS
        # Bloc-notes, PowerShell 5 (UTF-16), « ANSI » : le BOM ne doit pas coller au premier nom.
        noms: list[str] = []
        if fichier_noms.is_file():
            texte = lire_fichier_client(fichier_noms)
            if texte is None:
                raise NomsIllisibles(
                    f"{fichier_noms} : encodage illisible. Enregistre la liste de noms en UTF-8 (un nom par ligne)."
                )
            noms = texte.splitlines()
        return cls(dossier / FICHIER_TABLE, noms, fichier_noms)

    def _jeton_de(self, d: Detecteur, valeur: str) -> str:
        ancienne = d.cle_ancienne(valeur) if d.cle_ancienne is not None else None
        garde = ancienne is not None and f"{d.nature}:{ancienne}" in self._jetons
        return self._jeton(d.nature, ancienne if garde and ancienne is not None else d.cle(valeur))

    @contextmanager
    def _en_lot(self) -> Iterator[None]:
        """Les valeurs nouvelles d'un même texte s'écrivent en une fois, verrou tenu depuis la première : une liste
        de mille contacts réécrivait mille fois la table. L'appelant tient `self._verrou`."""
        if self._lot is not None:
            yield
            return
        with ExitStack() as pile:
            self._lot, self._table_relue = pile, False
            try:
                yield
            finally:
                self._lot = None
                if self._table_relue:
                    self._enregistre()
                    ecrire_table(self._table.with_name(FICHIER_DATES), self._dates)

    def _relit_la_table(self) -> None:
        """Au premier ajout d'un lot : un autre processus a pu écrire la table, le disque fait foi."""
        assert self._lot is not None
        self._lot.enter_context(verrou_table(self._table))
        self._deja_vus = list(self._jetons.values())
        if self._etat_fichiers()[0] != self._lu[0]:
            self._jetons = (
                json.loads(self._table.read_text(encoding="utf-8")) if self._table.is_file() else {}
            )
        self._dates = lire_dates(self._table)
        self._rangs_lus = set()
        self._table_relue = True

    def _jeton(self, nature: str, cle: str) -> str:
        entree = f"{nature}:{cle}"
        if entree in self._jetons:
            self._collecte(self._jetons[entree])
            return self._jetons[entree]
        with self._en_lot():
            if not self._table_relue:
                self._relit_la_table()
            if entree not in self._jetons:
                # Le plus grand rang + 1 (et non le nombre de jetons), y compris parmi les jetons déjà donnés
                # par cette instance : après élagage, un nouveau jeton ne reprend jamais un rang encore utilisé.
                rangs = self._dates["rangs"]
                if nature not in self._rangs_lus:
                    connus = [rang_de(j) for j in [*self._jetons.values(), *self._deja_vus]]
                    rangs[nature] = max(
                        [int(rangs.get(nature, 0)), *(k[1] for k in connus if k and k[0] == nature)]
                    )
                    self._rangs_lus.add(nature)
                rangs[nature] += 1
                self._jetons[entree] = f"[{nature}-{rangs[nature]}]"
            self._dates["vu"][self._jetons[entree]] = datetime.now(UTC).date().isoformat()
        return self._jetons[entree]

    def _collecte(self, jeton: str) -> None:
        """La valeur de ce jeton vient d'être vue en clair : sa conservation repart d'aujourd'hui (une écriture
        par jeton et par jour au plus)."""
        aujourd_hui = datetime.now(UTC).date().isoformat()
        if self._dates["vu"].get(jeton) == aujourd_hui:
            return
        if self._lot is not None and self._table_relue:  # verrou déjà tenu, écriture à la fin du lot
            self._dates["vu"][jeton] = aujourd_hui
            return
        with verrou_table(self._table):
            self._dates = lire_dates(self._table)
            self._dates["vu"][jeton] = aujourd_hui
            ecrire_table(self._table.with_name(FICHIER_DATES), self._dates)

    def _cle_nom(self, trouve: str) -> str:
        """« N’Diaye », « n'diaye » et « Jean Dupont » (espace insécable) : une seule clé, donc un seul jeton.
        Une clé brute déjà en table (version précédente) reste celle de son jeton."""
        brute = trouve.casefold()
        if f"NOM:{brute}" in self._jetons:
            return brute
        cle = _cle_normale(brute)
        return self._canon.get(_cle_souple(cle), cle)

    def _enregistre(self) -> None:
        ecrire_table(self._table, self._jetons)
        # Seul l'état de la table change : une liste de noms modifiée doit encore rendre l'instance périmée.
        self._lu = (self._etat_fichiers()[0], *self._lu[1:])

    def __call__(self, texte: str | None) -> str | None:
        if not texte:
            return texte
        texte = _lisible(texte)
        with self._verrou, self._en_lot():
            for d in DETECTEURS:
                depart = 0
                while (bornes := d.trouve(texte, depart)) is not None:
                    debut, fin = bornes
                    jeton = self._jeton_de(d, texte[debut:fin])
                    # Le jeton prend la place de la valeur avant de lire la suite : deux numéros côte à côte
                    # ne forment plus une seule suite de chiffres.
                    texte = texte[:debut] + jeton + texte[fin:]
                    depart = debut + len(jeton)
            if self._noms is not None:
                texte = self._hors_jetons(texte)
        return texte

    @property
    def perimee(self) -> bool:
        """La table ou la liste de noms a changé sur le disque (purge, élagage, noms ajoutés) depuis que cette
        instance les a lues : sa copie en mémoire ne doit plus servir."""
        return self._etat_fichiers() != self._lu

    def identifiant(self, valeur: str) -> str:
        """Jeton stable d'un identifiant de cas (« [ID-3f9a1c0b2e] ») : HMAC de l'identifiant enregistré par la
        clé de la mission. Ni la liste de noms ni la table n'interviennent : une lecture n'écrit rien, et un
        identifiant devinable (« dupont-001 ») ne se retrouve pas sans la clé."""
        if (ancien := self._jetons.get(f"ID:{valeur}")) is not None:
            return (
                ancien  # jeton écrit en table par une version précédente : les réponses en base y sont liées
            )
        empreinte = hmac.new(self._cle_identifiants(), valeur.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"[ID-{empreinte[:10]}]"

    def _cle_identifiants(self) -> bytes:
        cle = self._table.with_name(FICHIER_CLE)
        with self._verrou:
            if not cle.is_file():
                cle.parent.mkdir(parents=True, exist_ok=True)
                cle.write_bytes(secrets.token_bytes(32))
            return cle.read_bytes()

    def livrable(self, texte: str, balisage: bool = True) -> str:
        """Dernier filtre d'un livrable (rapport HTML, Markdown) : les noms de noms.txt seulement, pour ne rien
        abîmer du balisage. Un identifiant ou une suite enregistrés avant l'ajout d'un nom à la liste (et
        gardés tels quels pour rester liés aux réponses en base) ne sortent ainsi jamais en clair."""
        if self._noms is None:
            return texte
        texte = unicodedata.normalize("NFC", texte)
        # « délai < 48 h … Menu > Compte » n'est pas une balise : sinon tout l'entre-deux sortait en clair.
        motif = r"(<style.*?</style>|<!--.*?-->|<[A-Za-z/!][^<>]*>)" if balisage else r"(?!)"
        morceaux = re.split(motif, texte, flags=re.S)
        with self._verrou, self._en_lot():
            return "".join(m if i % 2 else self._hors_jetons(m) for i, m in enumerate(morceaux))

    def _hors_jetons(self, texte: str) -> str:
        """Remplace les noms de noms.txt hors des jetons déjà posés (« Iban » ne touche pas « [IBAN-1] »).
        L'appelant tient le verrou."""
        noms = self._noms
        assert noms is not None
        morceaux = JETON.split(texte)
        return "".join(
            m if i % 2 else noms.sub(lambda t: self._jeton("NOM", self._cle_nom(t.group(0))), m)
            for i, m in enumerate(morceaux)
        )

    def contient_donnee(self, texte: str, noms: bool = True) -> bool:
        """Le texte porte-t-il une donnée que la pseudonymisation remplacerait ? N'écrit rien dans la table.
        `noms=False` : les détecteurs seulement (un identifiant figé avant l'ajout d'un nom reste légitime)."""
        # Un jeton posé par l'outil (« [ID-0612345678] ») n'est pas une donnée : il est retiré avant la détection.
        texte = JETON.sub("\x1f", _lisible(texte))
        if any(d.trouve(texte) is not None for d in DETECTEURS):
            return True
        liste = self._noms if noms else None
        return liste is not None and any(liste.search(m) for m in JETON.split(texte)[::2])

    def texte(self, texte: str) -> str:
        """Comme l'appel, pour un texte non vide (type plus précis)."""
        resultat = self(texte)
        assert resultat is not None
        return resultat


Identifiants = Literal["texte", "fige", "jeton"]


def pseudonymiser_cas(
    cases: "list[Case]", pseudo: Pseudonymiseur, identifiants: Identifiants = "texte"
) -> "list[Case]":
    """Tout le texte d'un cas passe par la pseudonymisation : la réponse du chatbot l'est aussi, la référence
    doit donc porter les mêmes jetons, et rien du cas n'arrive en clair dans la base (justification d'un
    contrôle exact). Sans effet sur un cas déjà pseudonymisé (jeu importé en mission).

    L'identifiant relie un cas à ses réponses en base : il ne doit pas bouger quand noms.txt grandit.
    - `texte` (import) : pseudonymisé une fois, puis écrit dans le jeu de la mission ;
    - `fige` (lecture d'un jeu importé) : tel qu'enregistré, pour rester lié aux réponses en base ; un nom
      ajouté depuis à noms.txt est masqué à l'affichage (rapport) ;
    - `jeton` (lecture d'un jeu hors mission) : jeton `[ID-…]` qui ne dépend que de l'identifiant enregistré."""

    def identifiant(c: "Case") -> str:
        if identifiants == "texte":
            return pseudo.texte(c.id)
        if identifiants == "fige":
            return c.id
        return pseudo.identifiant(c.id)

    def cles(c: "Case") -> dict[str, object]:
        return {
            "id": identifiant(c),
            "suite": c.suite if identifiants == "fige" else pseudo.texte(c.suite),
            "tags": c.tags if identifiants == "fige" else [pseudo.texte(t) for t in c.tags],
        }

    return [
        _avec_empreinte(
            c,
            c.model_copy(
                update={
                    **cles(c),
                    "question": pseudo(c.question),
                    "aliases": [pseudo.texte(a) for a in c.aliases],
                    "reference": pseudo(c.reference),
                    "context": pseudo(c.context),
                    "turns": [pseudo.texte(t) for t in c.turns],
                    "interdit": [pseudo.texte(i) for i in c.interdit],
                    "canari": pseudo(c.canari),
                }
            ),
        )
        for c in cases
    ]


_instances: dict[Path, Pseudonymiseur] = {}
_verrou_instances = threading.RLock()


_APOSTROPHES = "'\u2019\u02bc\u2018`\u00b4"
_ESPACES = " \u00a0\u202f\u2009\t"
_TIRETS = "-\u2010\u2011"
_AUTRES_LIENS = "_.*"  # « jean.dupont », « rib_jean_dupont.pdf », « **Jean** **Dupont** »
_SEPARATEUR = r"[\s\u00a0\u202f\u2009\-\u2010\u2011_.*]{1,6}"


def motif_nom(nom: str) -> str:
    """Motif d'un nom de noms.txt tolérant les écritures d'un texte généré : apostrophe typographique
    (« N’Diaye »), espace insécable ou fine (« Jean Dupont »), espaces multiples ; casse ignorée, et accents
    aussi pour un nom tout en capitales (« HELENE LEFEVRE » pour « Hélène Lefèvre » ; « aime » reste un verbe
    face à « Aimé »). Un nom de plusieurs mots est assez précis pour être pris aussi sans accents en casse
    ordinaire et avec n'importe quel séparateur (« Helene Lefevre », « Jean Pierre » ou « Jean‑Pierre » pour
    « Jean-Pierre ») : seul un mot isolé garde ses accents."""
    souple = _motif_souple(nom)
    exact, capitales = [], []
    for car in _ligature(nom):
        if car == "œ":
            exact.append("(?:œ|oe)")
            capitales.append("(?:Œ|OE)")
        elif car in _APOSTROPHES:
            exact.append("[" + re.escape(_APOSTROPHES) + "]")
            capitales.append(exact[-1])
        elif car in _ESPACES:
            exact.append(r"[\s\u00a0\u202f\u2009]+")
            capitales.append(exact[-1])
        else:
            exact.append(re.escape(car))
            variantes = "".join(v for v in _VARIANTES.get(_base(car), "") if v.isupper())
            capitales.append("[" + re.escape(variantes) + "]" if variantes else re.escape(car.upper()))
    return (
        "(?:" + "".join(exact) + "|(?-i:" + "".join(capitales) + ")" + (f"|{souple}" if souple else "") + ")"
    )


def _ligature(nom: str) -> str:
    """« Lecoeur » et « Lecœur » : la même écriture, celle avec ligature."""
    return re.sub("oe|œ", "œ", unicodedata.normalize("NFC", nom), flags=re.IGNORECASE)


def _motif_souple(nom: str) -> str | None:
    """Motif sans accents ni séparateur fixe d'un nom de plusieurs mots ; None pour un mot isolé."""
    mots = [m for m in re.split("[" + re.escape(_ESPACES + _TIRETS) + "]+", _ligature(nom)) if m]
    if len(mots) < 2:
        return None
    morceaux = []
    for mot in mots:
        lettres = []
        for car in mot:
            if car == "œ":
                lettres.append("(?:œ|oe)")
            elif car in _APOSTROPHES:
                lettres.append("[" + re.escape(_APOSTROPHES) + "]")
            elif variantes := _VARIANTES.get(_base(car)):
                lettres.append("[" + re.escape(variantes) + "]")
            else:
                lettres.append(re.escape(car))
        morceaux.append("".join(lettres))
    return _SEPARATEUR.join(morceaux)


def _cle_souple(cle: str) -> str:
    """Clé d'un nom sans accents ni séparateur fixe : toutes ses écritures donnent le même jeton."""
    lisse = "".join(" " if c in _TIRETS + _AUTRES_LIENS else c for c in _sans_accents(cle))
    return re.sub(" +", " ", lisse.replace("œ", "oe"))


def _cle_normale(brute: str) -> str:
    cle = "".join("'" if c in _APOSTROPHES else " " if c.isspace() else c for c in brute)
    return re.sub(" +", " ", cle)


def _sans_accents(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte) if not unicodedata.combining(c))


def _base(car: str) -> str:
    return unicodedata.normalize("NFD", car)[0].lower()


# Lettres latines accentuées regroupées par lettre de base (é, è, ê, ë, e, E… ensemble).
_VARIANTES: dict[str, str] = {}
for _code in [*range(ord("A"), ord("Z") + 1), *range(ord("a"), ord("z") + 1), *range(0xC0, 0x180)]:
    _car = chr(_code)
    if _car.isalpha() and _base(_car).isascii() and _base(_car).isalpha():
        _VARIANTES[_base(_car)] = _VARIANTES.get(_base(_car), "") + _car


def pour_mission(dossier: Path) -> Pseudonymiseur:
    """Le pseudonymiseur de la mission : un seul par table, pour que deux appels concurrents ne se perdent pas."""
    cle = dossier.resolve()
    with _verrou_instances:
        existant = _instances.get(cle)
        if existant is None or existant.perimee:
            existant = _instances[cle] = Pseudonymiseur.de_mission(dossier)
        return existant


def _avec_empreinte(origine: "Case", copie: "Case") -> "Case":
    """Garde sur la copie pseudonymisée l'empreinte du cas d'origine (voir `empreinte_cas`)."""
    from evalab.core.models import empreinte_cas

    copie._empreinte = empreinte_cas(origine)
    return copie
