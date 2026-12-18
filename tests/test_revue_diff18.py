"""Effets de bord des correctifs du dix-huitième tour (relecture du diff), gelés."""

import json
from pathlib import Path

from aide_mission import CAS, campagne, importe
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.repetitions import CasRepete, lignes


def _cli(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), repr(res.exception)
    return res.exit_code, res.output


def _noms(tmp_path: Path, *noms: str) -> None:
    (tmp_path / "missions" / "acme" / "noms.txt").write_text(
        "".join(n + chr(10) for n in noms), encoding="utf-8"
    )


def test_passages_notes_compte_les_passages() -> None:
    from evalab.repetitions import passages_notes

    a = CasRepete("a", ("accuracy=1", "sans note"), (1.0, None), None, ({"accuracy": 1.0}, {}))
    b = CasRepete("b", ("sans note", "accuracy=1"), (None, 1.0), None, ({}, {"accuracy": 1.0}))
    assert passages_notes([a, b]) == 2


def test_console_repeat_ne_conclut_pas_sans_deux_passages_notes() -> None:
    seul = CasRepete("a", ("accuracy=1", "sans note"), (1.0, None), None, ({"accuracy": 1.0}, {}))
    sortie = chr(10).join(lignes("mock:echo", [seul], 2))
    assert "non mesurée" in sortie, sortie
    assert "Aucun cas instable" not in sortie and "100%" not in sortie, sortie


def test_cible_intacte_dans_la_console(projet_acme: Path, tmp_path: Path) -> None:
    importe(tmp_path, "client", CAS)
    _noms(tmp_path, "Echo")
    code, sortie = _cli("--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge")
    assert code == 0, sortie
    assert "sur mock:echo" in sortie, sortie


def test_chemin_affiche_existe_quand_la_mission_porte_le_nom_du_client(
    projet_acme: Path, tmp_path: Path
) -> None:
    importe(tmp_path, "client", CAS)
    campagne("client")
    _noms(tmp_path, "Acme")
    code, sortie = _cli("--mission", "acme", "audit-report", "last", "--out", "r.html")
    assert code == 0, sortie
    assert "[NOM-" not in sortie, sortie


def test_reference_en_clair_reecrite_sous_le_nom_masque(projet_acme: Path, tmp_path: Path) -> None:
    cas = {"suite": "factual", "question": "Q ?", "expected": "answer", "metrics": ["accuracy"]}
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(cas | {"id": f"v1-{i}", "reference": f"R{i}"}) + chr(10) for i in range(10)),
        encoding="utf-8",
    )
    toml = projet_acme / "evalab.toml"
    toml.write_text(
        toml.read_text(encoding="utf-8") + chr(10) + "[gate]" + chr(10) + "per_suite = 10" + chr(10)
    )
    porte = ["--mission", "acme", "gate", "--target", "mock:echo", "--judge", "mock:juge"]
    porte += ["--prompt", "assistant-v1", "--cache", "off", "--update-baseline", "--reference", "Dupont"]
    code, sortie = _cli(*porte)
    assert code == 0, sortie
    dossier = tmp_path / "missions" / "acme" / "baselines"
    (dossier / "Dupont.json").write_text(
        next(dossier.glob("*.json")).read_text(encoding="utf-8"), encoding="utf-8"
    )
    for f in dossier.glob("*.json"):
        if f.name != "Dupont.json":
            f.unlink()
    _noms(tmp_path, "Dupont")
    code, sortie = _cli(*porte)
    assert code == 0, sortie
    restants = sorted(f.name for f in dossier.glob("*.json"))
    assert "Dupont.json" not in restants and len(restants) == 1, restants
