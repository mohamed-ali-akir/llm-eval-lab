"""Effets de bord des correctifs du dix-neuvième tour (relecture du diff), gelés."""

import json
import subprocess
import sys
from pathlib import Path

from aide_mission import CAS, importe
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.core.models import Case
from evalab.core.scoring import exact_scores
from evalab.pseudo import FICHIER_DATES


def _cli(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), repr(res.exception)
    return res.exit_code, res.output


def _noms(tmp_path: Path, *noms: str) -> None:
    (tmp_path / "missions" / "acme" / "noms.txt").write_text(
        "".join(n + chr(10) for n in noms), encoding="utf-8"
    )


def test_dates_illisibles_ne_figent_pas_la_commande(projet_acme: Path, tmp_path: Path) -> None:
    importe(tmp_path, "client", CAS)
    _noms(tmp_path, "Dupont")
    (tmp_path / "missions" / "acme" / FICHIER_DATES).write_text("{pas du json", encoding="utf-8")
    source = tmp_path / "autre.jsonl"
    cas = CAS[0] | {"id": "autre-1", "question": "Écrire à marie.curie@exemple.fr ?"}
    source.write_text(json.dumps(cas, ensure_ascii=False) + chr(10), encoding="utf-8")
    commande = [sys.executable, "-m", "evalab.cli", "--mission", "acme", "dataset", "import", str(source)]
    fini = subprocess.run([*commande, "--name", "autre"], capture_output=True, timeout=120, cwd=projet_acme)
    assert fini.returncode == 0, fini.stdout.decode(errors="replace") + fini.stderr.decode(errors="replace")


def test_nom_colle_a_deux_points_masque(projet_acme: Path, tmp_path: Path) -> None:
    cas = [CAS[0] | {"id": "dupont:001", "question": "Interlocuteur:Dupont, délai de remboursement ?"}]
    importe(tmp_path, "client", cas)
    assert _cli("--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge")[0] == 0
    _noms(tmp_path, "Dupont")
    code, sortie = _cli("--mission", "acme", "show", "last")
    assert code == 0, sortie
    assert "dupont" not in sortie.lower(), sortie


def _cas(reference: str) -> Case:
    return Case(
        id="c-1", suite="s", question="Q ?", expected="answer", reference=reference, metrics=["accuracy"]
    )


def test_reference_nombre_suivie_d_une_unite() -> None:
    (score,) = exact_scores(_cas("48"), "Sous 48 h.")
    assert score.value == 1.0, score


def test_phrase_absente_reste_un_echec_sans_juge() -> None:
    (score,) = exact_scores(
        _cas("Le remboursement est versé sous deux semaines sur le compte d'origine"),
        "Je ne sais pas, voyez la météo.",
    )
    assert score.value == 0.0 and score.source != "exact", score
