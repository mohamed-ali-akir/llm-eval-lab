"""Défauts trouvés par le dixième tour d'éclaireurs (deux moitiés), gelés en tests."""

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


def _contenu(dossier: Path) -> str:
    return "\n".join(
        p.as_posix() + "\n" + p.read_text(encoding="utf-8", errors="replace")
        for p in dossier.rglob("*")
        if p.is_file() and p.suffix in (".jsonl", ".json", ".txt", ".toml", ".html")
    )


# --- moitié A


def test_nom_et_telephone_colles_a_un_tiret_bas(projet_acme: Path, tmp_path: Path) -> None:
    """« dupont_001 », « faq_dupont », « rappel_0612345678 » : le nom et le téléphone restaient en clair."""
    from aide_mission import importe

    mission = tmp_path / "missions" / "acme"
    (mission / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    importe(
        tmp_path,
        "faq_dupont",
        [
            {"id": "dupont_001", "question": "Délai ?", "reference": "2 jours", "metrics": ["accuracy"]},
            {"id": "rappel_0612345678", "question": "Dupont_jr rappelle ?", "reference": "Oui"}
            | {"metrics": ["accuracy"]},
        ],
    )
    texte = _contenu(mission / "jeux").lower()
    assert "dupont" not in texte
    assert "0612345678" not in texte


def test_prompt_systeme_pseudonymise_dans_la_cassette(projet_acme: Path, tmp_path: Path) -> None:
    """Un e-mail écrit dans le prompt système partait en clair dans le champ « requete » de la cassette."""
    from aide_mission import importe

    (projet_acme / "prompts" / "client-acme.md").write_text(
        "Contact : jean.martin@client.fr, 06 12 34 56 78.", encoding="utf-8"
    )
    importe(tmp_path, "faq", [{"id": "c1", "question": "Délai ?", "reference": "R", "metrics": ["accuracy"]}])
    code, sortie = _invoque(
        "--mission",
        "acme",
        "run",
        "mock:echo",
        "-d",
        "faq",
        "-p",
        "client-acme",
        "--judge",
        "mock:juge",
        "--cache",
        "record",
    )
    assert code in (0, 1), sortie
    texte = _contenu(tmp_path / "missions" / "acme" / "cassettes")
    assert texte, "aucune cassette enregistrée"
    assert "jean.martin" not in texte
    assert "34 56 78" not in texte


def test_purge_run_en_mission_oublie_les_cassettes(projet_acme: Path, tmp_path: Path) -> None:
    """`purge --run` gardait les réponses dans les cassettes : leur jeton y restait cité, la table gardait
    l'e-mail réel."""
    from aide_mission import importe

    importe(
        tmp_path,
        "clients",
        [
            {
                "id": "c1",
                "question": "Écrire à jean.martin@client.fr ?",
                "reference": "Oui",
                "metrics": ["accuracy"],
            }
        ],
    )
    code, sortie = _invoque(
        "--mission", "acme", "run", "mock:echo", "-d", "clients", "--judge", "mock:juge", "--cache", "record"
    )
    assert code in (0, 1), sortie
    assert _invoque("--mission", "acme", "dataset", "import", str(tmp_path / "clients.jsonl"), "--name", "x")
    code, sortie = _invoque("--mission", "acme", "purge", "--run", "last")
    assert code == 0, sortie
    # Le jeu « clients » porte encore la question : on ne vérifie que les cassettes.
    assert "[EMAIL-" not in _contenu(tmp_path / "missions" / "acme" / "cassettes")


# --- moitié B


def _juge(monkeypatch: pytest.MonkeyPatch, rate: str | None = None) -> None:
    from evalab.providers import testing

    def juge(r: object) -> str:
        user = str(getattr(r, "user", ""))
        return (
            "pas du json" if rate is not None and rate in user else '{"raisonnement": "ok", "relevance": 1}'
        )

    monkeypatch.setitem(testing.COMPORTEMENTS, "juge", juge)


def _jeu(projet: Path, n: int) -> None:
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(
            json.dumps({"id": f"c{i}", "suite": "s", "question": f"Q{i} ?", "expected": "answer"})[:-1]
            + ', "reference": "R", "metrics": ["relevance"]}\n'
            for i in range(n)
        ),
        encoding="utf-8",
    )


def _juge_de(projet: Path) -> str:
    with sqlite3.connect(projet / "data" / "evalab.db") as base:
        return str(base.execute("SELECT judge FROM runs ORDER BY created_at DESC LIMIT 1").fetchone()[0])


def test_renotation_ratee_garde_le_juge_officiel(projet_acme: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`score last --judge <juge qui échoue>` remplaçait le juge officiel d'une campagne finie."""
    _jeu(projet_acme, 4)
    _juge(monkeypatch)
    code, sortie = _invoque("run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1")
    assert code == 0, sortie
    avant = _juge_de(projet_acme)
    _invoque("score", "last", "--judge", "mock:echo")
    assert _juge_de(projet_acme) == avant


def test_prefixe_ambigu_code_2(projet_acme: Path) -> None:
    """Deux campagnes du même jour : `report 20` sortait en trace KeyError (code 1)."""
    for _ in range(2):
        assert _invoque("run", "mock:echo", "--prompt", "assistant-v1")[0] == 0
    code, sortie = _invoque("report", "20")
    assert code == 2, sortie
    assert "ambigu" in sortie


def test_cas_sans_note_du_juge_signale_dans_le_rapport(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Juge illisible sur un cas : le rapport d'audit taisait le cas non noté (« 0 en erreur »)."""
    _jeu(projet_acme, 4)
    _juge(monkeypatch, rate="Q1 ?")
    code, sortie = _invoque("run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1")
    assert code == 1, sortie
    code, sortie = _invoque("audit-report", "last", "--out", "r.html")
    assert code == 0, sortie
    assert "1 cas sans note du juge" in (projet_acme / "r.html").read_text(encoding="utf-8")
    _juge(monkeypatch)
    code, sortie = _invoque("score", "last", "--judge", "mock:juge")
    assert code == 0, sortie
    assert _invoque("audit-report", "last", "--out", "r.html")[0] == 0
    assert "sans note du juge" not in (projet_acme / "r.html").read_text(encoding="utf-8")


def test_per_suite_negatif_code_2(projet_acme: Path) -> None:
    """`run --per-suite -1` : trace ValueError (Sample larger than population or is negative)."""
    code, sortie = _invoque("run", "mock:echo", "--per-suite", "-1")
    assert code == 2, sortie
