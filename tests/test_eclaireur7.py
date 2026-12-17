"""Défauts trouvés par le septième tour d'éclaireurs (deux moitiés), gelés en tests. Les familles
« identifiant en clair dans un livrable » et « fichier abîmé en trace Python » sont couvertes par les bancs
test_banc_livrables.py et test_banc_codes_sortie.py."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.pseudo import Pseudonymiseur
from evalab.store.db import Store


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    return res.exit_code, res.output


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Mme N'Diaye", "Mme N\u2019Diaye"),
        ("Jean Dupont", "Jean\u00a0Dupont"),
        ("+44 20 7946 0958", "+44 (0)20 7946 0958"),
    ],
)
def test_meme_valeur_meme_jeton(tmp_path: Path, a: str, b: str) -> None:
    """Deux écritures d'une même valeur recevaient deux jetons : une bonne réponse (« N’Diaye ») était notée
    fausse contre la référence (« N'Diaye »)."""
    pseudo = Pseudonymiseur(tmp_path / "table.json", ["N'Diaye", "Jean Dupont"])
    assert pseudo.texte(a) == pseudo.texte(b)


def test_calibrate_ne_reecrit_pas_les_notes_de_la_campagne(projet_acme: Path) -> None:
    """Étalonner le juge même de la campagne rejouait ses verdicts sous son identifiant : les notes
    officielles changeaient après coup (rapport régénéré faux)."""
    from evalab.providers import testing

    assert _invoque("run", "mock:echo", "--judge", "mock:juge")[0] in (0, 1)
    store = Store(projet_acme / "data" / "evalab.db")
    avant = store.query(
        "SELECT s.case_id, s.metric, s.value FROM scores s JOIN runs r ON r.id = s.run_id WHERE s.source = r.judge ORDER BY 1, 2"
    )
    store.close()
    testing.COMPORTEMENTS["juge"] = lambda r: '{"raisonnement": "non", "accuracy": 0}'
    _invoque("calibrate", "last", "-j", "mock:juge", "--perturb", "0")
    store = Store(projet_acme / "data" / "evalab.db")
    apres = store.query(
        "SELECT s.case_id, s.metric, s.value FROM scores s JOIN runs r ON r.id = s.run_id WHERE s.source = r.judge ORDER BY 1, 2"
    )
    store.close()
    assert apres == avant


def test_update_baseline_repare_une_reference_illisible(projet_acme: Path) -> None:
    """Le message d'une référence illisible demandait « --update-baseline », qui relisait l'ancienne et
    sortait en code 2 sans rien réécrire."""
    cas = [
        {"id": f"c{i}", "suite": "s", "question": f"Q{i} ?", "expected": "answer", "reference": "R"}
        | {"metrics": ["accuracy"]}
        for i in range(10)
    ]
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )
    toml = projet_acme / "evalab.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + "\n[gate]\nper_suite = 10\n", encoding="utf-8")
    (projet_acme / "baselines").mkdir(exist_ok=True)
    reference = projet_acme / "baselines" / "gate.json"
    reference.write_text("<<<<<<< HEAD\n", encoding="utf-8")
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
    code, sortie = _invoque(*porte, "--update-baseline")
    assert code == 0, sortie
    assert json.loads(reference.read_text(encoding="utf-8"))["scores"]


def test_jeu_homonyme_importe_ne_remplace_pas_celui_de_la_campagne(projet_acme: Path, tmp_path: Path) -> None:
    """Un jeu importé sous le nom d'un jeu du projet (« v1 ») était relu à la place de celui-ci par les
    campagnes déjà faites sur le projet : le rapport refusait (« le jeu actuel est … »)."""
    assert _invoque("--mission", "acme", "run", "mock:echo", "--judge", "mock:juge")[0] in (0, 1)
    source = tmp_path / "faq.jsonl"
    source.write_text(json.dumps({"question": "Délai ?", "reference": "2 jours"}) + "\n", encoding="utf-8")
    code, sortie = _invoque("--mission", "acme", "dataset", "import", str(source), "--name", "v1")
    assert code == 0, sortie
    code, sortie = _invoque("--mission", "acme", "audit-report", "last", "--out", "r.html")
    assert code == 0, sortie
    html = (tmp_path / "missions" / "acme" / "rapports" / "r.html").read_text(encoding="utf-8")
    assert "Délai" not in html
