"""Sonde 1 : `--max-cost` ne se déclenche jamais sur le fournisseur `http:` (chatbot du client) malgré un tarif configuré.

`docs/mission/protocole.md:57-69` indique de déclarer `[tarifs."http:acme"]` dans `evalab.toml` puis de lancer
`evalab --mission acme run http:acme ... --max-cost 20`. `src/evalab/cli.py:286-297` accepte ce tarif sans erreur
(et `--dry-run` annonce bien un coût élevé), mais `HttpProvider._attempt` (`src/evalab/providers/http_client.py:238`)
renvoie toujours `ChatResponse(text=...)` avec `input_tokens=0`, `output_tokens=0`, `cost_usd=0.0`. Dans
`src/evalab/estimation.py:121-133`, `depense()` reste donc collée à `0.0 $` et le plafond `--max-cost 0.01` ne
s'applique jamais : tous les cas sont joués et la campagne se termine en code 0 (`done`).
"""

import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from evalab import estimation
from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.providers import factory, testing
from evalab.providers.http_client import HttpProvider
from evalab.providers.retry import RetryPolicy
from evalab.store.db import Store


def test_max_cost_inoperant_sur_http_provider_malgre_tarif_configure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    projet = tmp_path / "projet"
    (projet / "datasets" / "v1").mkdir(parents=True)
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        '{"id":"v1-1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"Paris"}\n',
        encoding="utf-8",
    )
    (projet / "prompts").mkdir()
    (projet / "prompts" / "assistant-v1.md").write_text("Réponds brièvement.", encoding="utf-8")
    # Tarif prohibitif (1 $ par jeton) sur le chatbot HTTP du client, exactement comme dans docs/mission/protocole.md.
    (projet / "evalab.toml").write_text(
        'db = "data/evalab.db"\n'
        'dataset = "datasets/v1"\n'
        'prompts = "prompts"\n'
        'cassettes = "cassettes"\n'
        '[tarifs."http:acme"]\n'
        "entree = 1000000\n"
        "sortie = 1000000\n",
        encoding="utf-8",
    )
    missions_dir = tmp_path / "missions"
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(missions_dir))
    activer_mission(None)

    appels = 0

    def serveur(_: httpx.Request) -> httpx.Response:
        nonlocal appels
        appels += 1
        return httpx.Response(200, json={"reponse": "Paris. " * 20})

    monkeypatch.setattr(
        factory,
        "HttpProvider",
        lambda cible: HttpProvider(
            cible,
            transport=httpx.MockTransport(serveur),
            retry=RetryPolicy(retries=0, sleep=lambda _: None),
        ),
    )
    monkeypatch.setitem(
        testing.COMPORTEMENTS, "juge_gratuit_s1", lambda r: '{"raisonnement": "ok", "accuracy": 1}'
    )

    cli = CliRunner()
    try:
        assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
        mission = missions_dir / "acme"
        (mission / "cibles-http.toml").write_text(
            "[http.acme]\n"
            'url = "https://chatbot.client.example/api/chat"\n'
            'corps = \'{"message": "{{question}}"}\'\n'
            'chemin = "reponse"\n',
            encoding="utf-8",
        )
        jeu = mission / "jeux" / "client"
        jeu.mkdir(parents=True)
        cas = [
            {
                "id": f"c{i}",
                "suite": "client",
                "question": f"Explique en détail la politique de garantie et de retour numéro {i} ?",
                "expected": "answer",
                "metrics": ["accuracy"],
                "reference": "Paris",
            }
            for i in range(6)
        ]
        (jeu / "cases.jsonl").write_text(
            "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cas), encoding="utf-8"
        )

        # --dry-run reconnaît bien le tarif de http:acme et chiffre un coût important (pas « tarif inconnu »).
        res_dry = cli.invoke(
            app,
            [
                "--mission",
                "acme",
                "run",
                "http:acme",
                "-d",
                "client",
                "-j",
                "mock:juge_gratuit_s1",
                "--dry-run",
            ],
        )
        assert res_dry.exit_code == 0, res_dry.output
        ligne_http = next(x for x in res_dry.output.splitlines() if "http:acme" in x)
        assert "tarif inconnu" not in ligne_http and "$0.0000" not in ligne_http, ligne_http

        # Lancement réel avec plafond à 0,01 $ : le plafond est ignoré, tous les 6 cas sont joués.
        res_run = cli.invoke(
            app,
            [
                "--mission",
                "acme",
                "run",
                "http:acme",
                "-d",
                "client",
                "-j",
                "mock:juge_gratuit_s1",
                "--max-cost",
                "0.01",
                "-c",
                "1",
            ],
        )
        store = Store(mission / "evalab.db")
        try:
            (run_row,) = store.query("SELECT id, status FROM runs")
            dep = estimation.depense(store, run_row["id"], load_config(projet).raw)
        finally:
            store.close()

        assert res_run.exit_code == 0
        assert "ARRÊT" not in res_run.output
        assert appels == 6
        assert run_row["status"] == "done"
        assert dep == 0.0
    finally:
        activer_mission(None)
