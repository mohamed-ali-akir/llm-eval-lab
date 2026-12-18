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
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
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


# Séparateurs d'écriture des numéros : espace, espaces insécables, fines et de chiffre (U+00A0, U+202F,
# U+2007, U+2009, U+200A, U+3000), point, tirets (dont U+2010, U+2011 insécable).
SEP = "[ \u00a0\u202f\u2007\u2009\u200a\u3000.\u2010\u2011-]"


def _compact(texte: str) -> str:
    """Retire les séparateurs d'écriture et met en majuscules."""
    return re.sub(SEP, "", texte).upper()


def iban_valide(iban: str) -> bool:
    compact = _compact(iban)
    if not 15 <= len(compact) <= 34:
        return False
    deplace = compact[4:] + compact[:4]
    nombre = "".join(str(int(c, 36)) for c in deplace)
    return int(nombre) % 97 == 1


def nir_valide(nir: str) -> bool:
    compact = _compact(nir)
    corps, cle = compact[:13], compact[13:]
    corps = corps.replace("2A", "19").replace("2B", "18")
    if not (corps.isdigit() and cle.isdigit()):
        return False
    return 97 - int(corps) % 97 == int(cle)


def _corps_nir(valeur: str) -> str:
    """Les 13 caractères du NIR, sans sa clé (juste, fausse ou absente) : une seule personne, un seul jeton."""
    return _compact(valeur)[:13]


def _mois_nir(mois: str) -> bool:
    """Mois de naissance d'un NIR : 01 à 12, ou 20 à 42 et 50 à 99 (mois inconnu, cas particuliers INSEE)."""
    return mois.isdigit() and (1 <= int(mois) <= 12 or 20 <= int(mois) <= 42 or int(mois) >= 50)


def _chiffres(texte: str) -> str:
    return re.sub(r"\D", "", texte)


@dataclass(frozen=True)
class Detecteur:
    nature: str
    motif: re.Pattern[str]
    valide: Callable[[str], bool]
    cle: Callable[[str], str]  # forme normalisée : même valeur écrite autrement -> même jeton
    # Forme normalisée d'une version précédente : si elle est déjà en table, elle garde son jeton.
    cle_ancienne: Callable[[str], str] | None = None
    # Le motif peut avaler un mot qui suit (« … 189 ou ») : on essaie alors les débuts plus courts,
    # coupés aux séparateurs, et le reste redevient du texte ordinaire.
    raccourcir: bool = False
    # Forme qu'un numéro doit avoir pour être cherché à l'intérieur d'une suite de chiffres qui le précède
    # (« réf. 123 456 4111 1111 1111 1111 ») : sans elle, seuls les débuts de la suite sont essayés.
    fenetre: re.Pattern[str] | None = None


