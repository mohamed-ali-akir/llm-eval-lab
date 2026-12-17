"""Montage commun des tests de mission (éclaireurs) : projet minimal, mission « acme », import, campagne,
rapport d'audit. Réécrit dans deux fichiers, il est mis en commun ici."""

import json
from pathlib import Path

from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission

TOML = 'db = "data/evalab.db"\ndataset = "datasets/v1"\nprompts = "prompts"\ncassettes = "cassettes"\n'


def importe(tmp_path: Path, nom: str, cas: list[dict[str, object]], force: bool = False) -> None:
    source = tmp_path / f"{nom}.jsonl"
    source.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cas), encoding="utf-8")
    commande = [
        "--mission",
        "acme",
        "dataset",
        "import",
        str(source),
        "--name",
        nom,
        *(["--force"] if force else []),
    ]
    res = CliRunner().invoke(app, commande)
    assert res.exit_code == 0, res.output
    activer_mission(None)


def campagne(jeu: str) -> None:
    res = CliRunner().invoke(
        app, ["--mission", "acme", "run", "mock:echo", "-d", jeu, "--judge", "mock:juge"]
    )
    assert res.exit_code == 0, res.output
    activer_mission(None)


def rapport(tmp_path: Path, *options: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, ["--mission", "acme", "audit-report", "last", "--out", "r.html", *options])
    activer_mission(None)
    chemin = tmp_path / "missions" / "acme" / "rapports" / "r.html"
    return res.exit_code, (chemin.read_text(encoding="utf-8") if chemin.exists() else res.output)


CAS = [
    {"id": "dupont-001", "suite": "client", "question": "Délai de remboursement ?", "reference": "2 jours"}
    | {"metrics": ["accuracy"]}
]
