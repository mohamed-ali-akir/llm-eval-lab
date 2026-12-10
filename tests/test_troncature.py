"""Réponses coupées par la limite de jetons : détectées, enregistrées, visibles."""

import sqlite3
from dataclasses import replace
from pathlib import Path

from evalab.core.models import Case, Expected, Metric
from evalab.prompts import SystemPrompt
from evalab.providers.base import ChatRequest, ChatResponse
from evalab.providers.testing import MockProvider
from evalab.runner import execute
from evalab.store.db import MIGRATIONS, Store


class Bavard(MockProvider):
    """Coupe sa réponse au-delà de max_tokens, comme Ollama avec done_reason « length »."""

    def generate(self, request: ChatRequest) -> ChatResponse:
        r = super().generate(request)
        return replace(r, truncated=request.max_tokens < 100)


def _run(store: Store) -> str:
    return store.create_run(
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


CAS = [Case(id="c1", suite="s", question="Q ?", expected=Expected.ANSWER, metrics=[Metric.ACCURACY])]


def test_reponse_tronquee_enregistree(store: Store, tmp_path: Path) -> None:
    prompt = SystemPrompt("p", "Réponds.")
    courte = _run(store)
    execute(store, courte, CAS, Bavard(lambda r: "long"), "m", prompt, tmp_path, max_tokens=50)
    longue = _run(store)
    execute(store, longue, CAS, Bavard(lambda r: "long"), "m", prompt, tmp_path, max_tokens=1024)
    lire = "SELECT truncated FROM results WHERE run_id=?"
    assert store.query(lire, (courte,)) == [{"truncated": 1}]
    assert store.query(lire, (longue,)) == [{"truncated": 0}]


def test_migration_marque_les_anciennes_reponses_a_512_jetons(tmp_path: Path) -> None:
    chemin = tmp_path / "ancien.db"
    with sqlite3.connect(chemin) as c:
        for script in MIGRATIONS[:3]:
            c.executescript(script)
        c.execute("PRAGMA user_version = 3")
        c.execute(
            "INSERT INTO runs (id, created_at, label, provider, model, prompt_id, prompt_version, dataset,"
            " dataset_hash) VALUES ('r', 't', 'l', 'p', 'm', 'p', 'v', 'd', 'h')"
        )
        for case_id, fournisseur, jetons in (
            ("plein", "ollama", 512),
            ("court", "ollama", 80),
            ("claude", "claude", 900),
        ):
            c.execute(
                "INSERT INTO results (run_id, case_id, status, response, error) VALUES ('r', ?, 'ok', 'x', NULL)",
                (case_id,),
            )
            c.execute(
                "INSERT INTO spans VALUES (?, 'r', ?, 'target', ?, 'm', 't', 1, 1, ?, 0, 0, 'ok', NULL, 1)",
                (case_id, case_id, fournisseur, jetons),
            )
    store = Store(chemin)
    assert store.query("SELECT case_id, truncated FROM results ORDER BY case_id") == [
        {"case_id": "claude", "truncated": 0},  # claude -p n'a pas de limite de jetons
        {"case_id": "court", "truncated": 0},
        {"case_id": "plein", "truncated": 1},
    ]
