"""Défauts trouvés par le huitième tour d'éclaireurs (deux moitiés), gelés en tests."""

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.store.db import Store

PORTE = [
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


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace : {res.exception!r}"
    return res.exit_code, res.output


def _jeu_de_barriere(projet: Path) -> None:
    cas = [
        {"id": f"c{i}", "suite": "s", "question": f"Q{i} ?", "expected": "answer", "reference": f"Q{i}"}
        | {"metrics": ["accuracy"]}
        for i in range(10)
    ]
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )
    toml = projet / "evalab.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + "\n[gate]\nper_suite = 10\n", encoding="utf-8")


def test_reference_sans_relecture_humaine_locale(projet_acme: Path) -> None:
    """Une relecture humaine en base locale entrait dans la référence : la CI, sans base, signalait une
    régression que la machine locale ne voyait pas."""
    _jeu_de_barriere(projet_acme)
    code, sortie = _invoque(*PORTE, "--update-baseline")
    assert code == 0, sortie
    store = Store(projet_acme / "data" / "evalab.db")
    run = store.query("SELECT id FROM runs ORDER BY created_at DESC LIMIT 1")[0]["id"]
    reponse = store.query("SELECT response FROM results WHERE run_id=? AND case_id='c0'", (run,))[0][
        "response"
    ]
    store.save_review("c0", reponse, "accuracy", 0.0, "humain")
    store.close()
    code, sortie = _invoque(*PORTE, "--update-baseline")
    assert code == 0, sortie
    reference = json.loads((projet_acme / "baselines" / "gate.json").read_text(encoding="utf-8"))
    assert reference["scores"]["c0"]["accuracy"] == 1.0


def test_gate_suite_sous_le_nom_du_client(projet_acme: Path, tmp_path: Path) -> None:
    """Jeu importé « dupont-faq » (rangé « [NOM-1]-faq ») : `gate --suite dupont-faq` ne le trouvait pas."""
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    toml = projet_acme / "evalab.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + "\n[gate]\nper_suite = 10\n", encoding="utf-8")
    source = tmp_path / "faq.jsonl"
    source.write_text(
        "".join(
            json.dumps({"question": f"Q{i} ?", "reference": "R", "metrics": ["accuracy"]}) + "\n"
            for i in range(10)
        ),
        encoding="utf-8",
    )
    assert _invoque("--mission", "acme", "dataset", "import", str(source), "--name", "dupont-faq")[0] == 0
    code, sortie = _invoque("--mission", "acme", *PORTE, "--suite", "dupont-faq", "--update-baseline")
    assert "introuvable" not in sortie, sortie
    assert code == 0, sortie


def test_labels_import_sans_export_code_2(projet_acme: Path) -> None:
    """`labels import` avant tout export (nouvelle machine) : trace FileNotFoundError en code 1."""
    code, sortie = _invoque("labels", "import")
    assert code == 2, sortie
    assert "labels export" in sortie


@pytest.mark.parametrize("cle", ["dataset", "cases"])
def test_reference_sans_cle_code_2(projet_acme: Path, cle: str) -> None:
    """Référence sans « dataset » ou « cases » : KeyError en code 1, lue comme une régression."""
    _jeu_de_barriere(projet_acme)
    code, sortie = _invoque(*PORTE, "--update-baseline")
    assert code == 0, sortie
    chemin = projet_acme / "baselines" / "gate.json"
    doc = json.loads(chemin.read_text(encoding="utf-8"))
    del doc[cle]
    chemin.write_text(json.dumps(doc), encoding="utf-8")
    code, sortie = _invoque(*PORTE)
    assert code == 2, sortie


