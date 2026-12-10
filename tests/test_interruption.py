"""Une campagne interrompue (erreur, Ctrl-C) ne doit pas rester « running » pour toujours."""

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from evalab import cli, regression
from evalab.config import load_config
from evalab.providers.cache import CacheMode
from evalab.regression import GateConfig, run_suite
from evalab.store.db import CLE_PROCESSUS, Store, pid_alive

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
@pytest.mark.grille("D2")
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


def _pid_mort() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _campagne(store: Store, label: str = "c", processus: dict[str, Any] | None = None) -> str:
    run_id = store.create_run(
        label=label, provider="p", model="m", prompt_id="p", prompt_version="v", dataset="d",
        dataset_hash="h", judge=None, git_sha=None, config={"suites": None},
    )  # fmt: skip
    if processus is not None:
        cfg = json.loads(store.run(run_id)["config"])  # type: ignore[index]
        with store.conn as c:
            c.execute(
                "UPDATE runs SET config=? WHERE id=?", (json.dumps({**cfg, CLE_PROCESSUS: processus}), run_id)
            )
    return run_id


def test_pid_et_hote_enregistres(store: Store) -> None:
    config = json.loads(store.run(_campagne(store))["config"])  # type: ignore[index]
    assert config["suites"] is None
    assert config[CLE_PROCESSUS] == {
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "platform": sys.platform,
    }


def test_pid_alive() -> None:
    assert pid_alive(os.getpid())
    assert not pid_alive(_pid_mort())


def test_campagne_orpheline_marquee_interrompue(projet: Path) -> None:
    """Processus tué sans passer par l'except : la campagne est rattrapée à la commande suivante."""
    store = Store(load_config(projet).db)
    hote = socket.gethostname()
    orpheline = _campagne(store, "orpheline", {"pid": _pid_mort(), "host": hote, "platform": sys.platform})
    wsl = _campagne(store, "wsl", {"pid": _pid_mort(), "host": hote, "platform": "linux-autre"})
    vivante = _campagne(store, "vivante")  # ce processus-ci tourne encore
    ailleurs = _campagne(store, "ailleurs", {"pid": _pid_mort(), "host": hote + "-autre"})
    ancienne = _campagne(store, "ancienne", {})  # d'avant l'enregistrement du PID
    res = CliRunner().invoke(cli.app, ["runs"])
    assert res.exit_code == 0, res.output
    statuts = {r["id"]: r["status"] for r in store.query("SELECT id, status FROM runs")}
    assert statuts == {
        orpheline: "interrupted",
        vivante: "running",
        ailleurs: "running",
        wsl: "running",  # même nom d'hôte, autre système : PID d'un autre espace
        ancienne: "running",
    }
    assert "interrompue" in res.output


def test_resolution_de_last_rattrape_les_orphelines(store: Store) -> None:
    orpheline = _campagne(
        store, "orpheline", {"pid": _pid_mort(), "host": socket.gethostname(), "platform": sys.platform}
    )
    store.resolve_run("last")
    assert (store.run(orpheline) or {})["status"] == "interrupted"


def test_last_ignore_les_suites_de_la_barriere(store: Store) -> None:
    ordinaire = _campagne(store, "assistant-v2")
    _campagne(store, "gate:ollama:qwen3.5:4b+assistant-v2")
    assert store.resolve_run("last") == ordinaire


def test_barriere_note_avec_les_concurrentes_du_jeu_complet(
    projet: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La suite de la barrière n'est qu'un tirage : ses concurrentes viennent du jeu entier, comme en campagne."""
    vus: dict[str, object] = {}

    def espion(*args: object, **kwargs: object) -> object:
        vus.update(kwargs)
        raise RuntimeError("arrêt après capture")

    monkeypatch.setattr(regression, "score_run", espion)
    cfg = load_config(projet)
    with pytest.raises(RuntimeError):
        run_suite(cfg, Store(cfg.db), GateConfig.from_raw(cfg.raw), CacheMode.REPLAY)
    rivaux = vus["rivals"]
    assert isinstance(rivaux, dict)
    assert len(rivaux) > len(regression.suite_cases(cfg, GateConfig.from_raw(cfg.raw)))
