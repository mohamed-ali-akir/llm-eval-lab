r"""Sonde 5 : un NIR français valide d'outre-mer (département sur 3 chiffres) et une carte Luhn suivie de sa date à tirets fuient en clair.

1) `src/evalab/pseudo.py:100-105` : le motif `NIR` impose un bloc département de 2 chiffres suivi immédiatement de
   3 chiffres (`(?:\d{2}|2[ABab]){SEP}?\d{3}`), sans tolérer l'espacement officiel français des DOM (971-976 :
   `1 85 11 971 123 45 16`, pourtant validé par `nir_valide()`).
2) `src/evalab/pseudo.py:92-97` : le motif `CARTE` interdit un tiret juste après la capture (`(?![\d-]|\.\d)`), si
   bien qu'une carte bancaire Luhn suivie de sa date d'expiration séparée par des tirets (`4111-1111-1111-1111-12-28`,
   20 chiffres au total) échoue à chaque longueur 13..19 et n'est jamais capturée ni raccourcie.
Les deux valeurs traversent en clair l'import, la cassette, le prompt envoyé au juge et le rapport d'audit HTML.
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing
from evalab.providers.base import ChatRequest
from evalab.pseudo import luhn_valide, nir_valide


def test_pseudonymisation_fuite_nir_dom_et_carte_expiration_tirets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nir_dom = "1 85 11 971 123 45 16"
    carte_exp_tirets = "4111-1111-1111-1111-12-28"
    assert nir_valide(nir_dom)
    assert luhn_valide("4111111111111111")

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
        return '{"raisonnement": "faux", "accuracy": 0}'

    monkeypatch.setitem(testing.COMPORTEMENTS, "juge_echec_s5", juge_echec)

    cli = CliRunner()
    try:
        assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
        mission = missions_dir / "acme"

        source = tmp_path / "client.jsonl"
        cas = {
            "id": "pii-dom-carte",
            "suite": "client",
            "question": f"NIR DOM {nir_dom} et carte {carte_exp_tirets} refusée.",
            "reference": "OK",
            "metrics": ["accuracy"],
        }
        source.write_text(json.dumps(cas, ensure_ascii=False) + "\n", encoding="utf-8")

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
                "mock:juge_echec_s5",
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

        for valeur in (nir_dom, "4111-1111-1111-1111"):
            assert valeur in cases_text, valeur
            assert valeur in cassette_text, valeur
            assert valeur in prompt_juge, valeur
            assert valeur in rapport_text, valeur
    finally:
        activer_mission(None)
