"""Défauts trouvés par le neuvième tour d'éclaireurs (deux moitiés), gelés en tests."""

import gc
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.store.db import Store


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace : {res.exception!r}"
    return res.exit_code, res.output


def _campagne_avec_email(tmp_path: Path) -> None:
    from aide_mission import importe

    importe(
        tmp_path,
        "clients",
        [{"id": "c1", "question": "Écrire à jean.martin@client.fr ?", "reference": "Oui"}],
    )
    assert _invoque("--mission", "acme", "run", "mock:echo", "-d", "clients", "--judge", "mock:juge")[0] in (
        0,
        1,
    )


# --- moitié A


def test_purge_reviews_en_mission_efface_les_relectures_exportees(projet_acme: Path, tmp_path: Path) -> None:
    """`purge --reviews` vidait la base mais gardait exports/reviews.jsonl : `labels import` les ramenait."""
    exports = tmp_path / "missions" / "acme" / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    (exports / "reviews.jsonl").write_text(
        json.dumps({"case_id": "c1", "response": "r", "metric": "accuracy", "value": 1, "reviewer": "x"})
        + "\n",
        encoding="utf-8",
    )
    code, sortie = _invoque("--mission", "acme", "purge", "--reviews")
    assert code == 0, sortie
    assert not (exports / "reviews.jsonl").exists()


def test_purge_run_en_mission_efface_la_campagne_des_sauvegardes(projet_acme: Path, tmp_path: Path) -> None:
    """La campagne effacée restait entière dans sauvegardes/ : `restore` la ramenait."""
    _campagne_avec_email(tmp_path)
    assert _invoque("--mission", "acme", "backup", "copie.db")[0] == 0
    code, sortie = _invoque("--mission", "acme", "purge", "--run", "last")
    assert code == 0, sortie
    with sqlite3.connect(tmp_path / "missions" / "acme" / "sauvegardes" / "copie.db") as base:
        assert base.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 0


def test_import_jsonl_refuse_un_champ_inconnu(projet_acme: Path, tmp_path: Path) -> None:
    """`"refrence"` (faute de frappe) était jeté en silence : cas importé sans référence, en code 0."""
    source = tmp_path / "faq.jsonl"
    source.write_text(json.dumps({"question": "Délai ?", "refrence": "2 jours"}) + "\n", encoding="utf-8")
    code, sortie = _invoque("--mission", "acme", "dataset", "import", str(source), "--name", "faq")
    assert code == 2, sortie
    assert "refrence" in sortie


def test_base_de_mission_abimee_code_2_et_restauration(projet_acme: Path, tmp_path: Path) -> None:
    """Base de mission abîmée : toute commande --mission, restore compris, sortait en trace DatabaseError."""
    _campagne_avec_email(tmp_path)
    assert _invoque("--mission", "acme", "backup", "copie.db")[0] == 0
    gc.collect()  # les commandes lancées dans ce processus laissent leur Store au ramasse-miettes
    base = tmp_path / "missions" / "acme" / "evalab.db"
    for f in (base, base.with_name("evalab.db-wal"), base.with_name("evalab.db-shm")):
        f.unlink(missing_ok=True)
    base.write_bytes(b"pas une base sqlite" * 100)
    code, sortie = _invoque("--mission", "acme", "runs")
    assert code == 2, sortie
    assert "restore" in sortie
    copie = tmp_path / "missions" / "acme" / "sauvegardes" / "copie.db"
    code, sortie = _invoque("--mission", "acme", "restore", str(copie), "--force")
    assert code == 0, sortie
    assert _invoque("--mission", "acme", "runs")[0] == 0


def test_purge_de_mission_dans_un_depot_git(projet_acme: Path, tmp_path: Path) -> None:
    """Un .git apparu au-dessus des missions bloquait `mission purge` : rien n'était effacé."""
    (tmp_path / ".git").mkdir()
    code, sortie = _invoque("mission", "purge", "acme", "--yes")
    assert code == 0, sortie
    assert not (tmp_path / "missions" / "acme").exists()


# --- moitié B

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


def _dix_cas(suite: str, metrique: str = "accuracy") -> list[dict[str, object]]:
    return [
        {"id": f"c{i}", "suite": suite, "question": f"Q{i} ?", "expected": "answer", "reference": f"Q{i}"}
        | {"metrics": [metrique]}
        for i in range(10)
    ]


def _ajoute_au_toml(projet: Path, texte: str) -> None:
    toml = projet / "evalab.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + texte, encoding="utf-8")


def _juge_qui_rate(monkeypatch: pytest.MonkeyPatch, question: str, reponse: str) -> None:
    from evalab.providers import testing

    def juge(r: Any) -> str:
        return reponse if question in r.user else '{"raisonnement": "ok", "accuracy": 1, "relevance": 1}'

    monkeypatch.setitem(testing.COMPORTEMENTS, "juge", juge)


