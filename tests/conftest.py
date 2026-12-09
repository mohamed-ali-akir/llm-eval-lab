from pathlib import Path

import pytest

from evalab.core.models import Case, Expected, Metric
from evalab.store.db import Store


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