def test_api_compare_refuse_une_campagne_incomplete(projet_acme: Path) -> None:
    """`/api/compare?a=reference` concluait « régression » sur une campagne avec des cas en erreur, là où
    `evalab gate` refuse de conclure."""
    _jeu_de_barriere(projet_acme)
    code, sortie = _invoque(*PORTE, "--update-baseline")
    assert code == 0, sortie
    assert _invoque("run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1")[0] in (0, 1)
    store = Store(projet_acme / "data" / "evalab.db")
    run = store.query("SELECT id FROM runs ORDER BY created_at DESC LIMIT 1")[0]["id"]
    store.close()
    with sqlite3.connect(projet_acme / "data" / "evalab.db") as base:
        base.execute("UPDATE results SET status='error' WHERE run_id=? AND case_id IN ('c0','c1')", (run,))
    from evalab.api.app import create_app

    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    reponse = client.get(f"/api/compare?a=reference&b={run}")
    assert reponse.status_code == 409, reponse.text


# --- moitié A


def test_export_de_relectures_coupe_ne_bloque_pas_la_mission(projet_acme: Path, tmp_path: Path) -> None:
    """`exports/reviews.jsonl` coupé (écriture interrompue) : toute commande --mission sortait en trace."""
    exports = tmp_path / "missions" / "acme" / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    (exports / "reviews.jsonl").write_text(
        '{"case_id": "c1", "created_at": "2999-01-01"}\n{"case_id": "c2", "crea', encoding="utf-8"
    )
    code, sortie = _invoque("--mission", "acme", "runs")
    assert code == 0, sortie
    code, sortie = _invoque("--mission", "acme", "labels", "import")
    assert code in (0, 2), sortie


def test_cassette_avec_separateur_unicode_rejouee(projet_acme: Path) -> None:
    """Réponse contenant U+2028 : la cassette la prenait pour une ligne tronquée et l'effaçait ; le rejeu
    (mode de la CI) n'avait plus la réponse."""
    from evalab.providers import testing

    testing.COMPORTEMENTS["sep"] = lambda r: "ligne 1\u2028ligne 2"
    assert _invoque("run", "mock:sep", "--cache", "record")[0] in (0, 1)
    cassette = projet_acme / "cassettes" / "mock__sep.jsonl"
    assert "\u2028" in cassette.read_text(encoding="utf-8")
    code, sortie = _invoque("run", "mock:sep", "--cache", "replay")
    assert code in (0, 1), sortie
    assert "\u2028" in cassette.read_text(encoding="utf-8"), "réponse effacée de la cassette"
    store = Store(projet_acme / "data" / "evalab.db")
    erreurs = store.query("SELECT COUNT(*) AS n FROM results WHERE status != 'ok'")[0]["n"]
    store.close()
    assert erreurs == 0


def test_purge_run_en_mission_efface_rapports_et_table(projet_acme: Path, tmp_path: Path) -> None:
    """`purge --run` ne touchait que la base : la valeur restait dans pseudonymes.json et le rapport restait."""
    from aide_mission import importe

    importe(
        tmp_path,
        "clients",
        [
            {"id": "c1", "question": "Écrire à marie.curie@exemple.fr ?", "reference": "Oui"}
            | {"metrics": ["accuracy"]}
        ],
    )
    assert _invoque("--mission", "acme", "run", "mock:echo", "-d", "clients", "--judge", "mock:juge")[0] in (
        0,
        1,
    )
    assert _invoque("--mission", "acme", "audit-report", "last", "--out", "r.html")[0] == 0
    (tmp_path / "missions" / "acme" / "jeux" / "clients" / "cases.jsonl").unlink()
    code, sortie = _invoque("--mission", "acme", "purge", "--run", "last")
    assert code == 0, sortie
    mission = tmp_path / "missions" / "acme"
    assert not (mission / "rapports" / "r.html").exists()
    table = mission / "pseudonymes.json"
    assert not table.exists() or "marie.curie" not in table.read_text(encoding="utf-8")


def test_nom_qui_est_aussi_une_nature_de_jeton(tmp_path: Path) -> None:
    """« Iban » dans noms.txt réécrivait le jeton déjà posé : « [[NOM-1]-1] » au lieu de « [IBAN-1] »."""
    from evalab.pseudo import Pseudonymiseur

    pseudo = Pseudonymiseur(tmp_path / "table.json", ["Iban", "Nir"])
    texte = pseudo.texte("Virement vers FR76 3000 6000 0112 3456 7890 189, Iban le sait.")
    assert "[IBAN-1]" in texte and "[[" not in texte
    assert "[NOM-" in texte
