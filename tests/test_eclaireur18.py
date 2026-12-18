"""Défauts du dix-huitième tour (éclaireurs A et B), gelés."""

import json
from pathlib import Path

import pytest
from aide_mission import CAS, importe, rapport
from typer.testing import CliRunner

from evalab.cli import app
from evalab.cli_mission import activer
from evalab.config import activer_mission, load_config
from evalab.repetitions import CasRepete


def _cli(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), repr(res.exception)
    return res.exit_code, res.output


# --- Éclaireur A --------------------------------------------------------------------------------------


def test_import_refuse_ne_cite_pas_la_donnee_en_clair(projet_acme: Path, tmp_path: Path) -> None:
    cas = {"suite": "s", "question": "Q ?", "reference": "R", "expected": "answer", "metrics": ["accuracy"]}
    source = tmp_path / "doublon.jsonl"
    source.write_text(
        "".join(json.dumps(cas | {"id": "jean.martin@exemple.fr"}) + "\n" for _ in range(2)), encoding="utf-8"
    )
    code, sortie = _cli("--mission", "acme", "dataset", "import", str(source), "--name", "x")
    assert code == 2, sortie
    assert "jean.martin@exemple.fr" not in sortie


def test_console_masque_un_nom_ajoute_apres_la_campagne(projet_acme: Path, tmp_path: Path) -> None:
    importe(tmp_path, "client", CAS)
    commande = ["--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge"]
    assert _cli(*commande, "--label", "Dupont v1")[0] == 0
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    for args in (("runs",), ("report", "last")):
        code, sortie = _cli("--mission", "acme", *args)
        assert code == 0, sortie
        assert "dupont" not in sortie.lower(), (args, sortie)


def test_nom_de_reference_pseudonymise(projet_acme: Path, tmp_path: Path) -> None:
    from evalab.regression import baseline_path

    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    activer("acme")
    try:
        chemin = baseline_path(load_config(None), "Dupont")
    finally:
        activer_mission(None)
    assert "dupont" not in chemin.name.lower(), chemin


def test_reference_intacte_si_l_ecriture_echoue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from evalab.regression import GateSetupError, write_baseline

    chemin = tmp_path / "audit.json"
    chemin.write_text('{"ancienne": true}\n', encoding="utf-8")
    ecrire = Path.write_text

    def disque_plein(self: Path, *a: object, **k: object) -> int:
        if self.name.endswith(".tmp"):
            raise OSError(28, "No space left on device")
        return ecrire(self, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "write_text", disque_plein)
    with pytest.raises(GateSetupError):
        write_baseline(chemin, {"nouvelle": True})
    assert json.loads(chemin.read_text(encoding="utf-8")) == {"ancienne": True}


# --- Éclaireur B --------------------------------------------------------------------------------------


def test_repetitions_refusees_avec_une_cassette_rejouee(projet_acme: Path) -> None:
    code, sortie = _cli("run", "mock:echo", "--judge", "mock:juge", "--repeat", "2", "--cache", "auto")
    assert code == 2, sortie
    assert "stabilité" in sortie


def test_barriere_sans_aucun_cas_ne_conclut_pas(projet_acme: Path) -> None:
    porte = [
        "gate",
        "--target",
        "mock:echo",
        "--judge",
        "mock:juge",
        "--prompt",
        "assistant-v1",
        "--cache",
        "off",
    ]
    cas = {"suite": "factual", "question": "Q ?", "expected": "answer", "metrics": ["accuracy"]}
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(cas | {"id": f"v1-{i}", "reference": f"R{i}"}) + chr(10) for i in range(10)),
        encoding="utf-8",
    )
    toml = projet_acme / "evalab.toml"
    toml.write_text(
        toml.read_text(encoding="utf-8") + chr(10) + "[gate]" + chr(10) + "per_suite = 10" + chr(10)
    )
    code, sortie = _cli(*porte, "--update-baseline")
    assert code == 0, sortie
    reference = next((projet_acme / "baselines").glob("*.json"))
    doc = json.loads(reference.read_text(encoding="utf-8"))
    reference.write_text(json.dumps(doc | {"cases": [], "scores": {}}), encoding="utf-8")
    code, sortie = _cli(*porte)
    assert code == 2, sortie
    assert "aucun cas noté" in sortie, sortie


def test_cas_note_une_seule_fois_n_est_pas_mesure() -> None:
    seul = CasRepete("c", ("accuracy=1", "sans note"), (1.0, None), None, ({"accuracy": 1.0}, {}))
    deux = CasRepete("c", ("accuracy=1", "accuracy=1"), (1.0, 1.0), None, ({"accuracy": 1.0},) * 2)
    assert not seul.mesure and deux.mesure


def test_perimetre_cite_les_suites_jouees(projet_acme: Path, tmp_path: Path) -> None:
    cas = [
        {"id": f"{s}-{i}", "suite": s, "question": f"Q {s} {i} ?", "reference": "R", "expected": "answer"}
        | {"metrics": ["accuracy"]}
        for s in ("alpha", "beta")
        for i in range(2)
    ]
    importe(tmp_path, "deux", cas)
    commande = ["--mission", "acme", "run", "mock:echo", "-d", "deux", "--judge", "mock:juge"]
    assert _cli(*commande, "--suite", "alpha")[0] == 0
    code, html = rapport(tmp_path)
    assert code == 0, html
    assert "Suites jouées : alpha" in html


def test_barre_verticale_echappee_dans_le_contre_audit() -> None:
    from evalab.cli_regression import _cellule

    assert _cellule("SAV | retours") == "SAV \\| retours"
