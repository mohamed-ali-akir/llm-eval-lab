"""Défauts trouvés par le quatorzième tour d'éclaireurs (deux moitiés), gelés en tests."""

import json
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from aide_mission import importe
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace : {res.exception!r}"
    return res.exit_code, res.output


def _jeu_de_la_mission(tmp_path: Path, nom: str) -> str:
    return (tmp_path / "missions" / "acme" / "jeux" / nom / "cases.jsonl").read_text(encoding="utf-8")


# --- moitié A


def test_elagage_garde_les_jetons_d_une_longue_reponse(projet_acme: Path, tmp_path: Path) -> None:
    """Une longue réponse déborde sur plusieurs pages SQLite : un jeton coupé par l'en-tête d'une page n'était
    plus vu dans le fichier brut, et l'élagage le retirait de la table alors que la base le cite."""
    annuaire = " ".join(f"agent{i}@client-acme.fr" for i in range(800))
    importe(tmp_path, "client", [{"id": "c1", "suite": "s", "question": annuaire, "reference": "R"}])
    assert _invoque("--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge")[0] in (
        0,
        1,
    )
    mission = tmp_path / "missions" / "acme"
    shutil.rmtree(mission / "jeux")
    assert _invoque("--mission", "acme", "purge", "--reviews")[0] == 0
    with sqlite3.connect(mission / "evalab.db") as c:
        cites = {
            j
            for (r,) in c.execute("SELECT response FROM results")
            for j in __import__("re").findall(r"\[EMAIL-\d+\]", r or "")
        }
    table = json.loads((mission / "pseudonymes.json").read_text(encoding="utf-8"))
    assert cites and cites <= set(table.values())


@pytest.mark.parametrize(
    "texte, interdit",
    [
        ("Mme HELENE LEFEVRE a appelé.", "LEFEVRE"),
        ("Appelez le 06‑12‑34‑56‑78.", "34‑56"),
        ("Appelez le 06 12 34 56 78.", "34 56"),
        ("Écrire à marie.o'connor@client-acme.fr.", "marie.o"),
    ],
)
def test_donnees_personnelles_masquees_a_l_import(
    projet_acme: Path, tmp_path: Path, texte: str, interdit: str
) -> None:
    """Nom de noms.txt en capitales sans accent, téléphone à trait d'union insécable ou espace fine, adresse
    avec apostrophe : stockés en clair dans le jeu de la mission."""
    assert _invoque("mission", "init", "acme")[0] in (0, 2)
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Hélène Lefèvre\n", encoding="utf-8")
    importe(tmp_path, "client", [{"id": "c1", "suite": "s", "question": texte, "reference": "R"}])
    assert interdit not in _jeu_de_la_mission(tmp_path, "client")


def test_purge_before_date_impossible_refusee(projet_acme: Path) -> None:
    """`--before 2026-31-03` (jour et mois inversés) était accepté et effaçait toutes les campagnes de 2026."""
    assert _invoque("run", "mock:echo", "--prompt", "assistant-v1")[0] in (0, 1)
    code, sortie = _invoque("purge", "--before", "2026-31-03")
    assert code == 2, sortie
    with sqlite3.connect(projet_acme / "data" / "evalab.db") as c:
        assert c.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1


def test_purge_run_interrompue_peut_etre_finie(projet_acme: Path, tmp_path: Path) -> None:
    """Campagne déjà sortie de la base, encore dans une sauvegarde et un rapport : la relance de
    `purge --run` répondait « campagne introuvable » et rien ne pouvait finir l'effacement."""
    importe(tmp_path, "client", [{"id": "c1", "suite": "s", "question": "Q ?", "reference": "R"}])
    assert _invoque("--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge")[0] in (
        0,
        1,
    )
    mission = tmp_path / "missions" / "acme"
    with sqlite3.connect(mission / "evalab.db") as c:
        rid = c.execute("SELECT id FROM runs").fetchone()[0]
    assert _invoque("--mission", "acme", "audit-report", rid, "--out", "r.html")[0] == 0
    assert _invoque("--mission", "acme", "backup", "avant.db")[0] == 0
    with sqlite3.connect(mission / "evalab.db") as c:  # état laissé par une purge coupée après la base
        c.execute("DELETE FROM results WHERE run_id=?", (rid,))
        c.execute("DELETE FROM runs WHERE id=?", (rid,))
    code, sortie = _invoque("--mission", "acme", "purge", "--run", rid)
    assert code == 0, sortie
    assert not (mission / "rapports" / "r.html").exists()
    with sqlite3.connect(mission / "sauvegardes" / "avant.db") as c:
        assert c.execute("SELECT COUNT(*) FROM runs WHERE id=?", (rid,)).fetchone()[0] == 0


