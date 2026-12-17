"""Banc mesuré de la conservation : chaque relecture trouvait un nouvel endroit où une donnée échue
survivait (table, cassette, export, rapport, sauvegarde) ou une donnée encore utile disparaissait (jeu,
noms.txt). Le banc monte une vraie mission avec deux campagnes, l'une échue, l'autre récente, passe par
toutes les commandes qui écrivent dans la mission, purge, puis vérifie deux invariants sur **tous** les
fichiers de la mission :

1. rien de la campagne échue ne reste nulle part (identifiant, question, adresse en clair) ;
2. la campagne récente reste entière et livrable (rapport d'audit en code 0, sur tous ses cas).

Un nouvel endroit qui écrit dans la mission s'ajoute ici (une commande de plus), pas dans un test isolé."""

import json
import os
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aide_mission import importe
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.mission import charger_mission, purger_echues
from evalab.store.db import Store

ANCIENNE = "ANCIENNE-7Q3"
ADRESSE_ANCIENNE = "ancien.client@exemple.fr"
RECENTE = "RECENTE-5K8"
ADRESSE_RECENTE = "recent.client@exemple.fr"


def _cli(*args: str) -> str:
    res = CliRunner().invoke(app, ["--mission", "acme", *args])
    activer_mission(None)
    assert res.exit_code == 0, (args, res.output, res.exception)
    return res.output


def _cas(prefixe: str, adresse: str) -> list[dict[str, object]]:
    return [
        {
            "id": f"{prefixe.lower()}-{i}",
            "suite": "client",
            "question": f"{prefixe} question {i} : écrire à {adresse} ?",
            "reference": f"Écrire à {adresse}",
            "expected": "answer",
            "metrics": ["accuracy"],
        }
        for i in range(3)
    ]


def _dernier_run(mission_db: Path) -> str:
    with sqlite3.connect(mission_db) as c:
        return str(c.execute("SELECT id FROM runs ORDER BY created_at DESC LIMIT 1").fetchone()[0])


def _contenus(dossier: Path) -> dict[Path, bytes]:
    return {f: f.read_bytes() for f in dossier.rglob("*") if f.is_file()}


def test_purge_efface_tout_l_echu_et_garde_tout_le_recent(projet_acme: Path, tmp_path: Path) -> None:
    mission = charger_mission("acme", tmp_path / "missions")
    noms = mission.dossier / "noms.txt"
    noms.write_text("Martin\n", encoding="utf-8")

    # Campagne ancienne : jeu, campagne notée, relecture humaine, export des relectures.
    importe(tmp_path, "ancien", _cas(ANCIENNE, ADRESSE_ANCIENNE))
    _cli("run", "mock:echo", "-d", "ancien", "--judge", "mock:juge")
    run_ancien = _dernier_run(mission.db)
    store = Store(mission.db)
    with sqlite3.connect(mission.db) as c:
        case_id, reponse = c.execute(
            "SELECT case_id, response FROM results WHERE run_id=?", (run_ancien,)
        ).fetchone()
    store.save_review(case_id, reponse, "accuracy", 1.0, "relecteur", "", "aleatoire", dataset="ancien")
    store.close()
    _cli("labels", "export")

    coupure = datetime.now(UTC)
    time.sleep(1.2)
    os.utime(noms)  # liste confirmée par le client après la coupure

    # Campagne récente, puis tout ce qui s'écrit après coup : rapports des deux, sauvegarde, export.
    importe(tmp_path, "recent", _cas(RECENTE, ADRESSE_RECENTE))
    _cli("run", "mock:echo", "-d", "recent", "--judge", "mock:juge")
    run_recent = _dernier_run(mission.db)
    _cli("audit-report", run_ancien, "--out", "ancien.html")
    _cli("audit-report", run_recent, "--out", "recent.html")
    _cli("backup", "copie.db")
    _cli("labels", "export")

    purger_echues(mission, coupure + timedelta(days=mission.conservation_jours))

    # 1. Rien de l'échu, nulle part.
    for fichier, octets in _contenus(mission.dossier).items():
        texte = octets.decode("utf-8", errors="replace").lower()
        for trace in (ANCIENNE.lower(), ADRESSE_ANCIENNE, run_ancien.lower()):
            assert trace not in texte, f"{trace} survit dans {fichier.relative_to(mission.dossier)}"

    # 2. Le récent, entier et livrable.
    sortie = _cli("audit-report", run_recent, "--out", "apres.html")
    html = (mission.rapports / "apres.html").read_text(encoding="utf-8")
    assert "3 cas évalués" in html, sortie
    table = json.loads((mission.dossier / "pseudonymes.json").read_text(encoding="utf-8"))
    assert any(ADRESSE_RECENTE in cle for cle in table), "jeton de la campagne récente perdu"
    assert (mission.dossier / "noms.txt").is_file()
