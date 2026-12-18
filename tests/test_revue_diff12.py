"""Effets de bord du douzième tour, trouvés par la relecture neuve du diff et gelés : une répétition sans note
ne sort plus un cas de l'analyse (un cas instable entre répétitions notées le reste ; sans juge, les cas joués
restent analysés) ; le détail d'un cas montre la même question (tour noté) que la liste."""

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.providers import testing
from evalab.providers.base import ChatRequest


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace : {res.exception!r}"
    return res.exit_code, res.output


def _cas(i: int, **extra: object) -> dict[str, object]:
    return {
        "id": f"c{i}",
        "suite": "factual",
        "question": f"Capitale numéro {i} ?",
        "expected": "answer",
        "metrics": ["accuracy"],
        "reference": "Paris",
    } | extra


def _ecrire_jeu(projet: Path, cas: list[dict[str, object]]) -> None:
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cas), encoding="utf-8"
    )


def _runs(projet: Path) -> list[str]:
    with sqlite3.connect(projet / "data" / "evalab.db") as c:
        return [r[0] for r in c.execute("SELECT id FROM runs ORDER BY created_at, rowid")]


# --- repetitions.analyser : un cas instable entre deux répétitions notées disparaît de l'analyse


def test_cas_instable_entre_repetitions_notees_reste_instable(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """3 répétitions ; c2 noté 0 puis 1 (répétitions 2 et 3), la répétition 1 sans note pour c2 (juge en
    panne). Le cas est instable : il doit rester listé et exclu des conclusions. Sur la branche, il n'a plus
    3 signatures, sort de `analyser` et compte comme un cas ferme dans le rapport."""
    _ecrire_jeu(projet_acme, [_cas(1), _cas(2)])
    compte: dict[str, int] = {}

    def repondre(r: ChatRequest) -> str:
        compte[r.user] = compte.get(r.user, 0) + 1
        return "Lyon." if "numéro 2 " in r.user and compte[r.user] == 2 else "Paris."

    monkeypatch.setitem(testing.COMPORTEMENTS, "hasard", repondre)
    code, sortie = _invoque("run", "mock:hasard", "--repeat", "3", "-c", "1")
    assert code == 0, sortie
    assert "c2  accord" in sortie  # instable avant la panne simulée
    premiere, _, troisieme = _runs(projet_acme)
    with sqlite3.connect(projet_acme / "data" / "evalab.db") as c:
        c.execute("DELETE FROM scores WHERE run_id=? AND case_id='c2'", (premiere,))
    code, sortie = _invoque("report", troisieme)
    assert code == 0, sortie
    assert "c2  accord" in sortie, sortie


def test_repetitions_sans_juge_ne_disent_pas_aucun_cas_joue(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cas notés seulement par un juge (pertinence), campagne sans juge : toutes les répétitions ont répondu.
    Sur la branche, le bilan affirme « aucun cas joué dans toutes les répétitions »."""
    _ecrire_jeu(projet_acme, [_cas(1, metrics=["relevance"]), _cas(2, metrics=["relevance"])])
    monkeypatch.setitem(testing.COMPORTEMENTS, "a", lambda r: "Paris.")
    code, sortie = _invoque("run", "mock:a", "--repeat", "2", "-c", "1")
    assert code in (0, 1), sortie
    assert "aucun cas joué dans toutes les répétitions" not in sortie, sortie


# --- question_notee : liste et détail du tableau de bord divergent


def test_detail_montre_la_meme_question_que_la_liste(projet_acme: Path) -> None:
    """`tours_notes: [2]` : la liste montre le tour 2 (question_notee), le détail (page cas, relecture web)
    montre encore `case.question` = tour 3, sans `question_notee` dans la réponse."""
    from evalab.api.app import create_app

    cas = {
        "id": "c1",
        "suite": "s",
        "turns": ["Bonjour", "Délai de remboursement ?", "Merci, bonne journée."],
        "question": "Merci, bonne journée.",
        "tours_notes": [2],
        "expected": "answer",
        "reference": "R",
        "metrics": ["accuracy"],
    }
    _ecrire_jeu(projet_acme, [cas])
    assert _invoque("run", "mock:echo", "--prompt", "assistant-v1")[0] in (0, 1)
    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    liste = client.get("/api/runs/last/cases").json()[0]["question"]
    detail = client.get("/api/runs/last/cases/c1").json()["case"]
    assert liste == detail.get("question_notee", detail["question"]), (liste, detail["question"])
