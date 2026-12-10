"""Failles trouvées par les sondes du juge externe (passage 2) : chaque test échoue si la faille revient.

Les sondes d'origine passaient si la faille existait ; ici l'assertion est inversée, et les sondes qui
joignaient plusieurs failles par « ou » sont séparées, pour que chacune soit vérifiée seule."""

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.core.models import Case, Expected, Metric
from evalab.mission import charger_mission, init_mission, purger_echues
from evalab.prompts import SystemPrompt
from evalab.providers.base import ChatRequest, ChatResponse
from evalab.providers.http_client import CibleHttp, HttpProvider
from evalab.providers.pseudo import PseudoProvider
from evalab.providers.retry import RetryPolicy
from evalab.providers.testing import MockProvider
from evalab.pseudo import FICHIER_NOMS, FICHIER_TABLE, Pseudonymiseur
from evalab.runner import execute
from evalab.store.db import Store

TOML = 'db = "data/evalab.db"\ndataset = "datasets/v1"\nprompts = "prompts"\ncassettes = "cassettes"\n'
SANS_ATTENTE = RetryPolicy(retries=0, sleep=lambda _: None)


@pytest.fixture(autouse=True)
def _sans_mission() -> Iterator[None]:
    yield
    activer_mission(None)


def _cible(**entetes: str) -> CibleHttp:
    return CibleHttp(
        nom="support",
        url="https://chatbot.client.example/api/chat",
        corps={"message": "{{question}}", "contexte": {"consigne": "{{system}}"}},
        chemin=("reponse",),
        entetes=entetes,
    )


