"""Un test ne dépend pas de la machine qui l'a écrit : aucun chemin absolu vers un dossier personnel (un test
copié depuis une relecture locale cassait la CI, tour 8)."""

import re
from pathlib import Path

TESTS = Path(__file__).resolve().parent
CHEMIN_PERSONNEL = re.compile(r"[A-Za-z]:[/\\]+Users[/\\]+\w+[/\\]|/(?:home|Users)/\w{2,}/\w")


def test_aucun_chemin_personnel_dans_les_tests() -> None:
    fautifs = [
        p.relative_to(TESTS).as_posix()
        for p in TESTS.rglob("*.py")
        if p != Path(__file__).resolve() and CHEMIN_PERSONNEL.search(p.read_text(encoding="utf-8"))
    ]
    assert not fautifs, (
        f"chemin absolu de la machine locale : {fautifs} (utiliser Path(__file__) ou tmp_path)"
    )
