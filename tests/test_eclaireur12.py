"""Défauts trouvés par le douzième tour d'éclaireurs (deux moitiés), gelés en tests."""

import json
import os
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.core.models import Metric


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace : {res.exception!r}"
    return res.exit_code, res.output


def _importe(source: Path, nom: str) -> tuple[int, str]:
    return _invoque("--mission", "acme", "dataset", "import", str(source), "--name", nom)


def _jeu_importe(tmp_path: Path, nom: str) -> str:
    return "\n".join(
        p.read_text(encoding="utf-8") for p in (tmp_path / "missions" / "acme" / "jeux").glob("*/cases.jsonl")
    )


# --- moitié A


def test_csv_utf8_avec_une_ligne_windows_1252(projet_acme: Path, tmp_path: Path) -> None:
    """Une ligne collée depuis Word (octet 0x92) faisait relire tout le CSV en Windows-1252 : accents abîmés
    (« HÃ©lÃ¨ne »), noms de noms.txt plus reconnus, en clair dans le jeu."""
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Hélène Martin\n", encoding="utf-8")
    source = tmp_path / "faq.csv"
    source.write_bytes(
        "question,reference\nHélène Martin attend son remboursement ?,Oui\n".encode()
        + b"C\x92est urgent ?,Oui\n"
    )
    code, sortie = _importe(source, "faq")
    assert code == 0, sortie
    texte = _jeu_importe(tmp_path, "faq")
    assert "Hélène" not in texte and "Ã" not in texte
    assert "C’est urgent" in texte


def test_echeance_garde_le_jeu_ecrit_avec_une_autre_casse(projet_acme: Path, tmp_path: Path) -> None:
    """Jeu importé « Client », campagne `-d client` : à l'échéance des fichiers du jeu, le jeu de la campagne
    conservée était effacé (comparaison sensible à la casse)."""
    from aide_mission import CAS

    (tmp_path / "casse").mkdir()
    if not (tmp_path / "CASSE").exists():
        pytest.skip("système de fichiers sensible à la casse : « client » et « Client » sont deux jeux")
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps(CAS[0]) + "\n", encoding="utf-8")
    assert _importe(source, "Client")[0] == 0
    code, sortie = _invoque("--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge")
    assert code == 0, sortie
    vieux = time.time() - 400 * 86400
    for f in (tmp_path / "missions" / "acme" / "jeux").rglob("*"):
        if f.is_file():
            os.utime(f, (vieux, vieux))
    code, sortie = _invoque("--mission", "acme", "audit-report", "last", "--out", "r.html")
    assert code == 0, sortie


def test_restore_d_une_sauvegarde_au_nom_avec_diese(projet_acme: Path, tmp_path: Path) -> None:
    """« # » dans le nom : l'URI SQLite non échappée ouvrait une base vide, restauration refusée."""
    assert _invoque("--mission", "acme", "backup", "sauvegarde #1.db")[0] == 0
    sauvegarde = tmp_path / "missions" / "acme" / "sauvegardes" / "sauvegarde #1.db"
    code, sortie = _invoque("--mission", "acme", "restore", str(sauvegarde), "--force")
    assert code == 0, sortie


