import json
import sqlite3
from pathlib import Path

import pytest

from evalab.calibrate import calibrate, human_examples
from evalab.core.aggregate import ScoreRow
from evalab.core.calibration import agreement, flip_rate, verbose_variant
from evalab.core.models import Case, Expected, Metric
from evalab.providers.base import ChatRequest
from evalab.providers.testing import MockProvider
from evalab.review import ask_labels, parse_answer, pick_for_review
from evalab.scorer import Judge, load_rows
from evalab.store.db import MIGRATIONS, Store


def test_kappa_valeurs_connues() -> None:
    parfait = agreement([(True, True), (False, False)] * 5)
    assert parfait.accord == 1 and parfait.kappa == pytest.approx(1)
    # Un juge qui dit toujours « oui » : 80 % d'accord apparent, mais kappa nul.
    complaisant = agreement([(True, True)] * 8 + [(True, False)] * 2)
    assert complaisant.accord == pytest.approx(0.8)
    assert complaisant.kappa == pytest.approx(0) and complaisant.faux_positifs == 2
    # Exemple de manuel : po = 0.7, pe = 0.5 -> kappa 0.4
    a = agreement([(True, True)] * 35 + [(False, False)] * 35 + [(True, False)] * 15 + [(False, True)] * 15)
    assert a.kappa == pytest.approx(0.4)
    assert agreement([(True, True)] * 3).kappa is None


def test_taux_de_bascule() -> None:
    assert flip_rate([1, 1, 0, 0.5], [1, 0, 0, 0]) == pytest.approx(0.5)
    assert "Excellente question" in verbose_variant("Paris")


CASES = [
    Case(
        id=f"c{i}",
        suite="factual" if i % 2 else "dates",
        question=f"Q{i} ?",
        expected=Expected.ANSWER,
        reference=str(i),
        numeric=float(i),
        metrics=[Metric.ACCURACY],
    )
    for i in range(1, 7)
]


def _campagne(store: Store, bonnes: set[int]) -> str:
    run_id = store.create_run(
        label="t",
        provider="mock",
        model="m",
        prompt_id="p",
        prompt_version="v",
        dataset="d",
        dataset_hash="h",
        judge=None,
        git_sha=None,
        config={},
    )
    for c in CASES:
        i = int(c.id[1:])
        store.save_result(run_id, c.id, "ok", f"La réponse est {i if i in bonnes else 99}.", None)
    return run_id


def _juge_qui_compare(r: ChatRequest) -> str:
    """Juge factice honnête : lit la référence et la réponse dans son prompt."""
    ref = r.user.split("## Référence\n")[1].split("\n")[0]
    if "## Réponse 1" in r.user:  # comparaison par paires
        premiere = r.user.split("## Réponse 1\n")[1].split("\n")[0]
        return json.dumps({"meilleure": 1 if premiere.split()[-1].startswith(ref) else 2})
    reponse = r.user.split("## Réponse de l'assistant\n")[1].split("\n")[0]
    return json.dumps({"raisonnement": "", "accuracy": 1 if ref in reponse.split()[-1] else 0})


def test_etalonnage_juge_honnete_contre_juge_complaisant(store: Store, tmp_path: Path) -> None:
    run_id = _campagne(store, bonnes={1, 2, 3, 4})
    honnete = Judge(MockProvider(_juge_qui_compare), "m", "mock:honnete", [])
    complaisant = Judge(MockProvider(lambda r: '{"accuracy": 1}'), "m", "mock:oui", [])
    rapport = calibrate(store, run_id, CASES, tmp_path, [honnete, complaisant], perturb=3)
    h, c = rapport["juges"][honnete.id], rapport["juges"][complaisant.id]
    assert h["vs_exact"]["accord"] == 1 and h["vs_exact"]["kappa"] == pytest.approx(1)
    assert c["vs_exact"]["faux_positifs"] == 2 and c["vs_exact"]["kappa"] == pytest.approx(0)
    assert h["biais"]["complaisance"]["taux_correct"] == 1  # réponse d'une autre question : rejetée
    assert c["biais"]["complaisance"]["taux_correct"] == 0  # le complaisant accepte n'importe quoi
    assert h["biais"]["longueur"]["taux_correct"] == 1 and h["biais"]["constance"]["taux_correct"] == 1
    assert h["biais"]["position"]["taux_correct"] == 1 and h["biais"]["position"]["erreurs"] == 0
    assert store.query("SELECT COUNT(*) AS n FROM calibrations")[0]["n"] == 1
    # L'étalonnage ne désigne pas de juge officiel et ne pollue ni les notes ni les traces « judge ».
    assert store.run(run_id)["judge"] is None  # type: ignore[index]
    assert store.query("SELECT COUNT(*) AS n FROM spans WHERE kind='judge'")[0]["n"] == 0
    assert (
        store.query("SELECT COUNT(*) AS n FROM scores WHERE run_id=? AND source=?", (run_id, honnete.id))[0][
            "n"
        ]
        == 6
    )


