"""Import des questions du client (GRILLE A4) : conversations multi-tours et pseudonymisation à l'import."""

import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.dataset import importer
from evalab.dataset import store as dataset_store

RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _sans_mission() -> Iterator[None]:
    yield
    activer_mission(None)


@pytest.mark.grille("A4")
def test_import_multitours(tmp_path: Path) -> None:
    jsonl = tmp_path / "conv.jsonl"
    jsonl.write_text(
        json.dumps(
            {"id": "j1", "turns": ["Mon dossier est le 7731.", "Rappelle-le-moi."], "reference": "7731"}
        )
        + "\n",
        encoding="utf-8",
    )
    csv = tmp_path / "conv.csv"
    csv.write_text(
        "id,question,reference,turns,tours_notes\n"
        "c1,,Madrid,Capitale de l'Italie ? | Et de l'Espagne ?,\n"
        "c2,,Rome,Capitale de l'Italie ? | Et de l'Espagne ?,1\n",
        encoding="utf-8",
    )
    (j1,) = importer.parse_cases(jsonl, "conv")
    assert j1.turns == ["Mon dossier est le 7731.", "Rappelle-le-moi."] and j1.question == "Rappelle-le-moi."
    c1, c2 = importer.parse_cases(csv, "conv")
    assert c1.turns == ["Capitale de l'Italie ?", "Et de l'Espagne ?"] and c1.question == "Et de l'Espagne ?"
    assert c1.tours_a_noter() == [2] and c2.tours_a_noter() == [1]
    # Écrit puis relu à l'identique, conversation comprise.
    importer.write_dataset([j1, c1, c2], tmp_path / "jeu", "conv")
    assert dataset_store.load(tmp_path / "jeu") == [j1, c1, c2]
    # Erreurs signalées avec leur ligne.
    mauvais = tmp_path / "mauvais.csv"
    mauvais.write_text(
        "id,question,turns,tours_notes\nm1,,A ? | B ?,3\nm2,,A ? |  | B ?,\n", encoding="utf-8"
    )
    with pytest.raises(importer.ImportInvalide, match="ligne 2 : tours_notes"):
        importer.parse_cases(mauvais, "m")
    mauvais.write_text("id,question,turns\nm2,,A ? | B ?\nm2,,C ? | D ?\n", encoding="utf-8")
    with pytest.raises(importer.ImportInvalide, match="ligne 3 : identifiant « m2 » déjà vu ligne 2"):
        importer.parse_cases(mauvais, "m")


@pytest.mark.grille("A4")
def test_import_pseudonymise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    projet = tmp_path / "projet"
    projet.mkdir()
    shutil.copytree(RACINE / "prompts", projet / "prompts")
    shutil.copytree(RACINE / "datasets", projet / "datasets")
    shutil.copy(RACINE / "evalab.toml", projet / "evalab.toml")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    mission = tmp_path / "missions" / "acme"
    (mission / "noms.txt").write_text("Bérénice Canarides\n", encoding="utf-8")
    email, tel = "jeanne.canari@exemple-client.fr", "06 12 34 56 78"
    source = tmp_path / "client.csv"
    source.write_text(
        "id,question,reference,context,turns\n"
        f"q1,Écrire à {email} ?,{email},Contact : Bérénice Canarides,\n"
        f"t1,,7731,,Je suis Bérénice Canarides ({tel}). | Mon dossier est le 7731. | Rappelle-le-moi.\n",
        encoding="utf-8",
    )
    res = cli.invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "client"])
    assert res.exit_code == 0, res.output
    ecrit = (mission / "jeux" / "client" / "cases.jsonl").read_text(encoding="utf-8")
    for valeur in (email, tel, "Bérénice", "Canarides"):
        assert valeur not in ecrit, valeur
    q1, t1 = dataset_store.load(mission / "jeux" / "client")
    assert q1.question == "Écrire à [EMAIL-1] ?" and q1.reference == "[EMAIL-1]"
    assert t1.turns[0].startswith("Je suis [NOM-") and "[TEL-1]" in t1.turns[0]
    assert t1.turns[1:] == ["Mon dossier est le 7731.", "Rappelle-le-moi."]
    assert not (projet / "datasets" / "client").exists()
