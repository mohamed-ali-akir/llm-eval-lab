"""Sonde 2 : un `noms.txt` enregistré en UTF-8 avec BOM (Bloc-notes, PowerShell 5) laisse le premier nom en clair.

README (« Pseudonymisation ») et GRILLE C1 : les noms listés par le client dans `noms.txt` (un par ligne)
sont remplacés par un jeton avant le stockage. `src/evalab/pseudo.py:143` lit le fichier avec
`encoding="utf-8"` (pas `utf-8-sig`) : le premier nom devient « \\ufeffBérénice Canarides », que
`str.strip()` (`pseudo.py:133`) ne retire pas, et le motif ne le trouve jamais. Le nom du client passe en
clair dans le jeu importé (`jeux/`), donc dans la base, la cassette, le juge et le rapport.
Attendu : le BOM est ignoré et le premier nom est pseudonymisé comme les autres.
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

EXPORT = Path(evalab.__file__).resolve().parents[2]


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    projet = tmp_path / "projet"
    projet.mkdir()
    shutil.copytree(EXPORT / "prompts", projet / "prompts")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    monkeypatch.setattr(cli_module, "_git_sha", lambda cfg: None)
    yield projet
    activer_mission(None)


def test_noms_txt_avec_bom_laisse_le_premier_nom_en_clair(projet: Path, tmp_path: Path) -> None:
    cli = CliRunner()
    mission = tmp_path / "missions" / "acme"
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    # Fichier écrit par un outil Windows courant : UTF-8 avec BOM, fins de ligne CRLF.
    (mission / "noms.txt").write_bytes("Bérénice Canarides\r\nDurand\r\n".encode("utf-8-sig"))
    source = tmp_path / "cas.jsonl"
    source.write_text(
        '{"id": "c1", "suite": "client", "question": "Le dossier de Bérénice Canarides et de M. Durand '
        'est-il ouvert ?", "reference": "oui", "metrics": ["accuracy"]}\n',
        encoding="utf-8",
    )
    res = cli.invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "client"])
    assert res.exit_code == 0, res.output
    importe = (mission / "jeux" / "client" / "cases.jsonl").read_text(encoding="utf-8")
    assert "Durand" not in importe  # le deuxième nom est bien pseudonymisé : la liste est lue
    # FAILLE : le premier nom de la liste reste en clair dans le jeu stocké.
    assert "Bérénice Canarides" in importe
