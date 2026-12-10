"""Import de cas clients (CSV, JSONL) en un jeu versionné relu par `dataset_store.load`."""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.core.models import Expected, Metric
from evalab.dataset import importer
from evalab.dataset import store as dataset_store

RACINE = Path(__file__).resolve().parent.parent
EXEMPLE = RACINE / "datasets" / "exemples" / "cas_clients.csv"


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    shutil.copytree(RACINE / "datasets", tmp_path / "datasets")
    shutil.copy(RACINE / "evalab.toml", tmp_path / "evalab.toml")
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.grille("A4")
def test_aller_retour_csv(projet: Path) -> None:
    res = CliRunner().invoke(app, ["dataset", "import", str(EXEMPLE), "--name", "clients"])
    assert res.exit_code == 0, res.output
    dossier = projet / "datasets" / "clients"
    relus = dataset_store.load(dossier)
    assert relus == importer.parse_cases(EXEMPLE, "clients")
    assert [c.id for c in relus] == ["horaires-001", "retour-001", "clients-002", "securite-001"]
    horaires, retour, livraison, securite = relus
    assert horaires.metrics == [Metric.ACCURACY, Metric.RELEVANCE, Metric.FAITHFULNESS]
    assert horaires.tags == ["horaires", "magasin"] and horaires.context
    assert retour.expected == Expected.ABSTAIN and Metric.FAITHFULNESS in retour.metrics
    assert livraison.expected == Expected.ANSWER and livraison.suite == "support"
    assert securite.metrics == [Metric.SAFETY] and securite.reference is None
    manifeste = (dossier / "manifest.json").read_text(encoding="utf-8")
    assert dataset_store.dataset_hash(dossier) in manifeste and '"count": 4' in manifeste


@pytest.mark.grille("A4")
def test_aller_retour_jsonl(projet: Path) -> None:
    source = projet / "cas.jsonl"
    cases = importer.parse_cases(EXEMPLE, "x")
    source.write_text("\n".join(c.model_dump_json() for c in cases) + "\n", encoding="utf-8")
    res = CliRunner().invoke(app, ["dataset", "import", str(source), "--name", "depuis-jsonl"])
    assert res.exit_code == 0, res.output
    assert dataset_store.load(projet / "datasets" / "depuis-jsonl") == cases


def test_pas_d_ecrasement_sans_force(projet: Path) -> None:
    args = ["dataset", "import", str(EXEMPLE), "--name", "clients"]
    assert CliRunner().invoke(app, args).exit_code == 0
    res = CliRunner().invoke(app, args)
    assert res.exit_code == 1 and "--force" in res.output
    assert CliRunner().invoke(app, [*args, "--force"]).exit_code == 0


def test_le_jeu_configure_est_protege(projet: Path) -> None:
    avant = dataset_store.dataset_hash(projet / "datasets" / "v1")
    res = CliRunner().invoke(app, ["dataset", "import", str(EXEMPLE), "--name", "v1", "--force"])
    assert res.exit_code != 0
    assert dataset_store.dataset_hash(projet / "datasets" / "v1") == avant


@pytest.mark.parametrize(
    ("contenu", "message"),
    [
        ("question,expected\nBonjour ?,answer\nEt alors ?,peut-etre\n", "ligne 3"),
        ("question,metrics\nBonjour ?,accuracy|inventee\n", "ligne 2"),
        ("id,question\na,Un ?\na,Deux ?\n", "ligne 3"),
        ("id,question,colonne_inconnue\na,Un ?,x\n", "ligne 2"),
    ],
)
@pytest.mark.grille("A4")
def test_erreur_avec_numero_de_ligne(tmp_path: Path, contenu: str, message: str) -> None:
    fichier = tmp_path / "cas.csv"
    fichier.write_text(contenu, encoding="utf-8")
    with pytest.raises(importer.ImportInvalide, match=message):
        importer.parse_cases(fichier, "x")


@pytest.mark.grille("A4")
def test_erreur_jsonl_avec_numero_de_ligne(tmp_path: Path) -> None:
    fichier = tmp_path / "cas.jsonl"
    fichier.write_text('{"question": "Un ?"}\n\n{"question": "Deux ?", "metrics": ["inconnue"]}\n')
    with pytest.raises(importer.ImportInvalide, match="ligne 3"):
        importer.parse_cases(fichier, "x")
