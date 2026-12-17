"""Effets de bord du correctif du tour 5, trouvés par la relecture neuve du diff seul, gelés après correction."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.audit_report import rapport_audit
from evalab.cli import app
from evalab.config import Config, activer_mission
from evalab.core.models import Case, Expected, Metric
from evalab.store.db import Store

CAS = [
    {
        "id": f"f{i}",
        "suite": "factual",
        "question": f"Capitale {i} ?",
        "expected": "answer",
        "metrics": ["accuracy"],
        "reference": "Paris",
    }
    for i in range(3)
] + [
    {
        "id": "d1",
        "suite": "dates",
        "question": "Année ?",
        "expected": "answer",
        "metrics": ["accuracy"],
        "reference": "2020",
    }
]


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "datasets" / "v1").mkdir(parents=True)
    (tmp_path / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in CAS), encoding="utf-8"
    )
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "assistant-v1.md").write_text("Réponds en une phrase.", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for cle in ("OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(cle, raising=False)
    activer_mission(None)
    yield tmp_path
    activer_mission(None)


def _cases() -> list[Case]:
    return [
        Case(
            id=f"c{i}",
            suite="factual",
            question=f"Q{i} ?",
            expected=Expected.ANSWER,
            reference="Paris",
            metrics=[Metric.ACCURACY],
        )
        for i in range(3)
    ]


def _run(store: Store, cas: list[Case], erreur: set[str] = frozenset()) -> str:  # type: ignore[assignment]
    rid = store.create_run(
        label="a",
        provider="http",
        model="m",
        prompt_id="p",
        prompt_version="v",
        dataset="client",
        dataset_hash="h",
        judge="judge:x",
        git_sha="d",
        config={"per_suite": 2},
    )
    for c in cas:
        if c.id in erreur:
            store.save_result(rid, c.id, "error", None, "timeout")
            continue
        store.save_result(rid, c.id, "ok", "Paris.", None)
        store.save_score(rid, c.id, "accuracy", 1.0, "judge:x", "")
    store.finish_run(rid)
    return rid


def test_A_bandeau_inachevee_sur_campagne_per_suite_terminee(tmp_path: Path) -> None:
    """Campagne terminée sur un sous-ensemble (--suite/--per-suite) : le rapport la dit « inachevée »."""
    store = Store(tmp_path / "e.db")
    tous = _cases()
    rid = _run(store, tous[:2])  # per_suite=2 : 2 cas tirés sur 3, campagne « done »
    html = rapport_audit(store, rid, tous, genere_le="2026-12-17", commit_outil="x")
    store.close()
    assert "Campagne inachevée" not in html, "faux bandeau sur une campagne complète"


def test_B_bandeau_inachevee_sur_campagne_avec_erreur_cible(tmp_path: Path) -> None:
    """Campagne terminée dont un cas est en erreur de la cible (hors des taux, cas normal) : bandeau."""
    store = Store(tmp_path / "e.db")
    tous = _cases()
    rid = _run(store, tous, erreur={"c2"})
    html = rapport_audit(store, rid, tous, genere_le="2026-12-17", commit_outil="x")
    store.close()
    assert "Campagne inachevée" not in html, "faux bandeau : campagne done, 1 erreur de cible"


def test_C_score_ne_rend_pas_le_statut_done(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Notation arrêtée (--max-cost) : le message dit « evalab score … --judge » ; après, audit-report
    refuse toujours (statut resté interrupted)."""
    from evalab.providers import testing

    monkeypatch.setitem(testing.COMPORTEMENTS, "juge", lambda r: '{"raisonnement": "ok", "accuracy": 1}')
    cli = CliRunner()
    res = cli.invoke(app, ["run", "mock:echo", "--judge", "mock:juge", "-c", "1"])
    assert res.exit_code in (0, 1), res.output
    store = Store(projet / "data" / "evalab.db")
    rid = store.query("SELECT id FROM runs")[0]["id"]
    store.finish_run(rid, "interrupted")  # état laissé par l'arrêt pendant la notation (cli.py:433)
    store.close()
    res = cli.invoke(app, ["score", rid, "--judge", "mock:juge", "--max-errors", "1"])
    assert res.exit_code == 0, res.output
    store = Store(projet / "data" / "evalab.db")
    statut = store.run(rid)["status"]
    store.close()
    res = cli.invoke(app, ["audit-report", rid, "--out", str(projet / "r.html")])
    assert res.exit_code == 0, f"statut={statut} code={res.exit_code}\n{res.output}"


def test_D_ids_jeu_projet_en_mission_bougent_quand_noms_grandit(tmp_path: Path) -> None:
    """Jeu du projet lu en mission : ses identifiants sont désormais pseudonymisés à chaque lecture ; un nom
    ajouté à noms.txt change l'identifiant, et les réponses en base ne correspondent plus."""
    jeu = tmp_path / "datasets" / "v1"
    jeu.mkdir(parents=True)
    (jeu / "cases.jsonl").write_text(
        json.dumps(
            {
                "id": "suivi-martin",
                "suite": "factual",
                "question": "Q ?",
                "expected": "answer",
                "metrics": ["accuracy"],
                "reference": "R",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    mission = tmp_path / "missions" / "acme"
    (mission / "jeux").mkdir(parents=True)
    (mission / "noms.txt").write_text("", encoding="utf-8")
    cfg = Config(
        root=tmp_path,
        db=mission / "e.db",
        dataset=jeu,
        prompts=tmp_path / "prompts",
        cassettes=mission / "cassettes",
        mission="acme",
        jeux=mission / "jeux",
    )
    avant = cfg.charger_jeu(jeu)[0].id
    (mission / "noms.txt").write_text("Martin\n", encoding="utf-8")
    apres = cfg.charger_jeu(jeu)[0].id
    print("avant", avant, "après", apres)
    assert avant == apres, f"identifiant changé : {avant} -> {apres}"