def _cible_qui_rate(monkeypatch: pytest.MonkeyPatch, question: str) -> None:
    """La cible écho répond à côté sur une question ; le juge simulé doit la noter 0 (`_juge_qui_rate`)."""
    from evalab.providers import testing

    def cible(r: Any) -> str:
        return "Je ne sais pas." if question in r.user else str(r.user)

    monkeypatch.setitem(testing.COMPORTEMENTS, "echo", cible)


def _nombre_de_campagnes(db: Path) -> int:
    if not db.exists():
        return 0
    with sqlite3.connect(db) as base:
        return int(base.execute("SELECT COUNT(*) FROM runs").fetchone()[0])


def test_concurrence_nulle_code_2_sans_campagne(projet_acme: Path) -> None:
    """`run -c 0` : trace ValueError (max_workers) en code 1, après avoir créé une campagne « failed »."""
    code, sortie = _invoque("run", "mock:echo", "--judge", "mock:juge", "-c", "0")
    assert code == 2, sortie
    assert _nombre_de_campagnes(projet_acme / "data" / "evalab.db") == 0


def test_compare_jeu_absent_code_2(projet_acme: Path) -> None:
    """`compare A B -d <absent>` : FileNotFoundError en trace (code 1), là où score et report rendent 2."""
    for _ in range(2):
        assert _invoque("run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1")[0] in (0, 1)
    store = Store(projet_acme / "data" / "evalab.db")
    a, b = (str(r["id"]) for r in store.query("SELECT id FROM runs ORDER BY created_at"))
    store.close()
    code, sortie = _invoque("compare", a, b, "-d", "absent")
    assert code == 2, sortie
    assert "introuvable" in sortie


def test_suite_critique_au_nom_du_client_reste_protegee(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Suite « Dupont-paiement » rangée « [NOM-1]-paiement » : critical_suites écrit en clair ne la
    protégeait plus, une bascule réussi -> raté passait la barrière en code 0."""
    from aide_mission import importe

    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont" + chr(10), encoding="utf-8")
    _ajoute_au_toml(
        projet_acme,
        "[gate]"
        + chr(10)
        + "per_suite = 10"
        + chr(10)
        + "[gate.thresholds]"
        + chr(10)
        + 'critical_suites = ["Dupont-paiement"]'
        + chr(10),
    )
    importe(tmp_path, "paie", _dix_cas("Dupont-paiement"))
    code, sortie = _invoque("--mission", "acme", *PORTE, "--suite", "paie", "--update-baseline")
    assert code == 0, sortie
    _cible_qui_rate(monkeypatch, "Q3 ?")
    _juge_qui_rate(monkeypatch, "Q3 ?", '{"raisonnement": "ok", "accuracy": 0}')
    code, sortie = _invoque("--mission", "acme", *PORTE, "--suite", "paie")
    assert code == 1, sortie


def test_api_jeu_de_mission_du_meme_nom_que_celui_du_projet(projet_acme: Path, tmp_path: Path) -> None:
    """Jeu de mission nommé « v1 » comme le jeu du projet : le tableau de bord lisait celui du projet,
    aucun cas, relecture impossible."""
    from aide_mission import campagne, importe

    from evalab.api.app import create_app
    from evalab.cli_mission import activer

    importe(
        tmp_path,
        "v1",
        [{"id": "m-1", "question": "Délai ?", "reference": "2 jours", "metrics": ["accuracy"]}],
    )
    campagne("v1")
    store = Store(tmp_path / "missions" / "acme" / "evalab.db")
    run = str(store.query("SELECT id FROM runs ORDER BY created_at DESC LIMIT 1")[0]["id"])
    store.close()
    activer("acme")
    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    reponse = client.get(f"/api/runs/{run}/cases")
    assert reponse.status_code == 200, reponse.text
    assert "m-1" in reponse.text


def test_api_reference_note_du_juge_absente(projet_acme: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Le juge rend un JSON illisible sur un cas : gate refuse de conclure (code 2), l'API concluait
    « régression » (fausse alerte sur le tableau de bord)."""
    from evalab.api.app import create_app

    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + chr(10) for c in _dix_cas("s", "relevance")), encoding="utf-8"
    )
    _ajoute_au_toml(projet_acme, "[gate]" + chr(10) + "per_suite = 10" + chr(10))
    _juge_qui_rate(monkeypatch, "Q3 ?", '{"raisonnement": "ok", "relevance": 1}')
    code, sortie = _invoque(*PORTE, "--update-baseline")
    assert code == 0, sortie
    _juge_qui_rate(monkeypatch, "Q3 ?", "pas du json")
    code, sortie = _invoque(*PORTE)
    assert code == 2, sortie
    store = Store(projet_acme / "data" / "evalab.db")
    run = str(store.query("SELECT id FROM runs ORDER BY created_at DESC LIMIT 1")[0]["id"])
    store.close()
    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    reponse = client.get(f"/api/compare?a=reference&b={run}")
    assert reponse.status_code == 409, reponse.text
