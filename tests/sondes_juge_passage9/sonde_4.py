"""Sonde 4 : `pseudo.pour_mission` ressuscite les PII échues purgées par `_elaguer_table` et ignore un `noms.txt` ajouté.

Pour corriger la sonde 48, `src/evalab/mission.py:189-219` (`_elaguer_table`) réécrit `pseudonymes.json` en retirant
les valeurs dont les données sont échues tout en conservant les valeurs récentes. Mais `src/evalab/pseudo.py:196-218`
ne juge une instance en cache périmée (`perimee`) que si le fichier `pseudonymes.json` a totalement disparu.
Dans un processus qui enchaîne plusieurs opérations sur la mission (ex. `evalab serve` ou commandes successives),
`pour_mission()` renvoie donc l'ancienne instance mémoire qui conserve la PII échue et la réécrit en clair sur
disque dès le jeton suivant ; de même, un `noms.txt` créé ou complété après le premier chargement n'est jamais relu.
"""

import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab import cli_mission
from evalab.cli import app
from evalab.config import activer_mission
from evalab.pseudo import FICHIER_NOMS, FICHIER_TABLE


def _vieillir(fichiers: list[Path], jours: int) -> None:
    t = time.time() - jours * 86400
    for f in fichiers:
        if f.is_file():
            os.utime(f, (t, t))


def _horloge(jours_en_arriere: int) -> type:
    class Horloge(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return datetime.now(tz or UTC) - timedelta(days=jours_en_arriere)

    return Horloge


def test_cache_pseudonymiseur_ressuscite_pii_echue_et_ignore_noms_ajoutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    projet = tmp_path / "projet"
    (projet / "datasets" / "v1").mkdir(parents=True)
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        '{"id":"v1-1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"R"}\n',
        encoding="utf-8",
    )
    (projet / "prompts").mkdir()
    (projet / "prompts" / "assistant-v1.md").write_text("Réponds.", encoding="utf-8")
    (projet / "evalab.toml").write_text(
        'db = "data/evalab.db"\ndataset = "datasets/v1"\nprompts = "prompts"\ncassettes = "cassettes"\n',
        encoding="utf-8",
    )
    missions_dir = tmp_path / "missions"
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(missions_dir))

    ancien = "ancien.client@exemple-client.fr"
    recent = "nouveau.client@exemple-client.fr"
    tiers = "tiers.client@exemple-client.fr"
    nom_ajoute = "Bérénice Canarides"

    cli = CliRunner()
    try:
        assert cli.invoke(app, ["mission", "init", "acme", "--conservation-jours", "30"]).exit_code == 0
        mission = missions_dir / "acme"

        # Jour 0 (il y a 40 jours) : premier import contenant `ancien`.
        src1 = tmp_path / "vieux.jsonl"
        src1.write_text(
            f'{{"id":"c1","suite":"client","question":"Écrire à {ancien} ?","reference":"oui","metrics":["accuracy"]}}\n',
            encoding="utf-8",
        )
        assert (
            cli.invoke(
                app, ["--mission", "acme", "dataset", "import", str(src1), "--name", "vieux"]
            ).exit_code
            == 0
        )
        _vieillir(list(mission.rglob("*")), 40)

        # Jour 20 (il y a 20 jours) : second import contenant `recent`.
        monkeypatch.setattr(cli_mission, "datetime", _horloge(20))
        src2 = tmp_path / "neuf.jsonl"
        src2.write_text(
            f'{{"id":"c1","suite":"client","question":"Écrire à {recent} ?","reference":"oui","metrics":["accuracy"]}}\n',
            encoding="utf-8",
        )
        assert (
            cli.invoke(app, ["--mission", "acme", "dataset", "import", str(src2), "--name", "neuf"]).exit_code
            == 0
        )
        _vieillir([mission / FICHIER_TABLE, *(mission / "jeux" / "neuf").rglob("*")], 20)

        # Jour 40 (aujourd'hui) : la purge automatique supprime `vieux` et élague `ancien` de pseudonymes.json.
        monkeypatch.setattr(cli_mission, "datetime", datetime)
        res_ver = cli.invoke(app, ["--mission", "acme", "version"])
        assert res_ver.exit_code == 0, res_ver.output
        assert not (mission / "jeux" / "vieux" / "cases.jsonl").exists()
        table_apres_purge = (mission / FICHIER_TABLE).read_text(encoding="utf-8")
        assert ancien not in table_apres_purge and recent in table_apres_purge

        # Le client fournit ensuite noms.txt et un nouvel import est lancé dans la mission.
        (mission / FICHIER_NOMS).write_text(f"{nom_ajoute}\n", encoding="utf-8")
        src3 = tmp_path / "tiers.jsonl"
        src3.write_text(
            f'{{"id":"c1","suite":"client","question":"Dossier de {nom_ajoute} ({tiers}) ?","reference":"oui","metrics":["accuracy"]}}\n',
            encoding="utf-8",
        )
        res_imp3 = cli.invoke(app, ["--mission", "acme", "dataset", "import", str(src3), "--name", "tiers"])
        assert res_imp3.exit_code == 0, res_imp3.output

        table_finale = (mission / FICHIER_TABLE).read_text(encoding="utf-8")
        cases_tiers = (mission / "jeux" / "tiers" / "cases.jsonl").read_text(encoding="utf-8")

        # FAILLE : `ancien` (purgé!) est ressuscité dans pseudonymes.json, et `nom_ajoute` passe en clair.
        assert ancien in table_finale
        assert nom_ajoute in cases_tiers
    finally:
        activer_mission(None)