def test_table_verrouillee_code_2(projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verrou de la table tenu par une autre commande : trace TimeoutError (code 1, lu comme une régression)."""
    from evalab import pseudo

    monkeypatch.setattr(pseudo.os, "open", _occupe)
    source = tmp_path / "faq.jsonl"
    source.write_text(json.dumps({"question": "Écrire à jean@client.fr ?", "reference": "Oui"}) + "\n")
    code, sortie = _importe(source, "faq")
    assert code == 2, sortie
    assert "verrouillée" in sortie


def _occupe(*_: object, **__: object) -> int:
    raise FileExistsError


def test_csv_cellule_geante(projet_acme: Path, tmp_path: Path) -> None:
    """Contexte de plus de 131 072 caractères : trace _csv.Error (limite du module csv)."""
    source = tmp_path / "faq.csv"
    source.write_text(f'question,reference,context\nDélai ?,2 jours,"{"x" * 160_000}"\n', encoding="utf-8")
    code, sortie = _importe(source, "faq")
    assert code == 0, sortie


def test_jsonl_identifiant_et_reference_numeriques(projet_acme: Path, tmp_path: Path) -> None:
    """Export pandas : `"id": 1042, "reference": 2` refusé en JSONL, accepté en CSV."""
    source = tmp_path / "faq.jsonl"
    source.write_text('{"id": 1042, "question": "Combien ?", "reference": 2}\n', encoding="utf-8")
    code, sortie = _importe(source, "faq")
    assert code == 0, sortie


# --- moitié B


def test_repetition_sans_note_ne_rend_pas_instable(projet_acme: Path) -> None:
    """Répétition 2 répondue mais pas notée : ses cas passaient pour instables et sortaient du livrable de
    la répétition 1, finie."""
    assert (
        _invoque("run", "mock:echo", "--repeat", "2", "--judge", "mock:juge", "--prompt", "assistant-v1")[0]
        == 0
    )
    base = projet_acme / "data" / "evalab.db"
    with sqlite3.connect(base) as c:
        premiere, seconde = [r[0] for r in c.execute("SELECT id FROM runs ORDER BY created_at, rowid")]
        c.execute("DELETE FROM scores WHERE run_id=?", (seconde,))
    code, sortie = _invoque("audit-report", premiere, "--out", "r.html")
    assert code == 0, sortie
    assert "instables exclus" not in (projet_acme / "r.html").read_text(encoding="utf-8")


def test_contre_audit_liste_les_notes_en_baisse() -> None:
    """Toutes les notes passent de 1 à 0,5 : RÉGRESSION, mais « Cas dégradés : 0 » (pas de bascule)."""
    from evalab.cli_regression import rapport_avant_apres
    from evalab.core.regression import GateThresholds, compare, decide

    avant = {(f"c{i}", Metric.RELEVANCE.value): 1.0 for i in range(10)}
    apres = {cle: 0.5 for cle in avant}
    cmp = compare(avant, apres)
    texte = rapport_avant_apres(cmp, decide(cmp, GateThresholds()), "avant", "après", "faq")
    assert "RÉGRESSION" in texte
    assert "| c3 |" in texte


def test_conversation_notee_sur_un_tour_intermediaire(projet_acme: Path) -> None:
    """`tours_notes: [2]` sur 3 tours : le tableau de bord montrait la réponse du tour 2 sous la question du
    tour 3 (« Merci, bonne journée. »)."""
    from evalab.api.app import create_app

    cas = {
        "id": "c1",
        "suite": "s",
        "turns": ["Bonjour", "Délai de remboursement ?", "Merci, bonne journée."],
    }
    cas |= {
        "question": "Merci, bonne journée.",
        "tours_notes": [2],
        "expected": "answer",
        "reference": "R",
        "metrics": ["accuracy"],
    }
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(json.dumps(cas) + "\n", encoding="utf-8")
    assert _invoque("run", "mock:echo", "--prompt", "assistant-v1")[0] in (0, 1)
    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    assert client.get("/api/runs/last/cases").json()[0]["question"] == "Délai de remboursement ?"


def test_filtre_suite_en_clair_pas_en_base(projet_acme: Path, tmp_path: Path) -> None:
    """`run -s dupont` en mission : `runs.config` gardait « dupont » en clair à côté de « [NOM-1] »."""
    from aide_mission import importe

    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    importe(tmp_path, "faq", [{"id": "c1", "suite": "dupont", "question": "Q ?", "reference": "R"}])
    code, sortie = _invoque(
        "--mission", "acme", "run", "mock:echo", "-d", "faq", "-s", "dupont", "--judge", "mock:juge"
    )
    assert code in (0, 1), sortie
    assert " : 1 cas sur " in sortie, sortie
    with sqlite3.connect(tmp_path / "missions" / "acme" / "evalab.db") as c:
        assert "dupont" not in str(c.execute("SELECT config FROM runs").fetchall()).lower()


def test_detail_d_un_cas_avec_barre_oblique(projet_acme: Path) -> None:
    """Identifiant « faq/001 » accepté à l'import : le détail répondait 404."""
    from evalab.api.app import create_app

    cas = {
        "id": "faq/001",
        "suite": "s",
        "question": "Q ?",
        "reference": "R",
        "metrics": ["accuracy"],
        "expected": "answer",
    }
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(json.dumps(cas) + "\n", encoding="utf-8")
    assert _invoque("run", "mock:echo", "--prompt", "assistant-v1")[0] in (0, 1)
    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    assert client.get("/api/runs/last/cases/faq%2F001").status_code == 200
