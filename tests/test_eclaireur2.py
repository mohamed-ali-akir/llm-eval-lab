"""Défauts trouvés par le deuxième éclaireur neuf (méthode des portes), gelés après correction."""

import json
import os
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.mission import init_mission, purger_echues
from evalab.providers import testing
from evalab.providers.base import ChatRequest, ChatResponse
from evalab.providers.cache import CachedProvider, CacheMode
from evalab.providers.http_client import CibleHttp, HttpProvider
from evalab.providers.pseudo import PseudoProvider
from evalab.providers.retry import RetryPolicy, TransientError, with_retries
from evalab.pseudo import FICHIER_TABLE, Pseudonymiseur
from evalab.store.db import Store

TOML = 'db = "data/evalab.db"\ndataset = "datasets/v1"\nprompts = "prompts"\ncassettes = "cassettes"\n'
ADRESSE = "support@acme-client.fr"


@pytest.fixture(autouse=True)
def _sans_mission() -> Iterator[None]:
    yield
    activer_mission(None)


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    racine = tmp_path / "projet"
    (racine / "datasets" / "v1").mkdir(parents=True)
    (racine / "datasets" / "v1" / "cases.jsonl").write_text(
        '{"id":"v1-1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"R"}\n',
        encoding="utf-8",
    )
    (racine / "prompts").mkdir()
    (racine / "prompts" / "assistant-v1.md").write_text("Réponds brièvement.", encoding="utf-8")
    (racine / "evalab.toml").write_text(TOML, encoding="utf-8")
    monkeypatch.chdir(racine)
    # Juge sévère : seule une note exacte peut donner 1 ; elle prime sur le juge.
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge_ko", lambda r: '{"raisonnement": "non", "accuracy": 0}')
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    assert CliRunner().invoke(app, ["mission", "init", "acme"]).exit_code == 0
    return racine


def test_jeu_du_projet_en_mission_reference_pseudonymisee(
    projet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un jeu du projet passé par -d en mission : sa référence restait en clair. La réponse juste, devenue
    « [EMAIL-1] », était notée fausse par le contrôle exact, et la justification écrivait l'adresse en base."""
    monkeypatch.setitem(testing.COMPORTEMENTS, "echo", lambda r: f"C'est {ADRESSE}.")
    jeu = tmp_path / "jeu-projet"
    jeu.mkdir()
    cas = {
        "id": "contact-1",
        "suite": "factual",
        "question": f"Recopie l'adresse du support : {ADRESSE}",
        "expected": "answer",
        "metrics": ["accuracy"],
        "reference": ADRESSE,
    }
    (jeu / "cases.jsonl").write_text(json.dumps(cas, ensure_ascii=False) + "\n", encoding="utf-8")
    res = CliRunner().invoke(
        app,
        [
            "--mission",
            "acme",
            "run",
            "mock:echo",
            "-d",
            str(jeu),
            "--judge",
            "mock:juge_ko",
            "--cache",
            "off",
        ],
    )
    assert res.exit_code == 0, res.output
    base = tmp_path / "missions" / "acme" / "evalab.db"
    with sqlite3.connect(base) as db:
        notes = db.execute(
            "SELECT value, source FROM scores WHERE metric = 'accuracy' AND source = 'exact'"
        ).fetchall()
    assert notes == [(1.0, "exact")]
    for f in (tmp_path / "missions" / "acme").rglob("*"):
        if f.is_file() and f.name != "pseudonymes.json":
            assert ADRESSE.encode() not in f.read_bytes(), f


def test_barriere_en_auto_reinterroge_le_chatbot_http(tmp_path: Path) -> None:
    """`gate` tourne en `--cache auto` : la version d'une cible `http:` ne change pas quand le client corrige
    son chatbot, donc la barrière rejouait les réponses de l'audit (« Cas corrigés : 0 »)."""
    reponse = {"texte": "Je ne sais pas."}
    cible = CibleHttp(
        nom="support", url="https://chatbot.client.example/chat", corps={"m": "{{question}}"}, chemin=("r",)
    )

    def joue() -> str:
        interne = HttpProvider(
            cible,
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"r": reponse["texte"]})),
            retry=RetryPolicy(retries=0, sleep=lambda _: None),
        )
        fournisseur = CachedProvider(
            PseudoProvider(interne, Pseudonymiseur(tmp_path / "t.json")),
            tmp_path / "c.jsonl",
            CacheMode.AUTO,
            "http:support",
        )
        return fournisseur.generate(ChatRequest(model="m", system="s", user="Délai ?")).text

    assert joue() == "Je ne sais pas."
    reponse["texte"] = "2 jours ouvrés."  # le client a corrigé son chatbot
    assert joue() == "2 jours ouvrés."


def test_reprise_apres_quota_ne_renote_pas_les_cas_deja_notes(
    projet: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`resume` renotait tous les cas : avec le même quota de juge, chaque reprise retombait en code 3
    avant d'atteindre les derniers cas, et repayait les premiers."""
    cas = [
        {"id": f"v1-{i}", "suite": "factual", "question": f"Q{i} ?", "expected": "answer"}
        | {"metrics": ["accuracy"], "reference": f"R{i}"}
        for i in range(10)
    ]
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )
    budget = {"reste": 0, "appels": 0}

    class JugeQuota(testing.MockProvider):
        def __init__(self) -> None:
            super().__init__(lambda r: '{"raisonnement": "ok", "accuracy": 1}')

        def generate(self, request: ChatRequest) -> ChatResponse:
            return with_retries(
                lambda: self._tentative(request), RetryPolicy(retries=0, sleep=lambda _: None)
            )

        def _tentative(self, request: ChatRequest) -> ChatResponse:
            if budget["reste"] <= 0:
                raise TransientError("mock : HTTP 429 quota dépassé (simulé)", quota=True)
            budget["reste"] -= 1
            budget["appels"] += 1
            return testing.MockProvider.generate(self, request)

    monkeypatch.setitem(testing.SIMULES, "juge_quota", JugeQuota)
    cli = CliRunner()
    budget["reste"] = 6
    res = cli.invoke(app, ["run", "mock:ignorant", "--judge", "mock:juge_quota", "-c", "1", "--cache", "off"])
    assert res.exit_code == 3, res.output
    premiers = budget["appels"]
    budget["reste"] = 6
    res = cli.invoke(app, ["resume", "last", "-c", "1"])
    assert res.exit_code == 0, res.output
    assert budget["appels"] - premiers <= 10 - premiers  # au plus un appel par cas restant


