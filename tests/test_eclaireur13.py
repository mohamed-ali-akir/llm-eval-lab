"""Défauts trouvés par le treizième tour d'éclaireurs (deux moitiés), gelés en tests."""

import json
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace : {res.exception!r}"
    return res.exit_code, res.output


def _campagne(tmp_path: Path, mission: str) -> None:
    source = tmp_path / f"{mission}.jsonl"
    source.write_text(json.dumps({"question": "Délai ?", "reference": "2 jours"}) + "\n", encoding="utf-8")
    assert _invoque("--mission", mission, "dataset", "import", str(source), "--name", "client")[0] == 0
    code, sortie = _invoque("--mission", mission, "run", "mock:echo", "-d", "client", "--judge", "mock:juge")
    assert code in (0, 1), sortie


# --- moitié A


def test_mission_inactive_purgee_a_echeance(projet_acme: Path, tmp_path: Path) -> None:
    """Une campagne échue d'une mission qu'on ne rouvre plus restait en base tant qu'aucune commande ne
    visait cette mission (contrat : « l'outil efface automatiquement »)."""
    _campagne(tmp_path, "acme")
    base = tmp_path / "missions" / "acme" / "evalab.db"
    with sqlite3.connect(base) as c:
        c.execute("UPDATE runs SET created_at = '2020-01-01T00:00:00+00:00'")
    assert _invoque("mission", "init", "beta")[0] == 0
    assert _invoque("mission", "list")[0] == 0  # commande hors mission : purge de toutes les missions
    with sqlite3.connect(base) as c:
        assert c.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_mission_ne_lit_pas_le_jeu_d_une_autre(projet_acme: Path, tmp_path: Path) -> None:
    """`--mission beta run -d <missions>/acme/jeux/client` lisait le jeu d'acme (jetons d'une autre table)."""
    _campagne(tmp_path, "acme")
    assert _invoque("mission", "init", "beta")[0] == 0
    jeu_acme = next((tmp_path / "missions" / "acme" / "jeux").iterdir())
    code, sortie = _invoque(
        "--mission", "beta", "run", "mock:echo", "-d", str(jeu_acme), "--judge", "mock:juge"
    )
    assert code == 2, sortie
    code, sortie = _invoque("--mission", "beta", "gate", "--suite", str(jeu_acme))
    assert code == 2, sortie


def test_evalab_missions_fichier_sans_trace(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EVALAB_MISSIONS qui désigne un fichier : trace FileExistsError à `mission init`."""
    fichier = tmp_path / "pas-un-dossier"
    fichier.write_text("x", encoding="utf-8")
    monkeypatch.setenv("EVALAB_MISSIONS", str(fichier))
    code, sortie = _invoque("mission", "init", "acme2")
    assert code == 2, sortie


def test_restore_symetrique_de_backup_en_mission(projet_acme: Path) -> None:
    """`-m acme backup s.db` écrit dans sauvegardes/ ; `restore s.db` cherchait s.db dans le dossier courant."""
    assert _invoque("--mission", "acme", "backup", "s.db")[0] == 0
    code, sortie = _invoque("--mission", "acme", "restore", "s.db", "--force")
    assert code == 0, sortie


# --- moitié B


def _jeu(projet: Path, reference: str = "R") -> None:
    cas = [
        {"id": f"c{i}", "suite": "s", "question": f"Q{i} ?", "expected": "answer"}
        | {"reference": reference, "metrics": ["accuracy"]}
        for i in range(2)
    ]
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )


def test_calibrate_refuse_un_jeu_reecrit(projet_acme: Path) -> None:
    """`calibrate` renotait une campagne avec un jeu réécrit et écrasait ses notes exactes officielles."""
    _jeu(projet_acme)
    assert _invoque("run", "mock:echo", "--prompt", "assistant-v1")[0] in (0, 1)
    _jeu(projet_acme, reference="Q")
    code, sortie = _invoque("calibrate", "last", "-j", "mock:juge", "--perturb", "0")
    assert code == 2, sortie


@pytest.mark.parametrize(
    "toml", ["<<<<<<< HEAD\nx = 1\n=======\nx = 2\n>>>>>>> autre\n", "[gate]\nthresholds = 5\n"]
)
def test_evalab_toml_fautif_code_2(projet_acme: Path, toml: str) -> None:
    """Conflit git ou [gate] thresholds = 5 : trace Python et code 1, lu comme une régression par la CI."""
    fichier = projet_acme / "evalab.toml"
    fichier.write_text(fichier.read_text(encoding="utf-8") + toml, encoding="utf-8")
    code, sortie = _invoque("gate", "--target", "mock:echo", "--prompt", "assistant-v1")
    assert code == 2, sortie


def test_tarif_incomplet_ne_bloque_pas_la_campagne(projet_acme: Path) -> None:
    """Tarif sans « sortie » : la campagne finie plantait au calcul du coût et restait « running »."""
    fichier = projet_acme / "evalab.toml"
    fichier.write_text(
        fichier.read_text(encoding="utf-8") + '\n[tarifs."openai:gpt-4o-mini"]\nentree = 0.15\n',
        encoding="utf-8",
    )
    code, sortie = _invoque("run", "mock:echo", "--prompt", "assistant-v1")
    assert code in (0, 1), sortie
    with sqlite3.connect(projet_acme / "data" / "evalab.db") as c:
        assert c.execute("SELECT status FROM runs").fetchone()[0] == "done"


def test_liste_des_campagnes_relit_le_jeu_avec_son_empreinte(projet_acme: Path, tmp_path: Path) -> None:
    """Jeu de mission importé sous le nom « v1 » (comme le jeu du projet) : `/api/runs` relisait le jeu du
    projet (par_suite différent du détail)."""
    from fastapi.testclient import TestClient

    from evalab.api.app import create_app
    from evalab.config import EspaceMission, load_config
    from evalab.mission import charger_mission

    source = tmp_path / "faq.jsonl"
    source.write_text(json.dumps({"suite": "faq", "question": "Délai ?", "reference": "2 jours"}) + "\n")
    assert _invoque("--mission", "acme", "dataset", "import", str(source), "--name", "v1")[0] == 0
    code, sortie = _invoque("--mission", "acme", "run", "mock:echo", "-d", "v1", "--judge", "mock:juge")
    assert code in (0, 1), sortie
    m = charger_mission("acme")
    activer_mission(EspaceMission(m.nom, m.db, m.cassettes, m.jeux, m.baselines, m.exports, m.langue))
    try:
        client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
        liste = client.get("/api/runs").json()[0]
        detail = client.get(f"/api/runs/{liste['id']}").json()
    finally:
        activer_mission(None)
    assert liste["par_suite"] == detail["par_suite"]
