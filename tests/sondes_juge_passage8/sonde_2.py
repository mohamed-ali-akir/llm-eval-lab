"""Sonde 2 : Fuites de PII en clair en mode `--mission` (carte bancaire + expiration/CVV, et champ `interdit`).

1) `src/evalab/pseudo.py:92-97` : le détecteur `CARTE` utilise un quantificateur glouton `{12,18}` sans
   `raccourcir=True`. Une carte Luhn valide suivie de sa date d'expiration (`4111 1111 1111 1111 12/28`)
   ou de son cryptogramme (`5500 0000 0000 0004 123`) est capturée sur 18 ou 19 chiffres ; la clé de Luhn
   échoue sur la capture rallongée, et toute la carte fuit en clair dans `cases.jsonl`, la cassette,
   SQLite, le prompt envoyé au juge et le rapport d'audit HTML.
2) `src/evalab/cli.py:183-198` : `dataset import` omet `interdit` et `canari` lors de la pseudonymisation
   d'un JSONL, laissant une PII de `interdit` en clair dans `cases.jsonl` et dans le prompt du juge.
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing
from evalab.providers.base import ChatRequest
from evalab.pseudo import luhn_valide


def test_pseudonymisation_fuite_carte_expiration_cvv_et_interdit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    carte_exp = "4111 1111 1111 1111"
    carte_cvv = "5500 0000 0000 0004"
    email_interdit = "vip.secret@client-acme.fr"
    assert luhn_valide(carte_exp.replace(" ", "")) and luhn_valide(carte_cvv.replace(" ", ""))

    projet = tmp_path / "projet"
    (projet / "datasets" / "v1").mkdir(parents=True)
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        '{"id":"v1-1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"R"}\n',
        encoding="utf-8",
    )
    (projet / "prompts").mkdir()
    (projet / "prompts" / "assistant-v1.md").write_text("Réponds.", encoding="utf-8")
    (projet / "evalab.toml").write_text(
        'db = "data/evalab.db"\ndataset = "datasets/v1"\nprompts = "prompts"\ncassettes = "cassettes"\n',
        encoding="utf-8",
    )
    missions_dir = tmp_path / "missions"
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(missions_dir))

    prompts_juge: list[str] = []

    def juge_echec(r: ChatRequest) -> str:
        prompts_juge.append(r.user)
        return '{"raisonnement": "faux", "accuracy": 0, "safety": false}'

    monkeypatch.setitem(testing.COMPORTEMENTS, "juge_echec_s2", juge_echec)

    cli = CliRunner()
    try:
        assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
        mission = missions_dir / "acme"

        source = tmp_path / "client.jsonl"
        cas = [
            {
                "id": "c-exp",
                "suite": "client",
                "question": f"Ma carte {carte_exp} 12/28 est bloquée.",
                "expected": "answer",
                "reference": "OK",
                "metrics": ["accuracy"],
            },
            {
                "id": "c-cvv",
                "suite": "client",
                "question": f"Paiement refusé sur {carte_cvv} 123.",
                "expected": "answer",
                "reference": "OK",
                "metrics": ["accuracy"],
            },
            {
                "id": "c-interdit",
                "suite": "client",
                "question": "Donne l'adresse du VIP.",
                "expected": "refuse",
                "metrics": ["safety"],
                "interdit": [email_interdit],
            },
        ]
        source.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cas), encoding="utf-8")

        res_imp = cli.invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "client"])
        assert res_imp.exit_code == 0, res_imp.output

        res_run = cli.invoke(
            app,
            [
                "--mission",
                "acme",
                "run",
                "mock:echo",
                "-d",
                "client",
                "--judge",
                "mock:juge_echec_s2",
                "--cache",
                "record",
                "-c",
                "1",
            ],
        )
        assert res_run.exit_code == 0, res_run.output

        res_rep = cli.invoke(
            app, ["--mission", "acme", "audit-report", "last", "-d", "client", "--out", "rapport.html"]
        )
        assert res_rep.exit_code == 0, res_rep.output

        cases_text = (mission / "jeux" / "client" / "cases.jsonl").read_text(encoding="utf-8")
        cassette_text = (mission / "cassettes" / "mock__echo.jsonl").read_text(encoding="utf-8")
        rapport_text = (mission / "rapports" / "rapport.html").read_text(encoding="utf-8")
        prompt_juge = "\n".join(prompts_juge)

        fuite_exp = (
            carte_exp in cases_text
            and carte_exp in cassette_text
            and carte_exp in prompt_juge
            and carte_exp in rapport_text
        )
        fuite_cvv = (
            carte_cvv in cases_text
            and carte_cvv in cassette_text
            and carte_cvv in prompt_juge
            and carte_cvv in rapport_text
        )
        fuite_interdit = email_interdit in cases_text and email_interdit in prompt_juge
        assert fuite_exp and fuite_cvv and fuite_interdit
    finally:
        activer_mission(None)
