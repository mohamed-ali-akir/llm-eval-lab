"""Défauts trouvés par le quinzième tour d'éclaireurs (deux moitiés), gelés en tests."""

import json
import sqlite3
from pathlib import Path

import pytest
from aide_mission import importe
from typer.testing import CliRunner

from evalab import etalonnage
from evalab.audit_report import rapport_audit
from evalab.cli import app
from evalab.config import activer_mission
from evalab.core.models import Case, Expected, Metric
from evalab.providers import testing
from evalab.store.db import Store


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace : {res.exception!r}"
    return res.exit_code, res.output


# --- moitié A


def test_nir_sans_cle_masque(projet_acme: Path, tmp_path: Path) -> None:
    """Le NIR proprement dit fait 13 caractères, la clé est souvent donnée à part : il restait en clair."""
    texte = "Mon numéro de sécurité sociale est 1 85 05 78 006 084, clé 36."
    importe(tmp_path, "client", [{"id": "c1", "suite": "s", "question": texte, "reference": "R"}])
    jeu = (tmp_path / "missions" / "acme" / "jeux" / "client" / "cases.jsonl").read_text(encoding="utf-8")
    assert "006 084" not in jeu and "[NIR-" in jeu


def test_tableau_de_bord_relit_la_liste_de_noms(projet_acme: Path, tmp_path: Path) -> None:
    """Un nom ajouté à noms.txt pendant que `serve` tourne sortait en clair jusqu'au redémarrage."""
    from fastapi.testclient import TestClient

    from evalab.api.app import create_app
    from evalab.config import EspaceMission, load_config
    from evalab.mission import charger_mission

    importe(tmp_path, "client", [{"id": "dupont-001", "suite": "s", "question": "Délai ?", "reference": "R"}])
    code, sortie = _invoque("--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge")
    assert code in (0, 1), sortie
    m = charger_mission("acme")
    activer_mission(EspaceMission(m.nom, m.db, m.cassettes, m.jeux, m.baselines, m.exports, m.langue))
    try:
        client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
        rid = client.get("/api/runs").json()[0]["id"]
        (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
        corps = client.get(f"/api/runs/{rid}/cases").text
    finally:
        activer_mission(None)
    assert "dupont" not in corps.lower()


# --- moitié B


def _store_rapport(
    tmp_path: Path, juge: str | None, notes: dict[str, tuple[float, str]], metric: Metric, statut: str = "ok"
) -> tuple[Store, str, list[Case]]:
    store = Store(tmp_path / "r.db")
    cas = [Case(id=i, suite="s", question="q", expected=Expected.ANSWER, metrics=[metric]) for i in notes]
    rid = store.create_run(
        label="a",
        provider="mock",
        model="cible",
        prompt_id="p",
        prompt_version="v",
        dataset="d",
        dataset_hash="h",
        judge=juge,
        git_sha=None,
        config={},
    )
    for c in cas:
        store.save_result(rid, c.id, statut, "r", None)
        if c.id in notes and notes[c.id][1]:
            store.save_score(rid, c.id, metric.value, notes[c.id][0], notes[c.id][1], "")
    store.finish_run(rid)
    return store, rid, cas


def test_metrique_non_fiable_garde_les_echecs_prouves_sans_juge(tmp_path: Path) -> None:
    """Exactitude non fiable pour le juge : les échecs du contrôle exact disparaissaient aussi du livrable
    (« Aucun échec »), alors que le juge n'y est pour rien."""
    juge = "judge:mock:juge@judge-v3-x"
    etal = etalonnage.Etalonnage(
        juge, "a" * 64, "2026-12-18", {"accuracy": etalonnage.Groupe(30, 0.6, 0.3, 0)}
    )
    notes = {f"c{i}": (0.0 if i < 3 else 1.0, "exact") for i in range(10)}
    store, rid, cas = _store_rapport(tmp_path, juge, notes, Metric.ACCURACY)
    try:
        html = rapport_audit(store, rid, cas, genere_le="2026-12-18", etalonnage=etal)
    finally:
        store.close()
    assert ", 3 cas en échec" in html
    assert "Aucun échec" not in html


def test_compare_meme_instrument_des_deux_cotes(projet_acme: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A relue par des humains (texte exact « Paris »), B notée par la machine (« Paris. ») : compare annonçait
    un écart significatif sur des réponses identiques en substance."""
    cas = [
        {
            "id": f"c{i}",
            "suite": "s",
            "question": f"Capitale {i} ?",
            "expected": "answer",
            "reference": "Paris",
        }
        | {"metrics": ["accuracy"]}
        for i in range(10)
    ]
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )
    monkeypatch.setitem(testing.COMPORTEMENTS, "a", lambda r: "Paris")
    monkeypatch.setitem(testing.COMPORTEMENTS, "b", lambda r: "Paris.")
    ids = []
    for cible in ("mock:a", "mock:b"):
        code, sortie = _invoque("run", cible, "--prompt", "assistant-v1")
        assert code in (0, 1), sortie
        with sqlite3.connect(projet_acme / "data" / "evalab.db") as c:
            ids.append(c.execute("SELECT id FROM runs ORDER BY created_at DESC, rowid DESC").fetchone()[0])
    store = Store(projet_acme / "data" / "evalab.db")
    try:
        jeu = str((store.run(ids[0]) or {})["dataset"])
        for r in store.query("SELECT case_id, response, empreinte FROM results WHERE run_id=?", (ids[0],)):
            store.save_review(
                r["case_id"],
                r["response"],
                "accuracy",
                0.0,
                "relecteur",
                dataset=jeu,
                empreinte=r["empreinte"] or "",
            )
    finally:
        store.close()
    code, sortie = _invoque("compare", ids[0], ids[1])
    assert code == 0, sortie
    assert "+100" not in sortie and "+83" not in sortie, sortie


def test_cas_ignores_hors_des_cas_evalues(tmp_path: Path) -> None:
    """Cible texte sur des cas à image : « 12 cas évalués, 0 réponses obtenues, 0 cas en échec »."""
    store, rid, cas = _store_rapport(
        tmp_path, None, {f"c{i}": (0.0, "") for i in range(12)}, Metric.ACCURACY, "skipped"
    )
    try:
        html = rapport_audit(store, rid, cas, genere_le="2026-12-18")
    finally:
        store.close()
    assert "0 cas évalués" in html and "12 cas ignorés" in html


def test_taux_arrondi_ne_cache_pas_un_echec(tmp_path: Path) -> None:
    """1 hallucination sur 200 s'affichait « Hallucinations : 0 % » dans le résumé."""
    notes = {f"c{i}": (1.0 if i == 7 else 0.0, "exact") for i in range(200)}
    store, rid, cas = _store_rapport(tmp_path, None, notes, Metric.HALLUCINATION)
    try:
        html = rapport_audit(store, rid, cas, genere_le="2026-12-18")
    finally:
        store.close()
    resume = html.split('<section id="resume">')[1].split("</section>")[0]
    assert "< 1 %" in resume and ": 0 % (n = 200)" not in resume


def test_sans_juge_le_rapport_ne_dit_pas_que_le_juge_a_echoue(tmp_path: Path) -> None:
    store, rid, cas = _store_rapport(tmp_path, None, {f"c{i}": (0.0, "") for i in range(3)}, Metric.RELEVANCE)
    try:
        html = rapport_audit(store, rid, cas, genere_le="2026-12-18")
    finally:
        store.close()
    assert "il a échoué" not in html and "pas de juge" in html


def test_valeur_collectee_hors_delai_effacee_meme_citee(projet_acme: Path, tmp_path: Path) -> None:
    """Contrat, art. 7 (décision du 18/12/2026) : jeu importé au jour 0, contre-audit au jour 95, purge au jour
    100 d'une mission de 90 jours. Le jeu et l'adresse restaient (jeu « d'une campagne conservée », jeton encore
    cité) ; ils partent, la campagne récente reste, et un nouveau jeton ne reprend pas le rang effacé."""
    from datetime import UTC, datetime, timedelta

    from evalab.mission import charger_mission, purger_echues
    from evalab.pseudo import FICHIER_TABLE, Pseudonymiseur

    importe(
        tmp_path,
        "client",
        [{"id": "c1", "suite": "s", "question": "Écrire à paul@acme.fr", "reference": "R"}],
    )
    code, sortie = _invoque("--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge")
    assert code in (0, 1), sortie
    mission = charger_mission("acme", tmp_path / "missions")
    jour_100 = datetime.now(UTC) + timedelta(days=100)
    with sqlite3.connect(mission.db) as c:  # contre-audit au jour 95
        c.execute("UPDATE runs SET created_at = ?", ((jour_100 - timedelta(days=5)).isoformat(),))
    purger_echues(mission, jour_100)
    table = mission.dossier / FICHIER_TABLE
    assert "paul@acme.fr" not in (table.read_text(encoding="utf-8") if table.is_file() else "")
    assert not (mission.jeux / "client" / "cases.jsonl").exists()
    with sqlite3.connect(mission.db) as c:
        assert c.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
    assert Pseudonymiseur(table).texte("autre@acme.fr") != "[EMAIL-1]"