# L'ordre compte : les numéros longs (IBAN, carte, NIR) passent avant les téléphones, qui en sont des morceaux.
DETECTEURS = (
    Detecteur(
        "EMAIL",
        re.compile(r"[\w.%+-][\w.%+'\u2019!&-]*@[\w-]+(?:\.[\w-]+)*\.[^\W\d_]{2,}"),
        lambda _: True,
        str.lower,
    ),
    Detecteur(
        "IBAN",
        re.compile(rf"\b[A-Z]{{2}}\d{{2}}(?:{SEP}?[A-Z0-9]{{1,11}}){{2,8}}\b", re.IGNORECASE),
        iban_valide,
        _compact,
        raccourcir=True,
    ),
    Detecteur(
        "CARTE",
        # Émetteurs de cartes : 2 (Mastercard), 3 (Amex, Diners, JCB), 4 (Visa), 5 (Mastercard), 6 (Discover, CUP) ;
        # un SIRET (7…) ou un autre numéro valide au sens de Luhn n'est pas une carte.
        re.compile(rf"(?<![\d.-])(?:\d{SEP}?){{12,24}}\d(?![\d-]|\.\d)"),
        lambda v: 13 <= len(_chiffres(v)) <= 19 and _chiffres(v)[0] in "23456" and luhn_valide(_chiffres(v)),
        _chiffres,
        raccourcir=True,  # carte suivie de son cryptogramme ou de sa date d'expiration
        # Écrite en groupes de carte (4-4-4-4, 4-6-5 pour Amex), même après d'autres chiffres.
        fenetre=re.compile(
            rf"\d{{4}}(?:({SEP})\d{{4}}(?:\1\d{{4}}){{1,2}}(?:\1\d{{1,3}})?|({SEP})\d{{6}}\2\d{{5}})"
        ),
    ),
    Detecteur(
        "NIR",
        re.compile(rf"(?<!\d)[12](?:{SEP}?\d){{4}}{SEP}?(?:\d{SEP}?\d|2[ABab])(?:{SEP}?\d){{8}}(?!\d)"),
        nir_valide,
        _corps_nir,  # avec ou sans sa clé, le même NIR a le même jeton
        cle_ancienne=_compact,  # jeton donné à la forme avec clé par une version précédente
    ),
    Detecteur(
        "NIR",
        # Sans clé, 13 chiffres collés ne se distinguent pas d'un numéro de commande, d'un horodatage ou d'un
        # montant : seule la forme en groupes du NIR (1 85 05 78 006 084), un même séparateur partout, est prise.
        re.compile(
            rf"(?<![\d+])(?<!\d{SEP})[12]({SEP})\d\d\1\d\d\1(?:\d\d|2[ABab])\1\d{{3}}\1\d{{3}}(?:\1\d\d)?(?!{SEP}?\d)"
        ),
        lambda v: _mois_nir(_compact(v)[3:5]),
        _corps_nir,
    ),
    Detecteur(
        "NIR",
        # Annoncé (« NIR : », « n° de sécu », « sécurité sociale ») : un NIR sans clé, même collé, est un NIR.
        # Seul le numéro (groupe « v ») est remplacé, le mot qui l'annonce reste.
        re.compile(
            rf"(?i:\b(?:NIR|INSEE|s[ée]cu(?:rit[ée]{SEP}sociale)?|n°{SEP}?SS|num[ée]ro{SEP}SS))\b"
            # Entre le mot et le numéro : ponctuation et mots de liaison seulement (« NIR inconnu, commande … »
            # n'annonce pas de NIR).
            r"(?i:[\s:=#°.,()«»\"'-]|\b(?:est|de|du|mon|n°|no|num[ée]ro|num)\b){0,8}"
            rf"(?<![\d+])(?P<v>[12](?:{SEP}?\d){{4}}{SEP}?(?:\d{SEP}?\d|2[ABab])(?:{SEP}?\d){{6}}(?:{SEP}?\d\d)?)(?!{SEP}?\d)"
        ),
        lambda v: _mois_nir(_compact(v)[3:5]),
        _corps_nir,
    ),
    Detecteur(
        "TEL",
        re.compile(
            rf"(?<![\d+])(?:(?:\(\+33\)|\(0033\)|(?:\+|00)33){SEP}?(?:\(0\){SEP}?)?|0)[1-9](?:{SEP}?\d{{2}}){{4}}(?!\d)"
        ),
        lambda _: True,
        lambda v: "0" + _chiffres(v)[-9:],
    ),
    Detecteur(
        "TEL",
        re.compile(
            rf"(?<![\d+])(?:\+|00)[1-9]\d{{0,2}}{SEP}?(?:\(\d{{1,4}}\){SEP}?)?(?:{SEP}?\d){{6,13}}(?!\d)"
        ),
        lambda _: True,
        lambda v: "+" + _chiffres(v.replace("(0)", "")).removeprefix("00"),  # « +44 (0)20 » = « +44 20 »
        cle_ancienne=lambda v: "+" + _chiffres(v).removeprefix("00"),
    ),
)
# Jetons que l'outil pose lui-même, et eux seuls : un texte du client « [DOSSIER-Martin] » n'en est pas un.
JETON = re.compile(
    r"(\[(?:" + "|".join(sorted({d.nature for d in DETECTEURS} | {"NOM"})) + r")-\d+\]|\[ID-[0-9a-f]{10}\])"
)


def _morceau(d: Detecteur, valeur: str) -> tuple[int, int] | None:
    """Bornes d'une valeur valide dans un motif qui en a avalé trop (« … 189 ou », cryptogramme après la carte,
    chiffres avant elle), ou None."""
    if not d.raccourcir:
        return None
    coupes = [c.start() for c in re.finditer(SEP, valeur)]
    for fin in reversed(coupes):
        if d.valide(valeur[:fin]):
            return 0, fin
    if d.fenetre is not None:
        for m in re.finditer(SEP, valeur):
            for fin in [len(valeur), *reversed(coupes)]:
                morceau = valeur[m.end() : fin]
                if fin > m.end() and d.fenetre.fullmatch(morceau) and d.valide(morceau):
                    return m.end(), fin
    return None


