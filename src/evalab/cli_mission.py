"""Commandes `evalab mission …` et activation de l'option globale `--mission`."""

import contextlib
import sqlite3
import sys
from datetime import UTC, datetime
from typing import Annotated

import typer

from evalab.config import EspaceMission, activer_mission
from evalab.mission import (
    CONSERVATION_DEFAUT,
    MissionError,
    charger_mission,
    dossier_missions,
    init_mission,
    noms_echus,
    purger_echues,
    purger_mission,
)

mission_app = typer.Typer(help="Espaces de mission : les données d'un client, hors du dépôt.")


def activer(nom: str | None) -> None:
    """Appelée avant chaque commande : active la mission demandée et purge ses données échues ; hors
    mission, purge celles de toutes les missions du poste (une mission qu'on ne rouvre plus part à sa date)."""
    activer_mission(None)
    if nom is None:
        _purger_les_autres()
        return
    try:
        mission = charger_mission(nom)
    except MissionError as e:
        _purger_malgre_le_refus(nom)
        print(f"ERREUR : {e}")
        raise typer.Exit(2) from e
    bilan = purger_echues(mission, datetime.now(UTC))
    if bilan.base_illisible is not None:
        # La commande continue (restore doit pouvoir la remplacer) ; ses campagnes échues partiront ensuite.
        print(
            f"ATTENTION : base de la mission illisible ({bilan.base_illisible}) : effacement des campagnes "
            "échues reporté.",
            file=sys.stderr,
        )
    if bilan.campagnes or bilan.relectures or bilan.fichiers:
        print(
            f"Conservation ({mission.conservation_jours} j) : {bilan.campagnes} campagne(s), "
            f"{bilan.relectures} relecture(s) et {bilan.fichiers} fichier(s) échus effacés."
        )
    if (date := noms_echus(mission)) is not None:
        print(
            f"ERREUR : la liste noms.txt de la mission a été effacée à échéance le {date} : sans elle, les noms "
            "du client partiraient en clair. Redépose noms.txt (vide si la mission n'a plus de noms)."
        )
        raise typer.Exit(2)
    activer_mission(
        EspaceMission(
            mission.nom,
            mission.db,
            mission.cassettes,
            mission.jeux,
            mission.baselines,
            mission.exports,
            mission.langue,
        )
    )


@mission_app.command("init")
def init(
    nom: Annotated[str, typer.Argument(help="Nom du client : minuscules, chiffres, tirets.")],
    conservation: Annotated[
        int, typer.Option("--conservation-jours", help="Durée de conservation des données du client.")
    ] = CONSERVATION_DEFAUT,
    langue: Annotated[
        str,
        typer.Option("--langue", help="Langue du juge et du rapport livré : fr ou en."),
    ] = "fr",
) -> None:
    """Crée l'espace d'une mission hors du dépôt ($EVALAB_MISSIONS, sinon ~/evalab-missions)."""
    try:
        mission = init_mission(nom, conservation_jours=conservation, langue=langue)
    except MissionError as e:
        print(f"ERREUR : {e}")
        raise typer.Exit(2) from e
    print(
        f"Mission {mission.nom} créée : {mission.dossier} (conservation {mission.conservation_jours} j, langue {mission.langue})"
    )


@mission_app.command("purge")
def purge(
    nom: Annotated[str, typer.Argument(help="Nom de la mission à effacer entièrement.")],
    oui: Annotated[bool, typer.Option("--yes", help="Confirme l'effacement définitif.")] = False,
) -> None:
    """Efface définitivement tout l'espace d'une mission (base, cassettes, rapports, jeux)."""
    if not oui:
        print("Effacement définitif : relancer avec --yes pour confirmer.")
        raise typer.Exit(2)
    try:
        dossier = purger_mission(nom)
    except MissionError as e:
        print(f"ERREUR : {e}")
        raise typer.Exit(2) from e
    print(f"Mission {nom} effacée : {dossier}")


def _purger_malgre_le_refus(nom: str) -> None:
    """Mission refusée (dépôt git au-dessus d'elle) : ses données échues partent quand même à leur date."""
    # Mission introuvable ou illisible : le message de refus suffit.
    with contextlib.suppress(MissionError, OSError, sqlite3.Error, ValueError):
        purger_echues(charger_mission(nom, verifier_git=False), datetime.now(UTC))


def _purger_les_autres() -> None:
    """Échéance de toutes les missions, lancée par une commande hors mission."""
    parent = dossier_missions()
    if not parent.is_dir():
        return
    for marqueur in sorted(parent.glob("*/.evalab-mission")):
        nom = marqueur.parent.name
        try:
            bilan = purger_echues(charger_mission(nom, verifier_git=False), datetime.now(UTC))
        except (MissionError, OSError, sqlite3.Error, ValueError) as e:
            print(f"ATTENTION : échéance de la mission {nom} non appliquée : {e}", file=sys.stderr)
            continue
        if bilan.campagnes or bilan.relectures or bilan.fichiers:
            print(
                f"Mission {nom} : {bilan.campagnes} campagne(s), {bilan.relectures} relecture(s) et "
                f"{bilan.fichiers} fichier(s) échus effacés.",
                file=sys.stderr,
            )


@mission_app.command("list")
def lister() -> None:
    """Liste les missions existantes."""
    parent = dossier_missions()
    noms = sorted(p.parent.name for p in parent.glob("*/.evalab-mission")) if parent.exists() else []
    print("\n".join(noms) if noms else f"Aucune mission dans {parent}.")


def register(app: typer.Typer) -> None:
    app.add_typer(mission_app, name="mission")