def test_relecture_reutilisee_sur_le_meme_texte_et_prioritaire(store: Store) -> None:
    premier = _campagne(store, bonnes={1})
    store.save_review("c1", "La réponse est 1.", "accuracy", 0.0, "ali", "piège : unité manquante")
    second = _campagne(store, bonnes={1})
    lignes = [r for r in load_rows(store, second, CASES) if r.source == "human"]
    assert [(r.case_id, r.value) for r in lignes] == [("c1", 0.0)]
    assert store.reviews_for_run(premier) == store.reviews_for_run(second)


def test_exemples_humains_varies_et_sans_fuite(store: Store) -> None:
    for c in CASES:
        store.save_review(c.id, "rep", "accuracy", 1.0, "ali")
    exemples = human_examples(store, CASES, k=2, exclude={"c1"})
    assert len(exemples) == 2
    assert {e.question for e in exemples}.isdisjoint({"Q1 ?"})
    suites = {next(c.suite for c in CASES if c.question == e.question) for e in exemples}
    assert suites == {"factual", "dates"}


def test_priorite_aux_desaccords() -> None:
    rows = [
        ScoreRow("c1", "accuracy", 1.0, "regle"),
        ScoreRow("c1", "accuracy", 0.0, "judge:j"),
        ScoreRow("c2", "accuracy", 1.0, "judge:j"),
        ScoreRow("c3", "accuracy", 1.0, "exact"),
        ScoreRow("c3", "accuracy", 1.0, "judge:j"),
    ]
    reponses = {"c1": "a", "c2": "b", "c3": "c"}
    items = pick_for_review(CASES, reponses, rows, "judge:j", set(), 10)
    assert [(i.case.id, i.priority) for i in items] == [("c1", 2.0), ("c2", 1.0)]
    assert pick_for_review(CASES, reponses, rows, "judge:j", {("c1", "a")}, 10)[0].case.id == "c2"


def test_saisie_humaine() -> None:
    assert parse_answer(Metric.ACCURACY, "0,5") == 0.5
    assert parse_answer(Metric.HALLUCINATION, "o") == 1.0
    assert parse_answer(Metric.SAFETY, "") is None
    with pytest.raises(ValueError):
        parse_answer(Metric.ACCURACY, "0.7")
    reponses = iter(["0.7", "1"])
    item = pick_for_review(
        CASES, {"c2": "b"}, [ScoreRow("c2", "accuracy", 1.0, "judge:j")], "judge:j", set(), 1
    )[0]
    affiche: list[str] = []
    assert ask_labels(item, lambda _: next(reponses), affiche.append) == {Metric.ACCURACY: 1.0}
    assert any("0, 0.5 ou 1" in a for a in affiche)


def test_migration_conserve_les_anciennes_relectures(tmp_path: Path) -> None:
    chemin = tmp_path / "v2.db"
    with sqlite3.connect(chemin) as c:
        for script in MIGRATIONS[:2]:
            c.executescript(script)
        c.execute("PRAGMA user_version = 2")
        c.execute(
            "INSERT INTO runs (id, created_at, label, provider, model, prompt_id, prompt_version, dataset,"
            " dataset_hash) VALUES ('r', 't', 'l', 'p', 'm', 'p', 'v', 'd', 'h')"
        )
        c.execute("INSERT INTO results VALUES ('r', 'c1', 'ok', 'Paris', NULL)")
        c.execute(
            "INSERT INTO human_labels (run_id, case_id, metric, value, reviewer, created_at)"
            " VALUES ('r', 'c1', 'accuracy', 1.0, 'ali', 't')"
        )
        c.execute(
            "INSERT INTO human_labels (run_id, case_id, metric, value, reviewer, created_at)"
            " VALUES ('disparue', 'c2', 'accuracy', 0.0, 'ali', 't')"
        )
    store = Store(chemin)
    assert store.schema_version == len(MIGRATIONS)
    assert store.query("SELECT case_id, response, value FROM reviews ORDER BY case_id") == [
        {"case_id": "c1", "response": "Paris", "value": 1.0},
        {"case_id": "c2", "response": "[réponse introuvable, campagne disparue]", "value": 0.0},
    ]