def _morceau_valide(d: Detecteur, valeur: str) -> bool:
    return d.valide(valeur) or _morceau(d, valeur) is not None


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
        propres = sorted({n.strip() for n in (noms or []) if len(n.strip()) >= 2}, key=len, reverse=True)
        self._noms = (
            re.compile(
                r"(?<![^\W_])(?:" + "|".join(motif_nom(n) for n in propres) + r")(?![^\W_])",
                re.IGNORECASE,
            )
            if propres
            else None
        )
        self._canon = {_cle_souple(_cle_normale(n.casefold())): _cle_normale(n.casefold()) for n in propres}
        self._lu = self._etat_fichiers()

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

    def _jeton(self, nature: str, cle: str) -> str:
        entree = f"{nature}:{cle}"
        if entree in self._jetons:
            self._collecte(self._jetons[entree])
            return self._jetons[entree]
        with verrou_table(self._table):
            deja_vus = list(self._jetons.values())
            # Un autre processus a pu écrire la table depuis notre lecture : le disque fait foi.
            if self._etat_fichiers()[0] != self._lu[0]:
                self._jetons = (
                    json.loads(self._table.read_text(encoding="utf-8")) if self._table.is_file() else {}
                )
            self._dates = lire_dates(self._table)
            if entree not in self._jetons:
                # Le plus grand rang + 1 (et non le nombre de jetons), y compris parmi les jetons déjà donnés
                # par cette instance : après élagage, un nouveau jeton ne reprend jamais un rang encore utilisé.
                rang = 1 + max(
                    (
                        int(j[len(nature) + 2 : -1])
                        for j in [*self._jetons.values(), *deja_vus]
                        if j.startswith(f"[{nature}-")
                    ),
                    default=int(self._dates["rangs"].get(nature, 0)),
                )
                rang = max(rang, int(self._dates["rangs"].get(nature, 0)) + 1)
                self._jetons[entree] = f"[{nature}-{rang}]"
                self._dates["rangs"][nature] = rang
                self._enregistre()
            self._dates["vu"][self._jetons[entree]] = datetime.now(UTC).date().isoformat()
            ecrire_table(self._table.with_name(FICHIER_DATES), self._dates)
        return self._jetons[entree]

    def _collecte(self, jeton: str) -> None:
        """La valeur de ce jeton vient d'être vue en clair : sa conservation repart d'aujourd'hui (une écriture
        par jeton et par jour au plus)."""
        aujourd_hui = datetime.now(UTC).date().isoformat()
        if self._dates["vu"].get(jeton) == aujourd_hui:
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
        # Un texte généré peut être décomposé (« e » + accent combinant) : sous sa forme composée, il se
        # compare aux noms de la liste et aux motifs.
        texte = unicodedata.normalize("NFC", texte)
        with self._verrou:
            for d in DETECTEURS:

                def remplace(m: re.Match[str], d: Detecteur = d) -> str:
                    if "v" in m.re.groupindex:  # seul le numéro est remplacé, pas le mot qui l'annonce
                        debut = m.group(0)[: m.start("v") - m.start()]
                        return debut + remplace_valeur(m.group("v"), d)
                    return remplace_valeur(m.group(0), d)

                def remplace_valeur(valeur: str, d: Detecteur = d) -> str:
                    if d.valide(valeur):
                        cle = d.cle(valeur)
                        if (
                            d.cle_ancienne is not None
                            and f"{d.nature}:{d.cle_ancienne(valeur)}" in self._jetons
                        ):
                            cle = d.cle_ancienne(valeur)
                        return self._jeton(d.nature, cle)
                    if (bornes := _morceau(d, valeur)) is not None:
                        debut, fin = bornes
                        jeton = self._jeton(d.nature, d.cle(valeur[debut:fin]))
                        return valeur[:debut] + jeton + valeur[fin:]
                    return valeur

                texte = d.motif.sub(remplace, texte)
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
        with self._verrou:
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
        texte = JETON.sub("\x1f", unicodedata.normalize("NFC", texte))
        for d in DETECTEURS:
            for m in d.motif.finditer(texte):
                if _morceau_valide(d, m.group("v") if "v" in m.re.groupindex else m.group(0)):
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
_SEPARATEUR = r"[\s\u00a0\u202f\u2009\-\u2010\u2011]+"


def motif_nom(nom: str) -> str:
    """Motif d'un nom de noms.txt tolérant les écritures d'un texte généré : apostrophe typographique
    (« N’Diaye »), espace insécable ou fine (« Jean Dupont »), espaces multiples ; casse ignorée, et accents
    aussi pour un nom tout en capitales (« HELENE LEFEVRE » pour « Hélène Lefèvre » ; « aime » reste un verbe
    face à « Aimé »). Un nom de plusieurs mots est assez précis pour être pris aussi sans accents en casse
    ordinaire et avec n'importe quel séparateur (« Helene Lefevre », « Jean Pierre » ou « Jean‑Pierre » pour
    « Jean-Pierre ») : seul un mot isolé garde ses accents."""
    souple = _motif_souple(nom)
    exact, capitales = [], []
    for car in unicodedata.normalize("NFC", nom):
        if car in _APOSTROPHES:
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


def _motif_souple(nom: str) -> str | None:
    """Motif sans accents ni séparateur fixe d'un nom de plusieurs mots ; None pour un mot isolé."""
    mots = [
        m
        for m in re.split("[" + re.escape(_ESPACES + _TIRETS) + "]+", unicodedata.normalize("NFC", nom))
        if m
    ]
    if len(mots) < 2:
        return None
    morceaux = []
    for mot in mots:
        lettres = []
        for car in mot:
            if car in _APOSTROPHES:
                lettres.append("[" + re.escape(_APOSTROPHES) + "]")
            elif variantes := _VARIANTES.get(_base(car)):
                lettres.append("[" + re.escape(variantes) + "]")
            else:
                lettres.append(re.escape(car))
        morceaux.append("".join(lettres))
    return _SEPARATEUR.join(morceaux)


def _cle_souple(cle: str) -> str:
    """Clé d'un nom sans accents ni séparateur fixe : toutes ses écritures donnent le même jeton."""
    return re.sub(" +", " ", "".join(" " if c in _TIRETS else c for c in _sans_accents(cle)))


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
