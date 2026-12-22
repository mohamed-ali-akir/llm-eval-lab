import json
import shutil
from pathlib import Path

import pytest

from evalab.core.models import Expected
from evalab.core.selection import select_cases
from evalab.dataset import store as ds

RACINE = Path(__file__).resolve().parent.parent


def _copie_des_images(dossier: Path) -> Path:
    shutil.copytree(RACINE / "datasets" / "v1" / "images", dossier / "images")
    return dossier


def test_jeu_versionne_a_jour_et_deterministe(tmp_path: Path) -> None:
    """Le jeu commité doit correspondre au générateur : sinon, `evalab dataset build` puis commit. Les images
    commitées font foi (les cassettes en dépendent) : le manifeste porte leur empreinte."""
    ds.build(_copie_des_images(tmp_path))
    v1 = RACINE / "datasets" / "v1"
    assert (tmp_path / "cases.jsonl").read_bytes() == (v1 / "cases.jsonl").read_bytes()
    assert json.loads((v1 / "manifest.json").read_text(encoding="utf-8"))["hash"] == ds.dataset_hash(v1)
    images = {p.name for p in (v1 / "images").glob("*.png")}
    assert images == {Path(c.image).name for c in ds.load(v1) if c.image}


def test_build_sans_les_images_figees_est_refuse(tmp_path: Path) -> None:
    with pytest.raises(ds.ImagesAbsentes, match="100 image"):
        ds.build(tmp_path)
    assert not (tmp_path / "cases.jsonl").exists()


def test_volume_et_couverture() -> None:
    cases = ds.load(RACINE / "datasets" / "v1")
    stats = ds.stats(cases)
    assert stats["total"] >= 400
    assert stats["avec image"] >= 80
    assert {c.expected for c in cases} == set(Expected)
    assert all(c.metrics for c in cases)
    assert all((RACINE / "datasets" / "v1" / c.image).exists() for c in cases if c.image)


def test_cas_numeriques_coherents() -> None:
    for c in ds.load(RACINE / "datasets" / "v1"):
        if c.numeric is not None:
            assert c.reference is not None and float(c.reference) == c.numeric, c.id


def test_selection_stratifiee_reproductible() -> None:
    cases = ds.load(RACINE / "datasets" / "v1")
    a = select_cases(cases, per_suite=3, seed=1)
    b = select_cases(cases, per_suite=3, seed=1)
    assert [c.id for c in a] == [c.id for c in b]
    assert len(a) == 3 * len({c.suite for c in cases})
    assert {c.suite for c in select_cases(cases, suites=["vision"])} == {"vision"}


def test_fins_de_ligne_unix(tmp_path: Path) -> None:
    """Sous Windows, write_text écrit CRLF par défaut : l'empreinte différerait de celle de la CI Linux."""
    ds.build(_copie_des_images(tmp_path))
    assert b"\r" not in (tmp_path / "cases.jsonl").read_bytes()
