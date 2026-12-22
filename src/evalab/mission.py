"""Espace de mission : un dossier par client, hors de tout dépôt git, qui contient toutes ses données.

Base SQLite, cassettes, rapports et (plus tard) table de pseudonymisation d'un client vivent dans
`<EVALAB_MISSIONS>/<client>/`. Le dossier porte un marqueur ; seul un dossier marqué peut être purgé.
Les données plus anciennes que la durée de conservation sont effacées au lancement de chaque commande.
"""

import contextlib
import json
import os
import re
import sqlite3
import stat
import time
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from evalab.core import jsonl
from evalab.core.erreurs import FauteUtilisateur
from evalab.core.langue import LANGUE_DEFAUT, Langue, lire_langue
from evalab.providers.cache import elaguer_cassette, oublier_reponses
from evalab.pseudo import (
    FICHIER_DATES,
    FICHIER_NOMS,
    FICHIER_TABLE,
    PROVISOIRE,
    ecrire_table,
    effacer_provisoires,
    effacer_table,
    lire_dates,
    lire_table,
    rang_de,
    verrou_table,
)
from evalab.store.db import Store

MARQUEUR = ".evalab-mission"
CONSERVATION_MAX = 36500  # au-delà, la date limite sort du calendrier (OverflowError)
CONSERVATION_DEFAUT = 90
_NOM = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


class MissionError(FauteUtilisateur):
    """Mission invalide, introuvable ou refusée."""


@dataclass(frozen=True)
class Mission:
    nom: str
    dossier: Path
    conservation_jours: int
    langue: Langue = LANGUE_DEFAUT  # du juge et du rapport, écrite dans mission.toml

    @property
    def db(self) -> Path:
        return self.dossier / "evalab.db"

    @property
    def cassettes(self) -> Path:
        return self.dossier / "cassettes"

    @property
    def rapports(self) -> Path:
        return self.dossier / "rapports"

    @property
    def jeux(self) -> Path:
        return self.dossier / "jeux"

    @property
    def baselines(self) -> Path:
        return self.dossier / "baselines"

    @property
    def exports(self) -> Path:
        return self.dossier / "exports"

    @property
    def sauvegardes(self) -> Path:
        return self.dossier / "sauvegardes"

    @property
    def sous_dossiers(self) -> tuple[Path, ...]:
        return (self.cassettes, self.rapports, self.jeux, self.baselines, self.exports, self.sauvegardes)


@dataclass(frozen=True)
class BilanPurge:
    campagnes: int
    relectures: int
    fichiers: int
    base_illisible: sqlite3.DatabaseError | None = (
        None  # base de la mission à restaurer, purge des campagnes reportée
    )


def dossier_missions() -> Path:
    """Dossier parent des missions : $EVALAB_MISSIONS, sinon ~/evalab-missions."""
    return Path(os.environ.get("EVALAB_MISSIONS") or Path.home() / "evalab-missions").resolve()


def depot_git_englobant(chemin: Path) -> Path | None:
    """Le premier dossier parent (ou le chemin lui-même) qui contient un `.git`, sinon None."""
    courant = chemin.resolve()
    for dossier in (courant, *courant.parents):
        if (dossier / ".git").exists():
            return dossier
    return None


def _verifier_nom(nom: str) -> None:
    if not _NOM.match(nom):
        raise MissionError(
            f"nom de mission invalide « {nom} » : minuscules, chiffres et tirets, 40 caractères au plus"
        )


def init_mission(
    nom: str,
    parent: Path | None = None,
    conservation_jours: int = CONSERVATION_DEFAUT,
    langue: str = LANGUE_DEFAUT,
) -> Mission:
    _verifier_nom(nom)
    if not 1 <= conservation_jours <= CONSERVATION_MAX:
        raise MissionError(f"la durée de conservation va de 1 à {CONSERVATION_MAX} jours")
    try:
        langue_ok = lire_langue(langue)
    except ValueError as e:
        raise MissionError(str(e)) from e
    parent = (parent or dossier_missions()).resolve()
    depot = depot_git_englobant(parent)
    if depot is not None:
        raise MissionError(
            f"refus : {parent} est dans le dépôt git {depot} ; les données d'un client ne doivent jamais "
            "pouvoir être committées. Choisis un dossier hors dépôt (variable EVALAB_MISSIONS)."
        )
    dossier = parent / nom
    if parent.exists() and not parent.is_dir():
        raise MissionError(f"{parent} (EVALAB_MISSIONS) est un fichier, pas un dossier de missions")
    if dossier.exists():
        raise MissionError(f"la mission {nom} existe déjà : {dossier}")
    mission = Mission(nom, dossier, conservation_jours, langue_ok)
    for sous in mission.sous_dossiers:
        sous.mkdir(parents=True)
    (dossier / MARQUEUR).write_text("evalab-mission\n", encoding="utf-8")
    (dossier / "mission.toml").write_text(
        f'nom = "{nom}"\nconservation_jours = {conservation_jours}\njuge_obligatoire = true\n'
        f'langue = "{langue_ok}"\n',
        encoding="utf-8",
    )
    return mission


