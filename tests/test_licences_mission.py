"""Garde-fous de licence en mission (GRILLE C5) : refus avec la raison, rien de refusé hors mission."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.licences import LicenceRefusee, verifier_licence
from evalab.providers.cache import CacheMode
from evalab.providers.factory import make_provider


@pytest.fixture
def mission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    projet = tmp_path / "projet"
    (projet / "datasets" / "v1").mkdir(parents=True)
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        '{"id":"c1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"R"}\n',
        encoding="utf-8",
    )
    (projet / "prompts").mkdir()
    (projet / "prompts" / "assistant-v1.md").write_text("Réponds.", encoding="utf-8")
    (projet / "evalab.toml").write_text('db = "data/evalab.db"\ndataset = "datasets/v1"\n', encoding="utf-8")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    activer_mission(None)
    assert CliRunner().invoke(app, ["mission", "init", "acme"]).exit_code == 0
    yield tmp_path / "missions" / "acme"
    activer_mission(None)


def _refus(*args: str) -> str:
    res = CliRunner().invoke(app, ["--mission", "acme", *args])
    assert res.exit_code == 2, res.output
    return res.output


@pytest.mark.grille("C5")
def test_claude_abonnement_refuse_en_mission(mission: Path) -> None:
    sortie = _refus("run", "claude:sonnet", "--judge", "mock:echo", "--cache", "replay")
    assert "abonnement" in sortie and "usage commercial" in sortie
    # Comme juge aussi, et quel que soit le mode de cache.
    sortie = _refus("run", "mock:echo", "--judge", "claude:haiku")
    assert "claude:haiku refusé en mission" in sortie
    with pytest.raises(LicenceRefusee):
        make_provider("claude", "sonnet", mission / "cassettes", CacheMode.REPLAY, mission=mission)
    verifier_licence(None, "claude", "sonnet")  # hors mission : autorisé


@pytest.mark.grille("C5")
def test_gemini_gratuit_refuse_en_mission(mission: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "cle-de-test")
    sortie = _refus("run", "mock:echo", "--judge", "gemini:gemini-2.5-flash")
    assert "offre gratuite" in sortie and "paid_tier = true" in sortie
    conf = mission / "mission.toml"
    conf.write_text(conf.read_text(encoding="utf-8") + '[gemini]\npaid_tier = "oui"\n', encoding="utf-8")
    with pytest.raises(LicenceRefusee):
        verifier_licence(mission, "gemini", "gemini-2.5-flash")  # seul le booléen true compte
    conf.write_text(conf.read_text(encoding="utf-8").replace('"oui"', "true"), encoding="utf-8")
    verifier_licence(mission, "gemini", "gemini-2.5-flash")
    make_provider("gemini", "gemini-2.5-flash", mission / "cassettes", CacheMode.REPLAY, mission=mission)


@pytest.mark.grille("C5")
def test_qwen25_3b_refuse_en_mission(mission: Path) -> None:
    sortie = _refus("run", "ollama:qwen2.5:3b", "--judge", "mock:echo", "--cache", "replay")
    assert "qwen2.5:3b" in sortie and "non autorisé" in sortie
    with pytest.raises(LicenceRefusee):
        verifier_licence(mission, "ollama", "qwen2.5:3b-instruct-q4_K_M")
    verifier_licence(mission, "ollama", "qwen2.5:7b")  # licence Apache 2.0
    verifier_licence(mission, "ollama", "qwen2.5:32b")
    verifier_licence(None, "ollama", "qwen2.5:3b")
