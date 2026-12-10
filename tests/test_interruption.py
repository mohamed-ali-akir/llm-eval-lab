"""Une campagne interrompue (erreur, Ctrl-C) ne doit pas rester « running » pour toujours."""

import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from evalab import cli, regression
from evalab.config import load_config
from evalab.providers.cache import CacheMode
from evalab.regression import GateConfig, run_suite
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for dossier in ("datasets", "prompts", "cassettes"):
        shutil.copytree(RACINE / dossier, tmp_path / dossier)
    shutil.copy(RACINE / "evalab.toml", tmp_path / "evalab.toml")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return tmp_path


def _leve(exc: BaseException) -> Any:
    def execute(*_args: Any, **_kwargs: Any) -> Any:
        raise exc

    return execute


def _statuts(projet: Path) -> list[str]:
    store = Store(load_config(projet).db)
    return [r["status"] for r in store.query("SELECT status FROM runs")]


@pytest.mark.parametrize(
    ("exc", "attendu"), [(RuntimeError("panne"), "failed"), (KeyboardInterrupt(), "interrupted")]
)
def test_run_interrompu_n_est_plus_running(
    projet: Path, monkeypatch: pytest.MonkeyPatch, exc: BaseException, attendu: str
) -> None:
    monkeypatch.setattr(cli, "execute", _leve(exc))
    res = CliRunner().invoke(cli.app, ["run", "mock:echo", "-s", "factual", "--per-suite", "1"])
    assert res.exit_code != 0
    assert _statuts(projet) == [attendu]


@pytest.mark.parametrize(
    ("exc", "attendu"), [(RuntimeError("panne"), "failed"), (KeyboardInterrupt(), "interrupted")]
)
def test_suite_de_regression_interrompue(
    projet: Path, monkeypatch: pytest.MonkeyPatch, exc: BaseException, attendu: str
) -> None:
    monkeypatch.setattr(regression, "execute", _leve(exc))
    cfg = load_config(projet)
    with pytest.raises(type(exc)):
        run_suite(cfg, Store(cfg.db), GateConfig.from_raw(cfg.raw), CacheMode.REPLAY)
    assert _statuts(projet) == [attendu]


def test_reference_refusee_si_erreurs() -> None:
    gate = GateConfig.from_raw({})
    run = regression.SuiteRun(
        run_id="r",
        cases=[],
        judge_id="j",
        prompt_version="v",
        dataset_hash="h",
        scores={},
        summary={},
        target_errors=0,
        judge_errors=2,
    )
    with pytest.raises(regression.GateSetupError, match="2 du juge"):
        regression.baseline_document(gate, run, "v1")
