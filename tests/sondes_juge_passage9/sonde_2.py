"""Sonde 2 : `evalab resume <run_id>` après un arrêt sur quota du juge (code 3) termine la campagne sans noter les cas restants.

Lorsque le juge atteint son quota (`QuotaEpuise`), `src/evalab/cli.py:605-612` marque la campagne `interrupted`,
rend le code 3 et affiche : « puis evalab resume <run_id>. » (`README.md:146` : « `evalab resume <campagne>`
relance la notation et termine la campagne. »). Or `resume()` (`src/evalab/cli.py:454-522`) ne relit pas le juge
enregistré dans `runs.judge` quand `--judge` n'est pas repassé : elle voit tous les résultats cible présents,
passe le statut à `done`, appelle `_score(..., judge=None)` (0 appel juge) et rend le code 0, laissant la
majorité des cas sans aucune note alors que `runs.judge` reste renseigné.
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing
from evalab.providers.base import ChatRequest, ChatResponse
from evalab.providers.retry import QuotaEpuise
from evalab.providers.testing import MockProvider
from evalab.store.db import Store


def test_resume_apres_quota_juge_abandonne_le_juge_et_marque_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    projet = tmp_path / "projet"
    (projet / "datasets" / "v1").mkdir(parents=True)
    cas = [
        {
            "id": f"c{i:02d}",
            "suite": "charge",
            "question": f"Question ouverte numéro {i} ?",
            "expected": "answer",
            "metrics": ["relevance"],
        }
        for i in range(10)
    ]
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cas), encoding="utf-8"
    )
    (projet / "prompts").mkdir()
    (projet / "prompts" / "assistant-v1.md").write_text("Réponds.", encoding="utf-8")
    (projet / "evalab.toml").write_text(
        'db = "data/evalab.db"\ndataset = "datasets/v1"\nprompts = "prompts"\ncassettes = "cassettes"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(projet)
    activer_mission(None)

    quota_restant = [2]
    appels_juge = [0]

    class JugeQuotaS2(MockProvider):
        def __init__(self) -> None:
            super().__init__(lambda _: '{"raisonnement": "pertinent", "relevance": 1}')

        def generate(self, request: ChatRequest) -> ChatResponse:
            appels_juge[0] += 1
            if quota_restant[0] <= 0:
                raise QuotaEpuise("quota juge épuisé (HTTP 429 simulé)")
            quota_restant[0] -= 1
            return super().generate(request)

    monkeypatch.setitem(testing.SIMULES, "juge_quota_s2", JugeQuotaS2)

    cli = CliRunner()
    try:
        res_run = cli.invoke(app, ["run", "mock:echo", "--judge", "mock:juge_quota_s2", "-c", "1"])
        assert res_run.exit_code == 3, res_run.output

        store = Store(projet / "data" / "evalab.db")
        try:
            (run_avant,) = store.query("SELECT id, status, judge FROM runs")
            run_id = str(run_avant["id"])
            nb_scores_avant = store.query("SELECT COUNT(*) AS n FROM scores WHERE run_id=?", (run_id,))[0][
                "n"
            ]
        finally:
            store.close()

        assert run_avant["status"] == "interrupted"
        assert run_avant["judge"] and run_avant["judge"].startswith("judge:mock:juge_quota_s2@")
        assert f"evalab resume {run_id}" in res_run.output
        assert nb_scores_avant == 2

        # Le quota est rétabli ; l'opérateur exécute exactement la commande indiquée par la CLI et le README.
        quota_restant[0] = 100
        appels_juge[0] = 0
        res_resume = cli.invoke(app, ["resume", run_id, "-c", "1"])

        store2 = Store(projet / "data" / "evalab.db")
        try:
            run_apres = store2.run(run_id) or {}
            nb_scores_apres = store2.query("SELECT COUNT(*) AS n FROM scores WHERE run_id=?", (run_id,))[0][
                "n"
            ]
        finally:
            store2.close()

        # FAILLE : la reprise rend code 0 et marque la campagne « done » sans rappeler le juge (8/10 cas perdus).
        assert res_resume.exit_code == 0, res_resume.output
        assert run_apres["status"] == "done"
        assert run_apres["judge"] == run_avant["judge"]
        assert appels_juge[0] == 0
        assert nb_scores_apres == 2
    finally:
        activer_mission(None)