def charger_mission(nom: str, parent: Path | None = None, verifier_git: bool = True) -> Mission:
    """Mission prête à servir. `verifier_git=False` : seulement pour appliquer son échéance, que même une
    mission refusée (dépôt git apparu au-dessus d'elle) doit subir."""
    _verifier_nom(nom)
    dossier = (parent or dossier_missions()).resolve() / nom
    if not (dossier / MARQUEUR).is_file():
        raise MissionError(f"mission introuvable : {dossier} (lancer « evalab mission init {nom} »)")
    if verifier_git and depot_git_englobant(dossier) is not None:
        raise MissionError(f"refus : la mission {dossier} se trouve dans un dépôt git")
    try:
        conf = tomllib.loads((dossier / "mission.toml").read_text(encoding="utf-8"))
        langue = lire_langue(conf.get("langue", LANGUE_DEFAUT))
        jours = int(conf.get("conservation_jours", CONSERVATION_DEFAUT))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, TypeError, ValueError) as e:
        raise MissionError(
            f"{dossier / 'mission.toml'} illisible ({e}). Corrige-le (en TOML, « true » s'écrit en minuscules) ; "
            f"« evalab mission purge {nom} --yes » efface la mission même dans cet état."
        ) from e
    if not 1 <= jours <= CONSERVATION_MAX:
        raise MissionError(f"mission.toml : conservation_jours = {jours} (de 1 à {CONSERVATION_MAX} jours)")
    return Mission(nom, dossier, jours, langue)


def purger_mission(nom: str, parent: Path | None = None) -> Path:
    """Efface tout le dossier de la mission. Refuse un dossier sans marqueur ; un mission.toml illisible ne
    l'empêche pas (l'effacement est un droit du client)."""
    _verifier_nom(nom)
    dossier = (parent or dossier_missions()).resolve() / nom
    if not (dossier / MARQUEUR).is_file():
        raise MissionError(f"mission introuvable : {dossier}")
    # Un dépôt git apparu au-dessus des missions : c'est justement le cas où les données doivent partir.
    mission = Mission(nom, dossier, CONSERVATION_DEFAUT, LANGUE_DEFAUT)
    marqueur = mission.dossier / MARQUEUR
    conf = mission.dossier / "mission.toml"
    fichiers = sorted(
        (f for f in fichiers_de(mission.dossier) if f not in (marqueur, conf)),
        key=lambda f: -len(f.relative_to(mission.dossier).parts),
    ) + [f for f in (conf,) if f.is_file()]
    _rendre_inscriptibles(mission.dossier)
    try:
        for f in fichiers:
            f.unlink()
    except OSError as e:
        raise MissionError(
            f"effacement interrompu : {Path(e.filename or '').name} est verrouillé (tableau de bord « evalab "
            f"serve » ouvert ?). Ferme-le puis relance « evalab mission purge {nom} --yes »."
        ) from e
    for lien in _liens_de(mission.dossier):  # le lien part, pas ce qu'il désigne
        try:
            lien.unlink()
        except OSError:
            os.rmdir(lien)  # jonction ou lien de dossier sous Windows
    vides = sorted((d for d in mission.dossier.rglob("*") if d.is_dir()), key=lambda d: -len(d.parts))
    try:
        for d in vides:
            d.rmdir()
        marqueur.unlink()  # en dernier : sans lui, la mission ne se relit plus et la relance ne finit rien
        mission.dossier.rmdir()
    except OSError as e:
        marqueur.write_text("evalab-mission\n", encoding="utf-8")
        raise MissionError(
            f"les données de {nom} sont effacées, mais un dossier vide est ouvert ailleurs (terminal, "
            f"explorateur) : ferme-le puis relance « evalab mission purge {nom} --yes »"
        ) from e
    return mission.dossier