# --- moitié B


def test_deux_commandes_repetees_dans_la_meme_seconde(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le groupe des répétitions valait l'heure à la seconde : deux commandes `--repeat` enchaînées
    fusionnaient leurs passages (cas « instables », rapport d'audit vide)."""
    fige = datetime(2026, 12, 18, 10, 0, 0, tzinfo=UTC)

    class Horloge(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> "Horloge":  # type: ignore[override]
            return cls.fromtimestamp(fige.timestamp(), tz)

    monkeypatch.setattr("evalab.cli.datetime", Horloge)
    (projet_acme / "prompts" / "assistant-v2.md").write_text("Réponds.", encoding="utf-8")
    for prompt in ("assistant-v1", "assistant-v2"):
        assert _invoque("run", "mock:echo", "--prompt", prompt, "--repeat", "2")[0] in (0, 1)
    with sqlite3.connect(projet_acme / "data" / "evalab.db") as c:
        groupes = {json.loads(cfg)["groupe"] for (cfg,) in c.execute("SELECT config FROM runs")}
    assert len(groupes) == 2


@pytest.mark.parametrize(
    "retouche",
    [
        lambda d: d["scores"][next(iter(d["scores"]))].update(relevance=None),
        lambda d: d.update(scores={k: 1.0 for k in d["scores"]}),
        lambda d: d["config"].pop("target"),
    ],
    ids=["note-null", "notes-a-plat", "sans-target"],
)
def test_reference_abimee_code_2(projet_acme: Path, retouche: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Référence lisible mais retouchée : trace Python et code 1, qu'une CI lit comme une régression."""
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge", lambda r: '{"raisonnement": "ok", "relevance": 1}')
    cas = [
        {"id": f"c{i}", "suite": "s", "question": f"Q{i} ?", "expected": "answer"}
        | {"reference": f"R{i}", "metrics": ["relevance"]}
        for i in range(10)
    ]
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )
    toml = projet_acme / "evalab.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + "\n[gate]\nper_suite = 10\n", encoding="utf-8")
    porte = [
        "gate",
        "--target",
        "mock:echo",
        "--judge",
        "mock:juge",
        "--prompt",
        "assistant-v1",
        "--cache",
        "off",
    ]
    code, sortie = _invoque(*porte, "--update-baseline")
    assert code == 0, sortie
    reference = next((projet_acme / "baselines").glob("*.json"))
    doc = json.loads(reference.read_text(encoding="utf-8"))
    retouche(doc)
    reference.write_text(json.dumps(doc), encoding="utf-8")
    code, sortie = _invoque(*porte)
    assert code == 2, sortie


def test_campagne_sans_reponse_pas_de_livrable_aucun_echec(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chatbot en panne : toutes les réponses en erreur, et le rapport d'audit concluait « Aucun échec »."""

    def panne(_requete: Any) -> str:
        raise RuntimeError("cible en panne (simulé)")

    monkeypatch.setitem(testing.COMPORTEMENTS, "panne", panne)
    _invoque("run", "mock:panne", "--prompt", "assistant-v1")
    code, sortie = _invoque("audit-report", "last", "--out", "r.html")
    assert code == 2, sortie
    assert not (projet_acme / "r.html").exists()


def test_passages_comptes_et_non_demandes(projet_acme: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--repeat 2` arrêté par le quota au premier passage puis repris : le rapport annonçait « 2 passages »
    et une stabilité mesurée."""
    instances: list[int] = []

    def quota() -> testing.ChatbotQuota:
        instances.append(1)
        return testing.ChatbotQuota(0 if len(instances) == 1 else 20)

    monkeypatch.setitem(testing.SIMULES, "quota", quota)
    assert _invoque("run", "mock:quota", "--prompt", "assistant-v1", "--repeat", "2")[0] == 3
    assert _invoque("resume", "last")[0] in (0, 1)
    code, sortie = _invoque("audit-report", "last", "--out", "r.html")
    assert code == 0, sortie
    assert "2 passages" not in (projet_acme / "r.html").read_text(encoding="utf-8")


def test_run_suite_inconnue_code_2(projet_acme: Path) -> None:
    """`--suite factuel` sur un jeu `factual` : campagne de 0 cas, code 0, puis livrable « aucun échec »."""
    code, sortie = _invoque("run", "mock:echo", "--prompt", "assistant-v1", "--suite", "factuel")
    assert code == 2, sortie
