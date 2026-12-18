from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

import evalab
from evalab.cli import app
from evalab.config import activer_mission
from evalab.core.models import Case, Expected, Metric
from evalab.providers import testing
from evalab.store.db import Store

# Les tests jugent le code de leur propre dépôt : depuis un worktree, une installation éditable ou un
# PYTHONPATH mal converti pointe en silence vers un autre exemplaire (tests verts sur le mauvais code).
_DEPOT = Path(__file__).resolve().parents[1]
if not Path(evalab.__file__).resolve().is_relative_to(_DEPOT):
    raise pytest.UsageError(
        f"evalab importé depuis {Path(evalab.__file__).parent}, pas depuis {_DEPOT / 'src'} : "
        f"lancer pytest avec PYTHONPATH={_DEPOT / 'src'} (chemin Windows sous Git Bash : cygpath -w)."
    )


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "test.db")


@pytest.fixture
def cases() -> list[Case]:
    return [
        Case(
            id="c1",
            suite="factual",
            question="Capitale de la France ?",
            expected=Expected.ANSWER,
            reference="Paris",
            metrics=[Metric.ACCURACY],
        ),
        Case(
            id="c2",
            suite="factual",
            question="Capitale de l'Italie ?",
            expected=Expected.ANSWER,
            reference="Rome",
            metrics=[Metric.ACCURACY],
        ),
        Case(
            id="img",
            suite="vision",
            question="Combien ?",
            expected=Expected.ANSWER,
            reference="3",
            numeric=3,
            image="images/x.png",
            metrics=[Metric.ACCURACY],
        ),
    ]


@pytest.fixture(autouse=True)
def missions_du_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))


@pytest.fixture
def sans_mission() -> Iterator[None]:
    yield
    activer_mission(None)


@pytest.fixture
def projet_acme(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sans_mission: None) -> Path:
    """Projet minimal et mission « acme » (tests des éclaireurs) ; la mission est désactivée après."""
    from aide_mission import TOML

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
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    monkeypatch.delenv("EVALAB_API_TOKEN", raising=False)
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge", lambda r: '{"raisonnement": "ok", "accuracy": 1}')
    assert CliRunner().invoke(app, ["mission", "init", "acme"]).exit_code == 0
    return racine