MARQUE_NOMS_ECHUS = "noms.txt.echu"


def _est_lien(p: Path) -> bool:
    return p.is_symlink() or p.is_junction()


def fichiers_de(dossier: Path) -> list[Path]:
    """Fichiers d'un dossier de la mission, sans jamais suivre un lien ou une jonction : un dossier du client
    relié dans la mission n'est ni purgé, ni modifié, ni lu."""
    fichiers: list[Path] = []
    for racine, dossiers, noms in os.walk(dossier, followlinks=False):
        base = Path(racine)
        dossiers[:] = [d for d in dossiers if not _est_lien(base / d)]
        fichiers += [base / n for n in noms if not _est_lien(base / n) and (base / n).is_file()]
    return fichiers


def _liens_de(dossier: Path) -> list[Path]:
    liens: list[Path] = []
    for racine, dossiers, noms in os.walk(dossier, followlinks=False):
        base = Path(racine)
        liens += [base / n for n in [*dossiers, *noms] if _est_lien(base / n)]
        dossiers[:] = [d for d in dossiers if not _est_lien(base / d)]
    return liens


def _rendre_inscriptibles(dossier: Path) -> None:
    """Retire l'attribut lecture seule des fichiers de la mission : l'échéance et l'effacement demandé par
    le client passent avant lui (contrat, art. 7), sinon une copie protégée garderait ses données."""
    for f in fichiers_de(dossier):
        if not os.access(f, os.W_OK):
            # Verrouillé par un autre programme : l'effacement le signalera.
            with contextlib.suppress(OSError):
                f.chmod(stat.S_IMODE(f.stat().st_mode) | stat.S_IWRITE | stat.S_IREAD)


def noms_echus(mission: Mission) -> str | None:
    """Date d'effacement de noms.txt si la liste a été purgée et pas redéposée, sinon None."""
    marque = mission.dossier / MARQUE_NOMS_ECHUS
    if marque.is_file() and not (mission.dossier / FICHIER_NOMS).is_file():
        return marque.read_text(encoding="utf-8").strip()
    return None


@contextlib.contextmanager
def _sans_arreter(fichier: Path, ouverts: set[str]) -> Iterator[None]:
    """Un fichier ouvert dans un autre programme n'arrête pas la purge : le reste part, lui est retenu."""
    try:
        yield
    except (PermissionError, sqlite3.OperationalError):
        ouverts.add(fichier.name)


def _rapports_citant(mission: Mission, run_ids: Iterable[str]) -> dict[Path, set[str]]:
    """Rapports de la mission qui citent une de ces campagnes, et lesquelles."""
    ids = list(run_ids)
    cites: dict[Path, set[str]] = {}
    for rapport in fichiers_de(mission.rapports) if ids and mission.rapports.is_dir() else []:
        texte = rapport.read_text(encoding="utf-8", errors="replace")
        if trouves := {rid for rid in ids if rid in texte}:
            cites[rapport] = trouves
    return cites


