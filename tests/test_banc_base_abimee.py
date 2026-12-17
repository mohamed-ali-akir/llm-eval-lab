"""Banc « base abîmée » : base SQLite illisible (arrêt brutal pendant une écriture), chaque commande de la CLI,
en projet et en mission. Invariant : jamais de trace Python, jamais le code 1 (lu comme une régression par
la CI) ; `restore --force` remet la base en service. Né de défauts trouvés un par un aux tours 7 à 9."""

import gc
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission

PORTE = [
    "gate",
    "--target",
    "mock:echo",
    "--judge",
    "mock:juge",
    "--prompt",
    "assistant-v1",
    "--cache",
    "off",
]

COMMANDES: dict[str, list[str]] = {
    "runs": ["runs"],
    "show": ["show", "last"],
    "traces": ["traces", "last"],
    "report": ["report", "last"],
    "audit-report": ["audit-report", "last"],
    "score": ["score", "last", "--judge", "mock:juge"],
    "resume": ["resume", "last"],
    "review": ["review", "last"],
    "calibrate": ["calibrate", "last", "--judge", "mock:juge"],
    "compare": ["compare", "last", "last"],
    "gate": PORTE,
    "run": ["run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1"],
    "purge run": ["purge", "--run", "last"],
    "purge reviews": ["purge", "--reviews"],
    "purge vacuum": ["purge", "--vacuum"],
    "backup": ["backup", "b.db"],
    "restore sans force": ["restore", "SAUVEGARDE"],
    "labels export": ["labels", "export"],
    "labels import": ["labels", "import"],
    "dataset stats": ["dataset", "stats"],
    "dataset import": ["dataset", "import", "IMPORT", "--name", "neuf"],
    "demo": ["demo"],
    "etalonnage": ["etalonnage"],
    "juge-injection": ["juge-injection"],
}


def _invoque(args: list[str]) -> tuple[int, str, BaseException | None]:
    res = CliRunner().invoke(app, args)
    activer_mission(None)
    trace = res.exception if res.exception is not None and not isinstance(res.exception, SystemExit) else None
    return res.exit_code, res.output, trace


def _abimer(base: Path) -> None:
    gc.collect()  # les commandes lancées dans ce processus laissent leur Store au ramasse-miettes
    for f in (base, base.with_name(base.name + "-wal"), base.with_name(base.name + "-shm")):
        f.unlink(missing_ok=True)
    base.write_bytes(b"pas une base sqlite" * 200)


def _preparer(projet: Path, tmp_path: Path, mission: bool) -> tuple[list[str], Path, Path]:
    prefixe = ["--mission", "acme"] if mission else []
    code, sortie, trace = _invoque(
        [*prefixe, "run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1"]
    )
    assert trace is None and code == 0, sortie
    code, sortie, trace = _invoque([*prefixe, "backup", "s.db"])
    assert trace is None and code == 0, sortie
    if mission:
        base, sauvegarde = (
            tmp_path / "missions" / "acme" / "evalab.db",
            tmp_path / "missions" / "acme" / "sauvegardes" / "s.db",
        )
    else:
        base, sauvegarde = projet / "data" / "evalab.db", projet / "s.db"
    return prefixe, base, sauvegarde


@pytest.mark.parametrize("mission", [False, True], ids=["projet", "mission"])
@pytest.mark.parametrize("commande", list(COMMANDES))
def test_base_abimee_jamais_de_trace(projet_acme: Path, tmp_path: Path, commande: str, mission: bool) -> None:
    prefixe, base, sauvegarde = _preparer(projet_acme, tmp_path, mission)
    source = tmp_path / "neuf.jsonl"
    source.write_text(json.dumps({"question": "Q ?", "reference": "R"}) + "\n", encoding="utf-8")
    _abimer(base)
    args = [
        a.replace("SAUVEGARDE", str(sauvegarde)).replace("IMPORT", str(source)) for a in COMMANDES[commande]
    ]
    code, sortie, trace = _invoque([*prefixe, *args])
    assert trace is None, f"{commande} : trace {trace!r}"
    assert code != 1, f"{commande} : code 1 (lu comme une régression)\n{sortie}"


@pytest.mark.parametrize("mission", [False, True], ids=["projet", "mission"])
def test_base_abimee_restauree(projet_acme: Path, tmp_path: Path, mission: bool) -> None:
    prefixe, base, sauvegarde = _preparer(projet_acme, tmp_path, mission)
    _abimer(base)
    code, sortie, trace = _invoque([*prefixe, "runs"])
    assert trace is None and code == 2 and "restore" in sortie, sortie
    code, sortie, trace = _invoque([*prefixe, "restore", str(sauvegarde), "--force"])
    assert trace is None and code == 0, sortie
    code, sortie, trace = _invoque([*prefixe, "runs"])
    assert trace is None and code == 0, sortie
