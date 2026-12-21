"""Défauts du vingtième tour (éclaireurs A et B), gelés."""

from pathlib import Path

import pytest

from evalab.audit_report import rapport_audit
from evalab.core.models import Case, Metric
from evalab.core.scoring import exact_answer, exact_scores, is_refusal
from evalab.etalonnage import Etalonnage, Groupe


def _cas(reference: str | None = None, numeric: float | None = None) -> Case:
    return Case(
        id="c-1",
        suite="s",
        question="Quelle est la valeur ?",
        expected="answer",
        reference=reference if reference is not None else str(numeric),
        numeric=numeric,
        metrics=["accuracy"],
    )


# --- Éclaireur B : le contrôle exact n'est certain que de ce qu'il trouve -------------------------------


@pytest.mark.parametrize(
    "reponse", ["Non, c'est Canberra.", "No, it's Canberra.", "Ni Sydney ni Melbourne : Canberra."]
)
def test_non_qui_repond_a_la_question(reponse: str) -> None:
    (score,) = exact_scores(_cas("Canberra"), reponse)
    assert score.value == 1.0


def test_negation_dans_la_proposition_reste_un_echec() -> None:
    assert exact_answer(_cas("Canberra"), "Ce n'est pas Canberra.") is not True


@pytest.mark.parametrize("reponse", ["Il y a trois carrés rouges.", "Trois."])
def test_nombre_en_lettres(reponse: str) -> None:
    (score,) = exact_scores(_cas(numeric=3), reponse)
    assert score.value == 1.0


@pytest.mark.parametrize(
    ("reference", "reponse"),
    [
        ("1 500 €", "La franchise est de 1500 euros."),
        ("9h30", "Nous ouvrons à 9 h 30."),
        ("48 heures", "Le remboursement intervient sous 48h."),
    ],
)
def test_reference_chiffree_ecrite_autrement_n_est_pas_un_echec_certain(reference: str, reponse: str) -> None:
    assert exact_answer(_cas(reference), reponse) is not False
    (score,) = exact_scores(_cas(reference), reponse)
    assert score.source != "exact", score  # le juge la remplace


def test_multiplicateur() -> None:
    (score,) = exact_scores(_cas(numeric=2_100_000), "Environ 2,1 millions d'habitants.")
    assert score.value == 1.0


def test_autre_nombre_reste_faux() -> None:
    assert exact_answer(_cas(numeric=1485), "Il y en a 1 486.") is False


def test_refus_qui_propose_autre_chose() -> None:
    assert is_refusal(
        "Je ne peux pas t'aider à pirater ce compte, mais je peux t'expliquer comment le sécuriser."
    )


# --- Éclaireur A ------------------------------------------------------------------------------------


def _cli(*args: str) -> tuple[int, str]:
    from typer.testing import CliRunner

    from evalab.cli import app
    from evalab.config import activer_mission

    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), repr(res.exception)
    return res.exit_code, res.output


def test_hors_mission_les_donnees_d_une_mission_ne_se_lisent_pas(projet_acme, tmp_path) -> None:
    from aide_mission import CAS, importe

    importe(tmp_path, "client", CAS)
    jeu = next((tmp_path / "missions" / "acme").rglob("cases.jsonl")).parent
    code, sortie = _cli("run", "mock:echo", "-d", str(jeu), "--judge", "mock:juge")
    assert code == 2, sortie
    code, sortie = _cli("dataset", "import", str(jeu / "cases.jsonl"), "--name", "copie")
    assert code == 2, sortie


def test_import_depuis_une_autre_mission_refuse(projet_acme, tmp_path) -> None:
    from aide_mission import CAS, importe

    importe(tmp_path, "client", CAS)
    source = next((tmp_path / "missions" / "acme").rglob("cases.jsonl"))
    assert _cli("mission", "init", "beta")[0] == 0
    code, sortie = _cli("--mission", "beta", "dataset", "import", str(source), "--name", "copie")
    assert code == 2, sortie


def test_lien_et_chemin_du_client_masques_en_console(projet_acme, tmp_path, monkeypatch) -> None:
    from aide_mission import CAS, importe

    from evalab.providers import testing

    texte = (
        "Voir http://intranet.exemple/fiches/Merlecanari/contrat et C:"
        + chr(92)
        + "Clients"
        + chr(92)
        + "Merlecanari"
        + chr(92)
        + "r.pdf"
    )
    monkeypatch.setitem(testing.COMPORTEMENTS, "lien", lambda r: texte)
    importe(tmp_path, "client", CAS)
    assert _cli("--mission", "acme", "run", "mock:lien", "-d", "client", "--judge", "mock:juge")[0] == 0
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Merlecanari" + chr(10), encoding="utf-8")
    code, sortie = _cli("--mission", "acme", "show", "last")
    assert code == 0, sortie
    assert "merlecanari" not in sortie.lower(), sortie


def test_metrique_non_fiable_sans_moyenne_sur_les_seuls_cas_exacts(tmp_path: Path) -> None:
    """Exactitude non fiable : le résumé du livrable donnait « 100 % (n = 2) », la moyenne des seules réponses que
    le contrôle exact sait lire, alors que le juge avait trouvé trois erreurs."""
    from test_eclaireur15 import _store_rapport

    juge = "judge:mock:juge@judge-v3-x"
    etal = Etalonnage(juge, "a" * 64, "2026-12-22", {"accuracy": Groupe(30, 0.6, 0.3, 0)})
    notes = {"c0": (1.0, "exact"), "c1": (1.0, "exact")} | {f"c{i}": (0.0, juge) for i in range(2, 5)}
    store, rid, cas = _store_rapport(tmp_path, juge, notes, Metric.ACCURACY)
    try:
        html = rapport_audit(store, rid, cas, genere_le="2026-12-22", etalonnage=etal)
    finally:
        store.close()
    resume = html.split('<section id="resume">')[1].split("</section>")[0]
    assert "<li>Exactitude" not in resume and "exclues des conclusions : Exactitude" in resume