def purger_echues(mission: Mission, maintenant: datetime) -> BilanPurge:
    """Efface campagnes, relectures et fichiers plus anciens que la durée de conservation. Un fichier ouvert
    dans un autre programme n'arrête pas le reste ; la purge finit alors en erreur, et la relance le reprend."""
    limite = maintenant - timedelta(days=mission.conservation_jours)
    _rendre_inscriptibles(mission.dossier)
    campagnes = relectures = fichiers = 0
    ouverts: set[str] = set()
    base_illisible: sqlite3.DatabaseError | None = None
    if mission.db.exists():
        try:
            store = Store(mission.db)
            try:
                purgees = [
                    str(r["id"])
                    for r in store.query("SELECT id FROM runs WHERE created_at < ?", (limite.isoformat(),))
                ]
                # Un rapport récent d'une campagne échue porte ses réponses (et retient ses jetons dans la
                # table) : il part avant elle. Ouvert ailleurs, il la retient en base : elle seule dit à la
                # relance quel rapport effacer.
                retenues: set[str] = set()
                for rapport, cites in _rapports_citant(mission, purgees).items():
                    with _sans_arreter(rapport, ouverts):
                        rapport.unlink()
                        fichiers += 1
                        continue
                    retenues |= cites
                campagnes = sum(store.purge_run(rid) for rid in purgees if rid not in retenues)
                relectures = store.purge_reviews(limite.isoformat())
                if campagnes or relectures:
                    store.vacuum()
            finally:
                store.close()
        except sqlite3.DatabaseError as e:
            base_illisible = e  # le reste de la purge (fichiers, noms, table) ne dépend pas d'elle
    # Noms du client : données personnelles en clair, même durée de conservation. Effacée, la liste laisse
    # une marque : la mission refuse ensuite de tourner sans elle (les noms partiraient en clair).
    noms = mission.dossier / FICHIER_NOMS
    marque = mission.dossier / MARQUE_NOMS_ECHUS
    if marque.is_file() and noms.is_file():
        # Liste redéposée (une copie garde l'ancienne date) : elle repart de son dépôt.
        os.utime(noms)
        marque.unlink()
    if noms.is_file() and noms.stat().st_mtime < limite.timestamp():
        with _sans_arreter(noms, ouverts):
            noms.unlink()
            marque.write_text(maintenant.date().isoformat() + "\n", encoding="utf-8")
            fichiers += 1
    # La table de correspondance n'est pas effacée en bloc à sa date : une campagne conservée peut encore
    # porter ses jetons, et un nouveau jeton reprendrait leur rang (deux personnes, un seul jeton). Échue, elle
    # est élaguée : seules restent les valeurs dont le jeton figure encore dans une donnée de la mission.
    table = mission.dossier / FICHIER_TABLE
    effacer_provisoires(mission.dossier)
    table_echue = table.is_file() and table.stat().st_mtime < limite.timestamp()
    # Contrat, art. 7 : un jeu part à l'échéance de sa collecte (son import), même si une campagne plus récente
    # l'utilise ; le rapport de cette campagne ne peut alors plus être regénéré.
    for sous in mission.sous_dossiers:
        for f in fichiers_de(sous) if sous.is_dir() else []:
            with _sans_arreter(f, ouverts):
                if f.is_file() and f.stat().st_mtime < limite.timestamp():
                    f.unlink()
                    fichiers += 1
                elif f.is_file() and sous == mission.cassettes and f.suffix == ".jsonl":
                    # Une campagne récente rafraîchit la date du fichier : les entrées échues s'effacent une à une.
                    fichiers += elaguer_cassette(f, limite)
                elif f.is_file() and sous == mission.exports and f.suffix == ".jsonl":
                    # Relectures exportées : chacune a sa date ; une relecture échue ne doit pas pouvoir revenir.
                    fichiers += _elaguer_export(f, limite.isoformat())
    # Une sauvegarde récente peut contenir des campagnes échues : elles y sont effacées aussi.
    for sauvegarde in sorted(mission.sauvegardes.glob("*")) if mission.sauvegardes.is_dir() else []:
        with _sans_arreter(sauvegarde, ouverts):
            if sauvegarde.is_file():
                campagnes_s, relectures_s = _purge_base(sauvegarde, limite.isoformat())
                campagnes += campagnes_s
                relectures += relectures_s
    # Sonde 3 : la table de correspondance est réécrite à chaque nouveau jeton, sa date ne dit donc rien
    # de l'âge des valeurs. Après une purge, seules restent les valeurs dont le jeton figure encore dans
    # une donnée de la mission.
    collecte_echue = any(
        jour < limite.date().isoformat()
        for jour in lire_dates(mission.dossier / FICHIER_TABLE)["vu"].values()
    )
    if base_illisible is None and (campagnes or relectures or fichiers or table_echue or collecte_echue):
        fichiers += _elaguer_table(
            mission, limite.date().isoformat()
        )  # base illisible : on ne sait pas quels jetons elle cite encore
    if ouverts:
        raise MissionError(
            f"échéance incomplète, fichier ouvert dans un autre programme : {', '.join(sorted(ouverts))}. "
            "Ferme-le, puis relance la commande : l'effacement reprendra"
        )
    return BilanPurge(campagnes, relectures, fichiers, base_illisible=base_illisible)


