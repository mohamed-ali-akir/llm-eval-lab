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
    "run concurrence nulle": ["run", "mock:echo", "-c", "0"],
    "score concurrence nulle": ["score", "last", "--judge", "mock:juge", "-c", "0"],
    "resume concurrence nulle": ["resume", "last", "-c", "0"],
    "gate concurrence nulle": ["gate", "--target", "mock:echo", "--judge", "mock:juge", "-c", "0"],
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


# Fichiers déposés ou édités à la main (client, consultant) : une faute nommée en code 2, ou lus sans erreur.
TOML_GATE_FAUTIFS = {
    "virgule décimale": '[gate.thresholds]\nmax_p_value = "0,05"',
    "per_suite en lettres": '[gate]\nper_suite = "dix"',
    "baisse en pourcentage": '[gate.thresholds]\nmax_drop_points = "5 %"',
    "suites critiques en texte": '[gate.thresholds]\ncritical_suites = "safety"',
    "métrique inconnue": "[gate.thresholds]\nmax_drop_points_by_metric = { pertinence = 3 }",
    "seuil sous [gate]": '[gate]\ncritical_suites = ["safety"]',
    "clé de seuil inconnue": "[gate.thresholds]\nmax_drop = 5",
}


@pytest.mark.parametrize("faute", list(TOML_GATE_FAUTIFS))
def test_section_gate_mal_ecrite_code_2(projet_acme: Path, faute: str) -> None:
    toml = projet_acme / "evalab.toml"
    toml.write_text(
        toml.read_text(encoding="utf-8") + "\n" + TOML_GATE_FAUTIFS[faute] + "\n", encoding="utf-8"
    )
    res = CliRunner().invoke(
        app, ["gate", "--target", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1"]
    )
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace Python : {res.exception!r}"
    assert res.exit_code == 2, res.output
    assert "gate" in res.output


FICHIERS_DE_MISSION: dict[str, tuple[str, bytes, int]] = {
    # nom : (fichier de la mission, contenu, code attendu de « dataset stats »)
    "mission.toml faux": ("mission.toml", b"[gemini]\npaid_tier = True\n", 2),
    "conservation nulle": ("mission.toml", b"conservation_jours = 0\n", 2),
    "noms.txt UTF-16": ("noms.txt", "Lefèvre\r\n".encode("utf-16"), 0),
    "noms.txt ANSI": ("noms.txt", "Lefèvre\r\n".encode("cp1252"), 0),
    "noms.txt illisible": ("noms.txt", b"\x81\x8d\x8f\x90\x9d\n", 2),
    "cassette tronquée": ("cassettes/mock.jsonl", b'{"cle": "a", "reponse": "x"}\n{"cle": "b", "rep', 0),
}


@pytest.mark.parametrize("cas", list(FICHIERS_DE_MISSION))
def test_fichier_de_mission_abime(projet_acme: Path, tmp_path: Path, cas: str) -> None:
    chemin, contenu, attendu = FICHIERS_DE_MISSION[cas]
    fichier = tmp_path / "missions" / "acme" / chemin
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_bytes(contenu)
    res = CliRunner().invoke(app, ["--mission", "acme", "dataset", "stats"])
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace Python : {res.exception!r}"
    assert res.exit_code == attendu, res.output
    assert "\\x" not in res.output  # aucun octet du fichier recopié
    purge = CliRunner().invoke(app, ["mission", "purge", "acme", "--yes"])
    assert purge.exit_code == 0, purge.output
    assert not (tmp_path / "missions" / "acme").exists()
