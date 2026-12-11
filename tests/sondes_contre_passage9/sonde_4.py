"""Sonde 4 : `--max-cost` ne protège de rien quand le tarif de la cible n'est pas configuré.

README (« Coût et durée annoncés ») et GRILLE D3 : `--max-cost` arrête la campagne au plafond. Dans
`src/evalab/estimation.py:130-132` (`depense`), un tarif inconnu compte pour 0 $ (`else 0.0`) et
`openai:` ne rapporte aucun coût : la dépense reste à 0 et `plafond_atteint` (`src/evalab/cli.py:385-386`)
ne se déclenche jamais. Aucun avertissement n'est donné hors `--dry-run`. Une campagne `openai:gpt-4o`
(sans `[tarifs]` dans evalab.toml) joue donc tous ses cas, à des millions de jetons, sous un plafond de 0,01 $.
Même cas dans le protocole livré (`docs/mission/protocole.md:58-59`, `run http:acme … --max-cost 20`) :
`http:` ne rapporte aucun coût et n'a pas de tarif, le plafond y est donc toujours nul d'effet.
Attendu : refus de `--max-cost` (ou arrêt) quand la dépense d'une cible payante ne peut pas être chiffrée.
Le test passe si la faille existe.
"""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

import evalab
from evalab import cli as cli_module
from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import factory
from evalab.providers.base import ChatRequest, ChatResponse
from evalab.store.db import Store

EXPORT = Path(evalab.__file__).resolve().parents[2]
N = 6


class FauxOpenAI:
    """Remplace l'API OpenAI (aucun réseau) : chaque appel consomme 200 000 jetons, sans coût rapporté,
    exactement comme `OpenAICompatibleProvider` (qui ne renseigne jamais cost_usd)."""

    name = "openai"
    supports_images = False
    appels = 0

    def __init__(self, model: str, *args: object, **kwargs: object) -> None:
        self.version = f"{model}@api.openai.com"

    def generate(self, request: ChatRequest) -> ChatResponse:
        FauxOpenAI.appels += 1
        return ChatResponse("oui", input_tokens=100_000, output_tokens=100_000, latency_ms=1.0)


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    projet = tmp_path / "projet"
    projet.mkdir()
    shutil.copytree(EXPORT / "prompts", projet / "prompts")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    monkeypatch.setattr(cli_module, "_git_sha", lambda cfg: None)
    monkeypatch.setattr(factory, "OpenAICompatibleProvider", FauxOpenAI)
    FauxOpenAI.appels = 0
    yield projet
    activer_mission(None)


def test_plafond_ignore_si_tarif_inconnu(projet: Path, tmp_path: Path) -> None:
    cli = CliRunner()
    source = tmp_path / "cas.jsonl"
    source.write_text(
        "".join(
            f'{{"id": "c{i}", "suite": "client", "question": "Question {i} ?", "reference": "oui", '
            '"metrics": ["accuracy"]}\n'
            for i in range(N)
        ),
        encoding="utf-8",
    )
    assert cli.invoke(app, ["dataset", "import", str(source), "--name", "client"]).exit_code == 0
    res = cli.invoke(
        app, ["run", "openai:gpt-4o", "-d", "client", "--max-cost", "0.01", "-c", "1", "--max-errors", "1"]
    )
    # FAILLE : 1,2 million de jetons GPT-4o consommés sous un plafond de 0,01 $, sans arrêt ni avertissement.
    assert res.exit_code == 0, res.output
    assert FauxOpenAI.appels == N
    assert "ARRÊT" not in res.output and "tarif" not in res.output.lower()
    store = Store(projet / "data" / "evalab.db")
    try:
        (run,) = store.query("SELECT status FROM runs")
        jetons = store.query("SELECT SUM(input_tokens) + SUM(output_tokens) AS t FROM spans")[0]["t"]
    finally:
        store.close()
    assert run["status"] != "interrupted"
    assert jetons >= N * 200_000