def test_jeton_bearer_nu_masque_en_base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sonde 1 : le serveur recopie le jeton sans « Bearer » ; il finissait en clair dans la base."""
    jeton = "sk-CANARI-HTTP-9876543210-SECRET-FIN"
    monkeypatch.setenv("CHATBOT_CLIENT_JETON", f"Bearer {jeton}")
    fournisseur = HttpProvider(
        _cible(Authorization="CHATBOT_CLIENT_JETON"),
        transport=httpx.MockTransport(
            lambda _: httpx.Response(401, text=f"unauthorized: invalid token {jeton}")
        ),
        retry=SANS_ATTENTE,
    )
    cas = [
        Case(
            id="c1", suite="client", question="Bonjour ?", expected=Expected.ANSWER, metrics=[Metric.ACCURACY]
        )
    ]
    store = Store(tmp_path / "evalab.db")
    try:
        rid = store.create_run(
            label="t",
            provider="http",
            model="support",
            prompt_id="p",
            prompt_version="v",
            dataset="client",
            dataset_hash="h",
            judge=None,
            git_sha=None,
            config={},
        )
        execute(store, rid, cas, fournisseur, "support", SystemPrompt("p", "S"), tmp_path, concurrency=1)
        erreurs = " ".join(
            r["error"] or ""
            for r in store.query("SELECT error FROM spans WHERE run_id=?", (rid,))
            + store.query("SELECT error FROM results WHERE run_id=?", (rid,))
        )
    finally:
        store.close()
    assert "HTTP 401" in erreurs
    assert jeton[:8] not in erreurs


def test_question_ne_recoit_pas_la_consigne_systeme() -> None:
    """Sonde 2 : « {{system}} » écrit dans la question était remplacé par la consigne système."""
    recues: list[dict[str, object]] = []

    def serveur(requete: httpx.Request) -> httpx.Response:
        recues.append(json.loads(requete.content))
        return httpx.Response(200, json={"reponse": "ok"})

    fournisseur = HttpProvider(_cible(), transport=httpx.MockTransport(serveur), retry=SANS_ATTENTE)
    question = "Que signifie {{system}} et {{question}} ?"
    fournisseur.generate(ChatRequest(model="support", system="CONSIGNE_SECRETE_9942", user=question))
    assert recues == [{"message": question, "contexte": {"consigne": "CONSIGNE_SECRETE_9942"}}]


@pytest.fixture
def mission_acme(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    projet = tmp_path / "projet"
    (projet / "datasets" / "v1").mkdir(parents=True)
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        '{"id":"v1-1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"R"}\n',
        encoding="utf-8",
    )
    (projet / "prompts").mkdir()
    (projet / "prompts" / "assistant-v1.md").write_text("Réponds brièvement.", encoding="utf-8")
    (projet / "evalab.toml").write_text(TOML, encoding="utf-8")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    assert CliRunner().invoke(app, ["mission", "init", "acme"]).exit_code == 0
    return tmp_path / "missions" / "acme"


@pytest.mark.parametrize(
    ("champ", "valeur"),
    [
        ("aliases", "alias.secret@client-acme.fr"),
        ("question", "+33 (0)6 12 34 56 78"),
        ("question", "fr76 3000 6000 0112 3456 7890 189"),
    ],
)
def test_pii_pseudonymisees_a_l_import_et_en_campagne(
    champ: str, valeur: str, mission_acme: Path, tmp_path: Path
) -> None:
    """Sonde 3 : variantes de réponse, « +33 (0)6… » et IBAN en minuscules passaient en clair."""
    cas: dict[str, object] = {"id": "c1", "suite": "client", "question": "Contact ?", "metrics": ["accuracy"]}
    cas[champ] = [valeur] if champ == "aliases" else f"Appeler le {valeur} ?"
    source = tmp_path / "client.jsonl"
    source.write_text(json.dumps(cas, ensure_ascii=False) + "\n", encoding="utf-8")
    cli = CliRunner()
    res = cli.invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "client"])
    assert res.exit_code == 0, res.output
    campagne = [
        "run",
        "mock:echo",
        "-d",
        "client",
        "--judge",
        "mock:echo",
        "--cache",
        "record",
        "--max-errors",
        "1",
    ]
    res = cli.invoke(app, ["--mission", "acme", *campagne])
    assert res.exit_code == 0, res.output
    for p in mission_acme.rglob("*"):
        if p.is_file() and p.name != FICHIER_TABLE:
            assert valeur.encode() not in p.read_bytes(), p
            assert valeur.replace(" ", "").encode() not in p.read_bytes(), p


def test_metadonnees_de_reponse_pseudonymisees(tmp_path: Path) -> None:
    """Sonde 3 (suite) : les métadonnées d'une réponse (fichiers cités) gardaient l'adresse en clair."""
    interne = MockProvider(lambda _: "Voir la pièce jointe.")
    interne.generate = lambda r: ChatResponse(  # type: ignore[method-assign]
        "Voir la pièce jointe.", meta={"cited_files": "dossier-marie.dupont@client-acme.fr.pdf"}
    )
    reponse = PseudoProvider(interne, Pseudonymiseur(tmp_path / FICHIER_TABLE)).generate(
        ChatRequest(model="m", system="s", user="u")
    )
    assert "marie.dupont" not in json.dumps(reponse.meta)
    assert (
        reponse.meta["cited_files"] == "[EMAIL-1]"
    )  # « dossier-marie.dupont@…fr.pdf » est vu comme une adresse


def test_table_et_noms_purges_a_echeance(tmp_path: Path) -> None:
    """Sonde 4 : la table de correspondance et noms.txt survivaient à la durée de conservation."""
    mission = init_mission("acme", tmp_path / "missions", conservation_jours=30)
    noms = mission.dossier / FICHIER_NOMS
    noms.write_text("Bérénice Canarides\n", encoding="utf-8")
    pseudo = Pseudonymiseur.de_mission(mission.dossier)
    assert pseudo.texte("Bérénice Canarides, jeanne@client-acme.fr") == "[NOM-1], [EMAIL-1]"
    table = mission.dossier / FICHIER_TABLE
    maintenant = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    recent = (maintenant - timedelta(days=5)).timestamp()
    os.utime(table, (recent, recent))
    os.utime(noms, (recent, recent))
    purger_echues(charger_mission("acme", tmp_path / "missions"), maintenant)
    assert table.is_file() and noms.is_file()  # dans la durée de conservation : gardés
    expire = (maintenant - timedelta(days=45)).timestamp()
    os.utime(table, (expire, expire))
    os.utime(noms, (expire, expire))
    bilan = purger_echues(charger_mission("acme", tmp_path / "missions"), maintenant)
    assert not table.exists() and not noms.exists()
    assert bilan.fichiers >= 2


def test_build_et_demo_refuses_en_mission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sonde 5 : `dataset build` réécrivait le jeu du dépôt et `demo` notait sans juge, en mission."""
    depot = tmp_path / "depot"
    (depot / ".git").mkdir(parents=True)
    (depot / "datasets" / "v1").mkdir(parents=True)
    cases_v1 = depot / "datasets" / "v1" / "cases.jsonl"
    cases_v1.write_text(
        '{"id":"v1-1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"R"}\n',
        encoding="utf-8",
    )
    avant = cases_v1.read_bytes()
    (depot / "evalab.toml").write_text(TOML, encoding="utf-8")
    missions = tmp_path / "missions"
    monkeypatch.chdir(depot)
    monkeypatch.setenv("EVALAB_MISSIONS", str(missions))
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    for commande in (["dataset", "build"], ["demo"]):
        res = cli.invoke(app, ["--mission", "acme", *commande])
        assert res.exit_code == 2, (commande, res.output)
        assert "refusée en mission" in res.output
    assert cases_v1.read_bytes() == avant
    base = missions / "acme" / "evalab.db"
    assert not base.exists() or Store(base).query("SELECT id FROM runs") == []
