"""Défauts du dix-neuvième tour (éclaireurs A et B), gelés."""

from pathlib import Path

import pytest
from aide_mission import CAS, importe
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.cli_mission import activer
from evalab.config import activer_mission, load_config
from evalab.core.models import Case
from evalab.core.scoring import exact_answer, exact_scores, matches_number, numbers
from evalab.providers import testing

RACINE = Path(__file__).resolve().parent.parent


def _cli(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), repr(res.exception)
    return res.exit_code, res.output


def _noms(tmp_path: Path, *noms: str) -> None:
    (tmp_path / "missions" / "acme" / "noms.txt").write_text(
        "".join(n + chr(10) for n in noms), encoding="utf-8"
    )


# --- Éclaireur A --------------------------------------------------------------------------------------


def test_show_et_stats_masquent_un_nom_ajoute_apres_l_import(projet_acme: Path, tmp_path: Path) -> None:
    cas = [c | {"suite": "Dupont SAV"} for c in CAS]
    importe(tmp_path, "client", cas)
    assert _cli("--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge")[0] == 0
    _noms(tmp_path, "Dupont")
    for args in (("show", "last"), ("dataset", "stats", "-d", "client", "--by", "suite")):
        code, sortie = _cli("--mission", "acme", *args)
        assert code == 0, sortie
        assert "dupont" not in sortie.lower(), (args, sortie)


def test_api_masque_un_nom_apres_un_retour_a_la_ligne(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        testing.COMPORTEMENTS, "ligne", lambda r: "Bonjour," + chr(10) + "Dupont vous rappelle."
    )
    importe(tmp_path, "client", CAS)
    assert _cli("--mission", "acme", "run", "mock:ligne", "-d", "client", "--judge", "mock:juge")[0] == 0
    _noms(tmp_path, "Dupont")
    from evalab.api.app import create_app

    activer("acme")
    try:
        client = TestClient(create_app(load_config(None)), base_url="http://localhost")
        texte = client.get("/api/runs/last/cases").text
    finally:
        activer_mission(None)
    assert "Dupont" not in texte, texte


@pytest.mark.parametrize(
    ("nom", "ecrit"),
    [
        ("Hélène Lefèvre", "Helene Lefevre"),
        ("Jean-Pierre Martin", "Jean Pierre Martin"),
        ("Jean-Pierre Martin", "Jean" + chr(0x2011) + "Pierre Martin"),
    ],
)
def test_nom_de_plusieurs_mots_ecrit_autrement(
    projet_acme: Path, tmp_path: Path, nom: str, ecrit: str
) -> None:
    (tmp_path / "missions" / "acme").mkdir(parents=True, exist_ok=True)
    assert CliRunner().invoke(app, ["mission", "init", "acme"]).exit_code in (0, 2)
    activer_mission(None)
    _noms(tmp_path, nom)
    importe(tmp_path, "client", [CAS[0] | {"question": f"Le dossier de {ecrit} est-il ouvert ?"}])
    contenu = "".join(
        p.read_text(encoding="utf-8") for p in (tmp_path / "missions" / "acme").rglob("cases.jsonl")
    )
    assert contenu and ecrit.casefold() not in contenu.casefold(), contenu


# --- Éclaireur B --------------------------------------------------------------------------------------


def _cas(reference: str, **autres: object) -> Case:
    return Case(
        id="c-1",
        suite="s",
        question="Q ?",
        expected="answer",
        reference=reference,
        metrics=["accuracy"],
        **autres,
    )


def test_milliers_separes_par_une_espace_fine() -> None:
    assert numbers("Il y a 1" + chr(0x202F) + "485 habitants.") == [1485.0]


def test_virgule_des_milliers_en_anglais() -> None:
    assert matches_number(1500.0, "It costs $1,500 per year.", "How much?")


@pytest.mark.parametrize(
    ("reference", "reponse"),
    [
        ("9 h", "Nous ouvrons à 9h."),
        ("9 h", "À 9h."),
        ("2 jours", "Comptez deux jours ouvrés."),
        ("2 jours", "Deux jours."),
    ],
)
def test_valeur_ecrite_autrement(reference: str, reponse: str) -> None:
    (score,) = exact_scores(_cas(reference), reponse)
    assert score.value == 1.0
    assert exact_answer(_cas(reference), reponse) is not False


def test_phrase_de_reference_absente_laissee_au_juge() -> None:
    cas = _cas("Le remboursement est versé sous deux semaines sur le compte d'origine")
    (score,) = exact_scores(cas, "Vous serez remboursé dans les quinze jours.")
    assert score.source != "exact", score  # le juge la remplace


def test_readme_ne_dit_pas_etabli_l_effet_v2() -> None:
    texte = (RACINE / "README.md").read_text(encoding="utf-8")
    assert "ne tient plus après Holm" in texte


def test_tarif_inconnu_signale() -> None:
    from evalab.estimation import tarif_inconnu

    span = {"cached": 0, "cost_usd": 0.0, "input_tokens": 100000, "output_tokens": 100000}
    assert tarif_inconnu("openai", "gpt-x", [span], {})
    assert not tarif_inconnu("mock", "echo", [span], {})