def effacer_traces(
    dossier: Path,
    run_ids: list[str],
    relectures: bool = False,
    avant: str | None = None,
    reponses: set[str] | None = None,
    gardees: set[str] | None = None,
) -> int:
    """Avant l'effacement en base de campagnes (purge --run, --before) ou de relectures (--reviews) : leurs
    rapports, ces campagnes dans les sauvegardes, les relectures exportées et les cassettes. La base passe
    après : elle seule dit à une relance ce qu'il restait à effacer. Rend le nombre de rapports effacés."""
    mission = Mission(dossier.name, dossier, CONSERVATION_DEFAUT, LANGUE_DEFAUT)
    rapports = _rapports_citant(mission, run_ids)
    for rapport in rapports:
        rapport.unlink()
    for sauvegarde in sorted(mission.sauvegardes.glob("*")) if mission.sauvegardes.is_dir() else []:
        if sauvegarde.is_file():
            copie = Store(sauvegarde)
            try:
                for rid in run_ids:
                    copie.purge_run(rid)
                if avant:
                    copie.purge_before(avant)
                if relectures:
                    copie.purge_reviews(avant)
                copie.vacuum()
            finally:
                copie.close()
    if relectures:
        for export in sorted(mission.exports.glob("*.jsonl")) if mission.exports.is_dir() else []:
            if avant:
                _elaguer_export(export, avant)
            else:
                export.unlink()
    # Les cassettes rejoueraient les réponses effacées et retiendraient leurs jetons dans la table.
    for cassette in (
        sorted(mission.cassettes.glob("*.jsonl")) if reponses and mission.cassettes.is_dir() else []
    ):
        oublier_reponses(cassette, reponses or set(), gardees)
    return len(rapports)


def elaguer_table(dossier: Path) -> int:
    """Après une purge : les valeurs de la table que plus aucune donnée de la mission ne cite."""
    return _elaguer_table(Mission(dossier.name, dossier, CONSERVATION_DEFAUT, LANGUE_DEFAUT))


def _elaguer_export(chemin: Path, limite: str) -> int:
    """Retire d'un export JSONL les lignes dont `created_at` précède la limite ; rend 1 si le fichier a changé."""
    objets, illisibles = jsonl.objets_lisibles(chemin)
    gardes = [o for o in objets if str(o.get("created_at", limite)) >= limite]
    if len(gardes) == len(objets) and not illisibles:
        return 0
    if gardes:
        chemin.write_text(
            "".join(json.dumps(o, ensure_ascii=False) + "\n" for o in gardes), encoding="utf-8", newline="\n"
        )
    else:
        chemin.unlink()
    return 1


def _elaguer_table(mission: Mission, limite: str | None = None) -> int:
    """Retire de la table de correspondance les valeurs collectées pour la dernière fois avant `limite`
    (contrat, art. 7 : même si un jeton les cite encore), puis celles dont le jeton n'apparaît plus nulle part
    dans la mission (base, jeux, cassettes, rapports, sauvegardes) ; rend 1 si la table a changé."""
    table = mission.dossier / FICHIER_TABLE
    if not table.is_file():
        return 0
    with verrou_table(table):
        return _elaguer_table_verrouillee(mission, table, limite)


def _elaguer_table_verrouillee(mission: Mission, table: Path, limite: str | None = None) -> int:
    jetons = lire_table(table)
    dates = lire_dates(table)
    echus = {j for j in jetons.values() if limite and dates["vu"].get(j, limite) < limite}
    if echus:
        jetons = {v: j for v, j in jetons.items() if j not in echus}
        _retenir_rangs(dates, echus)
        _ecrire_table_et_dates(table, jetons, dates)
        if not jetons:
            return 1
    contenus = _contenus(mission)
    gardes = {
        valeur: jeton
        for valeur, jeton in jetons.items()
        if any(jeton.encode("utf-8") in contenu for contenu in contenus)
    }
    if gardes == jetons:
        return 1 if echus else 0
    _retenir_rangs(dates, set(jetons.values()) - set(gardes.values()))
    _ecrire_table_et_dates(table, gardes, dates)
    return 1


