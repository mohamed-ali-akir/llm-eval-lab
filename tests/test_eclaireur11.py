"""Défauts trouvés par le onzième tour d'éclaireurs (deux moitiés), gelés en tests."""

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.pseudo import FICHIER_TABLE, Pseudonymiseur


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace : {res.exception!r}"
    return res.exit_code, res.output


def _cas(i: int, suite: str = "s") -> dict[str, object]:
    return {"id": f"c{i}", "suite": suite, "question": f"Q{i} ?", "reference": "R", "metrics": ["relevance"]}


def _juge(monkeypatch: pytest.MonkeyPatch, nom: str = "juge", rate: str | None = None) -> None:
    from evalab.providers import testing

    def juge(r: object) -> str:
        user = str(getattr(r, "user", ""))
        return (
            "pas du json" if rate is not None and rate in user else '{"raisonnement": "ok", "relevance": 1}'
        )

    monkeypatch.setitem(testing.COMPORTEMENTS, nom, juge)


@pytest.fixture
def mission_active(projet_acme: Path) -> Iterator[None]:
    from evalab.config import EspaceMission
    from evalab.mission import charger_mission

    m = charger_mission("acme")
    activer_mission(EspaceMission(m.nom, m.db, m.cassettes, m.jeux, m.baselines, m.exports, m.langue))
    try:
        yield
    finally:
        activer_mission(None)


# --- moitié A


@pytest.mark.parametrize(
    ("nom", "contenu"),
    [
        ("faq.csv", "question,reference\nQuelle est l'adresse, svp ?,12 rue X\n"),
        ("faq.jsonl", '{"turns": {"a": "b"}, "reference": "R"}\n'),
    ],
)
def test_import_ligne_malformee_code_2(projet_acme: Path, tmp_path: Path, nom: str, contenu: str) -> None:
    """Virgule hors guillemets dans un CSV (champ en trop) : trace AttributeError ; « turns » en objet : trace
    KeyError. L'import doit signaler la ligne en code 2."""
    source = tmp_path / nom
    source.write_text(contenu, encoding="utf-8")
    code, sortie = _invoque("--mission", "acme", "dataset", "import", str(source), "--name", "faq")
    assert code == 2, sortie
    assert "ligne " in sortie, sortie


def test_purge_before_vide_les_sauvegardes(projet_acme: Path, tmp_path: Path) -> None:
    """Campagne restée dans une sauvegarde seule (backup, restore d'une plus ancienne) : `purge --before` ne
    la retirait pas, `restore` la ramenait."""
    from aide_mission import CAS, campagne, importe

    importe(tmp_path, "faq", CAS)
    assert _invoque("--mission", "acme", "backup", "b0.db")[0] == 0
    campagne("faq")
    assert _invoque("--mission", "acme", "backup", "b1.db")[0] == 0
    sauvegardes = tmp_path / "missions" / "acme" / "sauvegardes"
    assert _invoque("--mission", "acme", "restore", str(sauvegardes / "b0.db"), "--force")[0] == 0
    code, sortie = _invoque("--mission", "acme", "purge", "--before", "2099-01-01")
    assert code == 0, sortie
    with sqlite3.connect(sauvegardes / "b1.db") as base:
        assert base.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


@pytest.mark.parametrize("balisage", [True, False])
def test_livrable_chevrons_du_texte_ne_protegent_rien(tmp_path: Path, balisage: bool) -> None:
    """« délai < 48 h … Menu > Compte » était pris pour une balise : tout l'entre-deux sortait en clair du
    tableau de bord (JSON) et d'un livrable."""
    pseudo = Pseudonymiseur(tmp_path / FICHIER_TABLE, ["Dupont"])
    texte = '{"q": "délai < 48 h", "id": "dupont-001", "r": "Menu > Compte"}'
    assert "dupont" not in pseudo.livrable(texte, balisage=balisage).lower()


def test_elagage_garde_les_jetons_des_noms_de_jeux(projet_acme: Path, tmp_path: Path) -> None:
    """Après `purge --run`, la table perdait « dupont » (cité seulement par le dossier jeux/[NOM-1]-faq) :
    « durand » reprenait [NOM-1] et « durand-faq » retombait sur le jeu de Dupont."""

    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\nDurand\n", encoding="utf-8")
    source = tmp_path / "source.jsonl"  # nom neutre : seul le dossier du jeu cite le jeton
    for nom, question in (("dupont-faq", "Délai ?"), ("durand-faq", "Autre question ?")):
        source.write_text(json.dumps({**_cas(1), "question": question}) + "\n", encoding="utf-8")
        code, sortie = _invoque("--mission", "acme", "dataset", "import", str(source), "--name", nom)
        assert code == 0, sortie
        if nom == "dupont-faq":
            assert _invoque("--mission", "acme", "run", "mock:echo", "-d", nom, "--judge", "mock:juge")[
                0
            ] in (0, 1)
            assert _invoque("--mission", "acme", "purge", "--run", "last")[0] == 0
    jeux = sorted(p.name for p in (tmp_path / "missions" / "acme" / "jeux").iterdir() if p.is_dir())
    assert len(jeux) == 2, jeux
    code, sortie = _invoque(
        "--mission", "acme", "run", "mock:echo", "-d", "dupont-faq", "--judge", "mock:juge"
    )
    assert code in (0, 1), sortie


