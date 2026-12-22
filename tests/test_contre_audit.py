"""Contre-audit (GRILLE A6) : après correction, le client rejoue la barrière sur son chatbot HTTP, dans sa
mission, contre la référence de l'audit ; le rapport avant/après liste les cas qui basculent."""

import json
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import factory, testing
from evalab.providers.http_client import CibleHttp, HttpProvider
from evalab.providers.retry import RetryPolicy

RACINE = Path(__file__).resolve().parent.parent
CAPITALES = {
    "France": "Paris",
    "Italie": "Rome",
    "Espagne": "Madrid",
    "Portugal": "Lisbonne",
    "Grèce": "Athènes",
    "Pologne": "Varsovie",
    "Suède": "Stockholm",
    "Autriche": "Vienne",
    "Irlande": "Dublin",
    "Hongrie": "Budapest",
}
CIBLE = """
[http.support]
url = "https://chatbot.client.example/api/chat"
corps = '{"message": "{{question}}"}'
chemin = "reponse"
"""


@pytest.fixture(autouse=True)
def _sans_mission() -> Iterator[None]:
    yield
    activer_mission(None)


def _chatbot(monkeypatch: pytest.MonkeyPatch, fautes: set[str]) -> None:
    """Chatbot du client simulé en HTTP : bonne capitale, sauf pour les pays de `fautes`."""

    def serveur(requete: httpx.Request) -> httpx.Response:
        question = json.loads(requete.content)["message"]
        pays = next(p for p in CAPITALES if p in question)
        return httpx.Response(200, json={"reponse": "Je ne sais pas." if pays in fautes else CAPITALES[pays]})

    fabrique: Callable[[CibleHttp], HttpProvider] = lambda cible: HttpProvider(  # noqa: E731
        cible, transport=httpx.MockTransport(serveur), retry=RetryPolicy(sleep=lambda _: None)
    )
    monkeypatch.setattr(factory, "HttpProvider", fabrique)
    # Juge simulé : un aveu à la place de la capitale est faux.
    monkeypatch.setitem(
        testing.COMPORTEMENTS,
        "juge_ok",
        lambda r: json.dumps({"raisonnement": "ok", "accuracy": int("Je ne sais pas." not in r.user)}),
    )


@pytest.fixture
def mission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    projet = tmp_path / "projet"
    projet.mkdir()
    for dossier in ("prompts", "datasets"):
        shutil.copytree(RACINE / dossier, projet / dossier)
    shutil.copy(RACINE / "evalab.toml", projet / "evalab.toml")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    res = CliRunner().invoke(app, ["mission", "init", "acme"])
    assert res.exit_code == 0, res.output
    dossier = tmp_path / "missions" / "acme"
    (dossier / "cibles-http.toml").write_text(CIBLE, encoding="utf-8")
    jeu = dossier / "jeux" / "support"
    jeu.mkdir(parents=True)
    cas = [
        {
            "id": f"capitale-{i:03d}",
            "suite": "support",
            "question": f"Quelle est la capitale de ce pays : {pays} ?",
            "expected": "answer",
            "metrics": ["accuracy"],
            "reference": capitale,
        }
        for i, (pays, capitale) in enumerate(CAPITALES.items())
    ]
    (jeu / "cases.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8")
    return dossier


def _gate(*options: str) -> tuple[int, str]:
    args = [
        "--mission",
        "acme",
        "gate",
        "--target",
        "http:support",
        "--judge",
        "mock:juge_ok",
        "--suite",
        "support",
        "--reference",
        "contre-audit",
    ]
    res = CliRunner().invoke(app, [*args, "--cache", "off", *options])
    return res.exit_code, res.output


@pytest.mark.grille("A6")
def test_barriere_http_avec_reference_de_mission(mission: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Pas encore de référence : la barrière ne peut pas conclure (code 2).
    _chatbot(monkeypatch, set())
    code, sortie = _gate()
    assert code == 2, sortie
    # Audit : référence écrite dans la mission, pas dans le dépôt.
    code, sortie = _gate("--update-baseline")
    assert code == 0, sortie
    assert (mission / "baselines" / "contre-audit.json").is_file()
    assert not (Path.cwd() / "baselines" / "contre-audit.json").exists()
    # Même chatbot : rien ne bascule (code 0) ; chatbot dégradé sur 4 cas : régression (code 1).
    code, sortie = _gate()
    assert code == 0 and "BARRIÈRE : OK" in sortie, sortie
    _chatbot(monkeypatch, {"France", "Italie", "Espagne", "Portugal"})
    code, sortie = _gate()
    assert code == 1 and "BARRIÈRE : RÉGRESSION" in sortie, sortie
    # Suite inconnue : code 2.
    res = CliRunner().invoke(
        app, ["-m", "acme", "gate", "--target", "http:support", "--suite", "absente", "--cache", "off"]
    )
    assert res.exit_code == 2, res.output


@pytest.mark.grille("A6")
def test_rapport_avant_apres_cas_qui_basculent(mission: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _chatbot(monkeypatch, {"France", "Italie", "Espagne"})  # audit : 3 erreurs
    assert _gate("--update-baseline")[0] == 0
    _chatbot(monkeypatch, {"Hongrie"})  # après correction : 3 cas corrigés, 1 dégradé
    code, sortie = _gate("--rapport", "contre-audit.md")
    assert code == 0, sortie  # une bascule hors suite critique n'est pas une régression significative
    # En mission, le rapport reste dans l'espace du client, jamais dans le dossier courant (le dépôt).
    rapport = mission / "rapports" / "contre-audit.md"
    assert not (Path.cwd() / "contre-audit.md").exists()
    texte = rapport.read_text(encoding="utf-8")
    assert "## Cas corrigés (raté → réussi) : 3" in texte
    for cas in ("capitale-000", "capitale-001", "capitale-002"):
        assert f"| {cas} | support | exactitude | 0 | 1 |" in texte
    assert "## Cas dégradés (réussi → raté) : 1" in texte
    assert "| capitale-009 | support | exactitude | 1 | 0 |" in texte
    assert "| exactitude | 10 | 70% | 90% | +20.0 |" in texte