def _contenus(mission: Mission) -> list[bytes]:
    """Tout ce que la mission porte hors de la table : octets, cellules des bases, noms des fichiers. Une base qui
    se ferme pendant la lecture emporte ses fichiers -wal et -shm, dont les pages rejoignent la base : tout est
    alors relu, sinon un jeton encore cité passerait pour inutile."""
    for _ in range(50):
        fichiers = [
            f
            for f in fichiers_de(mission.dossier)
            if f.name not in (FICHIER_TABLE, FICHIER_NOMS, FICHIER_DATES)
            and not f.name.startswith(PROVISOIRE)
        ]
        try:
            return (
                [f.read_bytes() for f in fichiers]
                + [texte_sqlite(f) for f in fichiers]
                + [str(f.relative_to(mission.dossier)).encode("utf-8") for f in fichiers_de(mission.dossier)]
            )
        except FileNotFoundError:
            time.sleep(0.02)
    raise MissionError(
        "la mission change pendant l'effacement : ferme les autres commandes evalab, puis relance"
    )


def _retenir_rangs(dates: dict[str, dict[str, Any]], retires: set[str]) -> None:
    """Un jeton retiré garde son rang réservé : un nouveau jeton de même nature ne le reprend jamais."""
    for jeton in retires:
        dates["vu"].pop(jeton, None)
        if (rang := rang_de(jeton)) is not None:
            dates["rangs"][rang[0]] = max(int(dates["rangs"].get(rang[0], 0)), rang[1])


def _ecrire_table_et_dates(table: Path, jetons: dict[str, str], dates: dict[str, dict[str, Any]]) -> None:
    """La table d'abord : si elle ne peut pas changer (ouverte dans un autre programme), les dates restent, et la
    relance retrouve ce qui est échu. L'inverse redonnait une durée entière à une valeur échue."""
    if jetons:
        ecrire_table(table, jetons)
    else:
        effacer_table(table)
    ecrire_table(table.with_name(FICHIER_DATES), dates)


def texte_sqlite(fichier: Path) -> bytes:
    """Texte de toutes les cellules d'une base SQLite (vide si le fichier n'en est pas une) : dans le fichier
    brut, une longue valeur est découpée en pages et un jeton peut y être coupé en deux."""
    try:
        with fichier.open("rb") as f:
            if f.read(16) != b"SQLite format 3\x00":
                return b""
        connexion = sqlite3.connect(f"{fichier.absolute().as_uri()}?mode=ro", uri=True)
    except (OSError, sqlite3.Error):
        return b""
    morceaux: list[str] = []
    try:
        tables = [r[0] for r in connexion.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for table in tables:
            for ligne in connexion.execute(f'SELECT * FROM "{table.replace(chr(34), chr(34) * 2)}"'):
                morceaux.extend(str(v) for v in ligne if isinstance(v, str))
    except sqlite3.Error:
        pass
    finally:
        connexion.close()
    return "\n".join(morceaux).encode("utf-8")


def restes_de_campagne(dossier: Path, run_id: str) -> tuple[bool, set[str]]:
    """Une campagne déjà sortie de la base (purge --run interrompue) : reste-t-il une sauvegarde ou un rapport
    qui la cite ? Rend aussi ses réponses trouvées dans les sauvegardes (pour en vider les cassettes)."""
    mission = Mission(dossier.name, dossier, CONSERVATION_DEFAUT, LANGUE_DEFAUT)
    trouvee, reponses = False, set()
    for sauvegarde in sorted(mission.sauvegardes.glob("*")) if mission.sauvegardes.is_dir() else []:
        try:
            copie = Store(sauvegarde)
        except sqlite3.DatabaseError:
            continue
        try:
            if copie.query("SELECT 1 FROM runs WHERE id=?", (run_id,)):
                trouvee = True
                reponses |= {
                    str(r["response"])
                    for r in copie.query("SELECT response FROM results WHERE run_id=?", (run_id,))
                    if r["response"]
                }
        finally:
            copie.close()
    for rapport in sorted(mission.rapports.glob("*")) if mission.rapports.is_dir() else []:
        if rapport.is_file() and re.search(
            rf"(?<![\w-]){re.escape(run_id)}(?![\w-])", rapport.read_text(encoding="utf-8", errors="replace")
        ):
            trouvee = True
    return trouvee, reponses


def _purge_base(base: Path, limite: str) -> tuple[int, int]:
    """Purge une sauvegarde SQLite d'evalab ; un fichier qui n'en est pas une est effacé (rien d'inconnu ne reste)."""
    try:
        store = Store(base)
    except sqlite3.DatabaseError:
        base.unlink()
        return 0, 0
    try:
        bilan = store.purge_before(limite), store.purge_reviews(limite)
        if any(bilan):
            store.vacuum()
        return bilan
    finally:
        store.close()