# --- moitié B


def _jeu(projet: Path, n: int, question: str = "Q{i} ?") -> None:
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(
            json.dumps({"id": f"c{i}", "suite": "s", "question": question.format(i=i), "expected": "answer"})[
                :-1
            ]
            + ', "reference": "R", "metrics": ["relevance"]}\n'
            for i in range(n)
        ),
        encoding="utf-8",
    )


def test_juge_non_officiel_ne_cache_pas_les_cas_sans_note(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Une renotation ratée par un autre juge (gardé hors des taux) effaçait l'avertissement « 1 cas sans
    note du juge »."""
    _jeu(projet_acme, 4)
    _juge(monkeypatch, rate="Q1 ?")
    _juge(monkeypatch, "juge2", rate="Q2 ?")
    assert _invoque("run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1")[0] == 1
    _invoque("score", "last", "--judge", "mock:juge2")
    assert _invoque("audit-report", "last", "--out", "r.html")[0] == 0
    assert "1 cas sans note du juge" in (projet_acme / "r.html").read_text(encoding="utf-8")


def test_relecture_ecarte_les_cas_changes(projet_acme: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Après changement d'une question, `review` la montrait à côté de l'ancienne réponse et rattachait le
    verdict humain à la nouvelle question ; le tableau de bord aussi. Les cas changés sont écartés, un cas
    ajouté n'empêche rien."""
    from evalab.api.app import create_app

    _jeu(projet_acme, 2)
    _juge(monkeypatch)
    assert _invoque("run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1")[0] == 0
    _jeu(projet_acme, 3, question="Nouvelle question {i} ?")
    code, sortie = _invoque("review", "last", "-n", "1")
    assert code == 0, sortie
    assert "2 cas ont changé" in sortie and "Rien à relire" in sortie, sortie
    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    assert client.get("/api/runs/last/review-queue").json() == []
    reponse = client.post(
        "/api/reviews",
        json={"case_id": "c0", "response": "Q0 ?", "metric": "relevance", "value": 1, "reviewer": "x"},
    )
    assert reponse.status_code == 409, reponse.text


@pytest.mark.parametrize(("metrique", "note"), [("pertinence", 1), ("relevance", 5)])
def test_labels_import_valide_metrique_et_note(projet_acme: Path, metrique: str, note: float) -> None:
    """Métrique inconnue : trace ValueError à l'audit-report ; note 5 : « Pertinence : 500 % »."""
    cfg = load_config(projet_acme)
    cfg.dossier_exports.mkdir(parents=True, exist_ok=True)
    ligne = {"case_id": "c0", "response": "R", "metric": metrique, "value": note, "reviewer": "x"}
    (cfg.dossier_exports / "reviews.jsonl").write_text(json.dumps(ligne) + "\n", encoding="utf-8")
    code, sortie = _invoque("labels", "import")
    assert code == 2, sortie


def test_reference_de_mission_sur_jeu_pseudonymise(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Jeu « dupont-faq » rangé sous « [NOM-1]-faq » : `gate` concluait, l'API retombait sur le jeu du projet
    et répondait 409 « le jeu de données a changé »."""
    from aide_mission import importe

    from evalab.api.app import create_app

    toml = projet_acme / "evalab.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + "\n[gate]\nper_suite = 10\n", encoding="utf-8")
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    importe(tmp_path, "dupont-faq", [_cas(i) for i in range(12)])
    _juge(monkeypatch)
    porte = [
        "--mission",
        "acme",
        "gate",
        "--target",
        "mock:echo",
        "--judge",
        "mock:juge",
        "--suite",
        "dupont-faq",
    ]
    code, sortie = _invoque(*porte, "--prompt", "assistant-v1", "--update-baseline")
    assert code == 0, sortie
    code, sortie = _invoque(*porte, "--prompt", "assistant-v1")
    assert code == 0, sortie
    with sqlite3.connect(tmp_path / "missions" / "acme" / "evalab.db") as base:
        run = str(base.execute("SELECT id FROM runs ORDER BY created_at DESC LIMIT 1").fetchone()[0])
    from evalab.config import EspaceMission
    from evalab.mission import charger_mission

    m = charger_mission("acme")
    activer_mission(EspaceMission(m.nom, m.db, m.cassettes, m.jeux, m.baselines, m.exports, m.langue))
    try:
        client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
        reponse = client.get(f"/api/compare?a=reference&b={run}")
    finally:
        activer_mission(None)
    assert reponse.status_code == 200, reponse.text
    assert reponse.json()["decision"]["passed"] is True
