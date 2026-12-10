import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app as cli
from evalab.config import load_config
from evalab.dataset import store as dataset_store
from evalab.resultats import rapport
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parent.parent


def test_rapport_de_campagne(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shutil.copytree(RACINE / "datasets", tmp_path / "datasets")
    shutil.copytree(RACINE / "prompts", tmp_path / "prompts")
    shutil.copy(RACINE / "evalab.toml", tmp_path / "evalab.toml")
    monkeypatch.chdir(tmp_path)
    for prompt, label in (
        ("assistant-v1", "campagne a"),
        ("assistant-v2", "campagne b"),
        ("assistant-v1", "autre"),
    ):
        args = [
            "run",
            "mock:ignorant",
            "-p",
            prompt,
            "-s",
            "hallucination",
            "--per-suite",
            "2",
            "--label",
            label,
        ]
        assert CliRunner().invoke(cli, args).exit_code == 0
    cfg = load_config(tmp_path)
    texte = rapport(Store(cfg.db), dataset_store.load(cfg.dataset))
    assert texte.startswith("# Résultats") and "2 runs, 1 modèles, 2 prompts" in texte
    assert "| mock:ignorant | assistant-v1 |" in texte and "assistant-v1 → assistant-v2" in texte
    assert "| Hallucinations ↓ | 2 | +0.0 |" in texte  # même mock, même réponse : aucun écart
    assert "Aucun run" in rapport(Store(cfg.db), dataset_store.load(cfg.dataset), "inexistant")
