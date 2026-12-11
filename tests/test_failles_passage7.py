"""Failles trouvées par le juge au passage 7, figées à l'envers : chaque test échoue si la faille revient."""

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing
from evalab.providers.base import ChatRequest, ChatResponse, ProviderError
from evalab.providers.http_client import HttpProvider, charger_cibles
from evalab.providers.pseudo import PseudoProvider
from evalab.providers.retry import QuotaEpuise, RetryPolicy
from evalab.pseudo import Pseudonymiseur
from evalab.store.db import Store

SANS_ATTENTE = RetryPolicy(sleep=lambda _: None)


def _cas(n: int, suites: int = 1) -> str:
    return "".join(
        json.dumps(
            {
                "id": f"s{i % suites}-{i:03d}",
                "suite": f"suite{i % suites}",
                "question": f"Répétez le code {i:03d}.",
                "expected": "answer",
                "metrics": ["accuracy"],
                "reference": f"{i:03d}",
            }
        )
        + "\n"
        for i in range(n)
    )


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    racine = tmp_path / "projet"
    for nom, contenu in (("v1", _cas(3)), ("charge", _cas(30, suites=3))):
        (racine / "datasets" / nom).mkdir(parents=True)
        (racine / "datasets" / nom / "cases.jsonl").write_text(contenu, encoding="utf-8")
    (racine / "prompts").mkdir()
    (racine / "prompts" / "assistant-v1.md").write_text("Réponds.", encoding="utf-8")
    (racine / "evalab.toml").write_text(
        'db = "data/evalab.db"\ndataset = "datasets/v1"\n\n[gate]\nper_suite = 10\nprompt = "assistant-v1"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(racine)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge_ok", lambda r: '{"raisonnement": "ok", "accuracy": 1}')
    activer_mission(None)
    yield racine
    activer_mission(None)


def _mission(projet: Path) -> Path:
    assert CliRunner().invoke(app, ["mission", "init", "acme"]).exit_code == 0
    return projet.parent / "missions" / "acme"


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    return res.exit_code, res.output


@pytest.mark.grille("D2")
def test_quota_epuise_survit_au_masquage_des_erreurs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Epuise:
        name, version, supports_images = "mock", "mock", False

        def generate(self, request: ChatRequest) -> ChatResponse:
            raise QuotaEpuise("quota épuisé pour jeanne@exemple.fr")

    pseudo = PseudoProvider(Epuise(), Pseudonymiseur(tmp_path / "t.json"))
    with pytest.raises(QuotaEpuise) as e:
        pseudo.generate(ChatRequest(model="m", system="", user="Q"))
    assert "jeanne@exemple.fr" not in str(e.value)  # le message reste pseudonymisé
    # Fournisseur http: (chatbot du client) : un 429 persistant reste un QuotaEpuise, au message masqué.
    fichier = tmp_path / "cibles-http.toml"
    fichier.write_text(
        '[http.s]\nurl = "https://c.example/api"\ncorps = \'{"q": "{{question}}"}\'\nchemin = "r"\n',
        encoding="utf-8",
    )
    http = HttpProvider(
        charger_cibles(fichier)["s"],
        transport=httpx.MockTransport(lambda _: httpx.Response(429)),
        retry=SANS_ATTENTE,
    )
    with pytest.raises(QuotaEpuise):
        http.generate(ChatRequest(model="s", system="", user="Q"))
    with pytest.raises(ProviderError) as autre:
        HttpProvider(
            charger_cibles(fichier)["s"],
            transport=httpx.MockTransport(lambda _: httpx.Response(500)),
            retry=SANS_ATTENTE,
        ).generate(ChatRequest(model="s", system="", user="Q"))
    assert not isinstance(autre.value, QuotaEpuise)


@pytest.mark.grille("D2")
def test_quota_epuise_en_mission_code_3(projet: Path) -> None:
    mission = _mission(projet)
    code, sortie = _invoque(
        "-m",
        "acme",
        "run",
        "mock:quota",
        "-d",
        "charge",
        "--judge",
        "mock:juge_ok",
        "-c",
        "1",
        "--max-errors",
        "1",
    )
    assert code == 3, sortie
    store = Store(mission / "evalab.db")
    (run,) = store.query("SELECT id, status FROM runs")
    erreurs = store.query("SELECT COUNT(*) AS n FROM results WHERE run_id=? AND status='error'", (run["id"],))
    store.close()
    assert run["status"] == "interrupted" and erreurs[0]["n"] == 0


@pytest.mark.grille("D2")
def test_gate_quota_epuise_code_3_sans_reference(projet: Path) -> None:
    code, sortie = _invoque(
        "gate", "--target", "mock:quota", "--judge", "mock:juge_ok", "--suite", "charge", "--cache", "off",
        "--reference", "quota", "--update-baseline",
    )  # fmt: skip
    assert code == 3, sortie
    assert "quota de la cible épuisé" in sortie
    assert not (projet / "baselines" / "quota.json").exists()  # jamais de référence tronquée
    store = Store(projet / "data" / "evalab.db")
    assert [r["status"] for r in store.query("SELECT status FROM runs")] == ["interrupted"]
    store.close()


@pytest.mark.grille("C2")
def test_gate_rapport_reste_dans_la_mission(projet: Path) -> None:
    mission = _mission(projet)
    commun = ["-m", "acme", "gate", "--target", "mock:echo", "--judge", "mock:juge_ok", "--suite", "charge"]
    assert _invoque(*commun, "--cache", "off", "--reference", "r", "--update-baseline")[0] == 0
    code, sortie = _invoque(*commun, "--cache", "off", "--reference", "r", "--rapport", "avant-apres.md")
    assert code == 0, sortie
    assert (mission / "rapports" / "avant-apres.md").is_file()
    assert not (projet / "avant-apres.md").exists()


@pytest.mark.grille("C5")
def test_resume_et_contre_refuses_avant_tout_appel(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mission = _mission(projet)
    appels: list[str] = []
    monkeypatch.setitem(testing.COMPORTEMENTS, "espion", lambda r: appels.append(r.user) or "Paris")
    # Campagne interrompue après 0 cas, puis resume avec un juge refusé en mission : aucune cible appelée.
    code, _ = _invoque(
        "-m", "acme", "run", "mock:espion", "-d", "charge", "--judge", "mock:juge_ok", "--max-cost", "0"
    )
    store = Store(mission / "evalab.db")
    store.query("DELETE FROM results")
    store.close()
    appels.clear()
    code, sortie = _invoque("-m", "acme", "resume", "last", "--judge", "claude:sonnet")
    assert code == 2 and appels == [], sortie
    # --contre http: en clair : refusé avant la première cible.
    (mission / "cibles-http.toml").write_text(
        '[http.clair]\nurl = "http://chatbot.client.example/api"\ncorps = \'{"q": "{{question}}"}\'\nchemin = "r"\n',
        encoding="utf-8",
    )
    code, sortie = _invoque(
        "-m",
        "acme",
        "run",
        "mock:espion",
        "--contre",
        "http:clair",
        "-d",
        "charge",
        "--judge",
        "mock:juge_ok",
    )
    assert code == 2 and "https://" in sortie and appels == [], sortie


@pytest.mark.grille("A4")
def test_import_refuse_les_identifiants_confondus_par_la_pseudonymisation(
    projet: Path, tmp_path: Path
) -> None:
    mission = _mission(projet)
    source = tmp_path / "client.csv"
    source.write_text(
        "id,question,reference\ndossier-0612345678,Q1 ?,A\ndossier-+33612345678,Q2 ?,B\n", encoding="utf-8"
    )
    code, sortie = _invoque("-m", "acme", "dataset", "import", str(source), "--name", "client")
    assert code == 1 and "identifiants distincts devenus" in sortie, sortie
    assert "0612345678" not in sortie  # le message ne montre que le jeton
    assert not (mission / "jeux" / "client" / "cases.jsonl").exists()