def test_table_echue_mais_jetons_encore_utilises_pas_effacee(tmp_path: Path) -> None:
    """La table de correspondance était effacée à sa date alors qu'une donnée conservée portait encore ses
    jetons : le prochain e-mail reprenait « [EMAIL-1] », qui désignait déjà une autre personne."""
    mission = init_mission("acme", tmp_path / "missions", conservation_jours=90)
    assert Pseudonymiseur.de_mission(mission.dossier).texte("alice@exemple.fr") == "[EMAIL-1]"
    il_y_a_100_jours = (datetime.now(UTC) - timedelta(days=100)).timestamp()
    os.utime(mission.dossier / FICHIER_TABLE, (il_y_a_100_jours, il_y_a_100_jours))
    mission.rapports.mkdir(parents=True, exist_ok=True)
    (mission.rapports / "campagne-du-jour.md").write_text("Réponse : écrire à [EMAIL-1]", encoding="utf-8")

    purger_echues(mission, datetime.now(UTC))

    assert Pseudonymiseur.de_mission(mission.dossier).texte("bob@autre.fr") == "[EMAIL-2]"


def test_relecture_echue_retiree_de_l_export_et_date_gardee_a_l_import(tmp_path: Path) -> None:
    """Une relecture de 95 jours (conservation 90) restait dans `exports/reviews.jsonl` exporté il y a 10
    jours, et `labels import` la réinsérait avec une date neuve : elle repartait pour 90 jours."""
    mission = init_mission("acme", tmp_path / "missions", conservation_jours=90)
    maintenant = datetime.now(UTC)
    vieille, recente = (
        (maintenant - timedelta(days=95)).isoformat(),
        (maintenant - timedelta(days=10)).isoformat(),
    )
    ligne = {
        "case_id": "c1",
        "response": "r",
        "metric": "accuracy",
        "value": 1.0,
        "reviewer": "x",
        "note": "",
    }
    export = mission.exports / "reviews.jsonl"
    export.parent.mkdir(parents=True, exist_ok=True)
    export.write_text(
        "".join(
            json.dumps(ligne | {"case_id": c, "created_at": d}) + "\n"
            for c, d in [("c1", vieille), ("c2", recente)]
        ),
        encoding="utf-8",
    )
    il_y_a_10_jours = (maintenant - timedelta(days=10)).timestamp()
    os.utime(export, (il_y_a_10_jours, il_y_a_10_jours))

    purger_echues(mission, maintenant)

    restants = [json.loads(x)["case_id"] for x in export.read_text(encoding="utf-8").splitlines()]
    assert restants == ["c2"]
    store = Store(tmp_path / "base.db")
    store.save_review("c2", "r", "accuracy", 1.0, "x", created_at=recente)
    assert store.query("SELECT created_at FROM reviews") == [{"created_at": recente}]
    store.close()


def test_rapport_d_audit_relit_le_jeu_passe_par_chemin(projet: Path, tmp_path: Path) -> None:
    """`run -d <chemin>` puis `audit-report last` : le rapport relisait le jeu configuré et annonçait
    « 0 cas évalués » sans erreur."""
    jeu = tmp_path / "jeu-livre"
    jeu.mkdir()
    cas = [
        {"id": f"l-{i}", "suite": "factual", "question": f"Recopie R{i}", "expected": "answer"}
        | {"metrics": ["accuracy"], "reference": f"R{i}"}
        for i in range(3)
    ]
    (jeu / "cases.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8")
    cli = CliRunner()
    res = cli.invoke(app, ["run", "mock:echo", "-d", str(jeu), "--judge", "mock:juge_ko", "--cache", "off"])
    assert res.exit_code == 0, res.output
    rapport = tmp_path / "rapport.html"
    res = cli.invoke(app, ["audit-report", "last", "--out", str(rapport)])
    assert res.exit_code == 0, res.output
    assert "3 cas évalués" in rapport.read_text(encoding="utf-8")


def test_jeu_de_campagne_introuvable_refuse(projet: Path, tmp_path: Path) -> None:
    """Un jeu enregistré mais disparu : erreur claire (code 2), jamais un rapport sur un autre jeu."""
    jeu = tmp_path / "jeu-temporaire"
    jeu.mkdir()
    (jeu / "cases.jsonl").write_text(
        json.dumps(
            {"id": "t-1", "suite": "factual", "question": "Q", "expected": "answer"}
            | {"metrics": ["accuracy"]}
        )
        + "\n",
        encoding="utf-8",
    )
    cli = CliRunner()
    assert cli.invoke(app, ["run", "mock:echo", "-d", str(jeu), "--judge", "mock:juge_ko"]).exit_code == 0
    (jeu / "cases.jsonl").unlink()
    res = cli.invoke(app, ["audit-report", "last", "--out", str(tmp_path / "r.html")])
    assert res.exit_code == 2, res.output
    assert "introuvable" in res.output
