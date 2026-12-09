from pathlib import Path

from PIL import Image, ImageChops

from evalab.core.models import Expected
from evalab.core.selection import select_cases
from evalab.dataset import store as ds

RACINE = Path(__file__).resolve().parent.parent


def _ecart_pixels(a: Path, b: Path) -> float:
    """Part des pixels qui diffèrent nettement (l'anticrénelage des polices varie selon FreeType)."""
    ia, ib = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
    assert ia.size == ib.size
    diff = ImageChops.difference(ia, ib).convert("L").point(lambda v: 255 if v > 64 else 0)
    return diff.histogram()[255] / (ia.size[0] * ia.size[1])


def test_jeu_versionne_a_jour_et_deterministe(tmp_path: Path) -> None:
    """Le jeu commité doit correspondre au générateur : sinon, `evalab dataset build` puis commit.

    Le texte est comparé à l'octet près. Les images commitées font foi (les cassettes en dépendent) ; une
    régénération sur une autre machine peut différer de quelques pixels de police, pas davantage.
    """
    ds.build(tmp_path)
    v1 = RACINE / "datasets" / "v1"
    assert (tmp_path / "cases.jsonl").read_bytes() == (v1 / "cases.jsonl").read_bytes()
    images = sorted(p.name for p in (v1 / "images").glob("*.png"))
    assert images == sorted(p.name for p in (tmp_path / "images").glob("*.png"))
    pires = max(_ecart_pixels(v1 / "images" / n, tmp_path / "images" / n) for n in images)
    assert pires < 0.01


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
    ds.build(tmp_path)
    assert b"\r" not in (tmp_path / "cases.jsonl").read_bytes()
