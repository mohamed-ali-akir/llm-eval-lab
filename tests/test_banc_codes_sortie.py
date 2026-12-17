"""Banc mesuré des codes de sortie : chaque relecture trouvait une commande qui, sur une faute de
configuration, sortait en trace Python (code 1, lu comme « régression » par la CI du client) au lieu du code
2 (« impossible de conclure »). Le banc croise les commandes et les fautes courantes ; il exige un code 2 et
un message, jamais une exception. Une commande ou une faute nouvelle s'ajoute ici."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission

FAUTES: dict[str, list[str]] = {
    # commande + arguments de la faute
    "run cible inconnue": ["run", "inconnu:modele"],
    "run cible http absente": ["run", "http:absent"],
    "run prompt absent": ["run", "mock:echo", "--prompt", "absent"],
    "run jeu absent": ["run", "mock:echo", "-d", "absent"],
    "run juge inconnu": ["run", "mock:echo", "--judge", "inconnu:juge"],
    "resume campagne inconnue": ["resume", "20990101-000000-ffffff"],
    "score campagne inconnue": ["score", "20990101-000000-ffffff", "--judge", "mock:juge"],
    "report campagne inconnue": ["report", "20990101-000000-ffffff"],
    "audit-report campagne inconnue": ["audit-report", "20990101-000000-ffffff"],
    "show campagne inconnue": ["show", "20990101-000000-ffffff"],
    "traces campagne inconnue": ["traces", "20990101-000000-ffffff"],
    "compare campagne inconnue": ["compare", "20990101-000000-ffffff", "20990101-000000-eeeeee"],
    "import fichier absent": ["dataset", "import", "absent.jsonl", "--name", "x"],
    "import format inconnu": ["dataset", "import", "evalab.toml", "--name", "x"],
    "gate prompt absent": ["gate", "--target", "mock:echo", "--judge", "mock:juge", "--prompt", "absent"],
    "gate cible inconnue": ["gate", "--target", "http:inconnu", "--judge", "mock:juge"],
    "gate juge inconnu": ["gate", "--target", "mock:echo", "--judge", "inconnu:juge"],
    "gate référence hors dossier": [
        "gate",
        "--target",
        "mock:echo",
        "--judge",
        "mock:juge",
        "--reference",
        "../x",
    ],
}


@pytest.mark.parametrize("mission", [False, True], ids=["projet", "mission"])
@pytest.mark.parametrize("faute", list(FAUTES))
def test_faute_de_configuration_code_2(projet_acme: Path, faute: str, mission: bool) -> None:
    args = (["--mission", "acme"] if mission else []) + FAUTES[faute]
    res = CliRunner().invoke(app, args)
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), (
        f"trace Python : {res.exception!r}\n{res.output}"
    )
    assert res.exit_code == 2, res.output
    assert res.output.strip(), "code 2 sans message"
