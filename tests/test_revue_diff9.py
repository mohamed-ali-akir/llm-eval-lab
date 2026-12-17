"""Effets de bord du neuvième tour, trouvés par la relecture neuve du diff et gelés : restore --force garde
l'ancienne base si la copie échoue ou si un autre processus la tient, le conseil de restauration ne vise
qu'une base abîmée, une base illisible ne suspend pas l'échéance des fichiers, une campagne partielle reste
comparable à la référence dans le tableau de bord."""

import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import evalab.store.db as module_db
from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.store.db import Store

PORTE = [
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


def _invoque(*args: str) -> Any:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    return res


def _campagne(store: Store, label: str) -> str:
    return store.create_run(
        label=label,
        provider="mock",
        model="echo",
        prompt_id="p",
        prompt_version="1",
        dataset="v1",
        dataset_hash="h",
        judge=None,
        git_sha=None,
        config={},
    )


class _SqliteQuiEchoue:
    """Module sqlite3 dont `connect` échoue sur un chemin donné (disque plein au moment de la copie)."""

    def __init__(self, chemin: Path) -> None:
        self._chemin = Path(chemin).resolve()

    def __getattr__(self, nom: str) -> Any:
        return getattr(sqlite3, nom)

    def connect(self, cible: Any, *a: Any, **k: Any) -> sqlite3.Connection:
        if isinstance(cible, Path) and cible.resolve() == self._chemin:
            raise sqlite3.OperationalError("database or disk is full")
        return sqlite3.connect(cible, *a, **k)


def test_restore_force_copie_impossible_garde_l_ancienne_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """restore --force efface la base cible AVANT de savoir s'il pourra copier : une copie qui échoue
    (disque plein, droits) laisse le client sans base, ni ancienne ni restaurée."""
    vivante = tmp_path / "evalab.db"
    store = Store(vivante)
    _campagne(store, "ancienne")
    store.backup(tmp_path / "sauvegarde.db")
    _campagne(store, "recente")  # absente de la sauvegarde
    store.close()
    monkeypatch.setattr(module_db, "sqlite3", _SqliteQuiEchoue(vivante))
    with pytest.raises(sqlite3.OperationalError):
        Store.restore(tmp_path / "sauvegarde.db", vivante, force=True)
    monkeypatch.undo()
    assert vivante.is_file(), "la base du client a disparu alors que la restauration a échoué"
    with sqlite3.connect(vivante) as c:
        assert c.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 2


@pytest.mark.skipif(sys.platform != "win32", reason="verrou de fichier propre à Windows")
def test_restore_force_pendant_que_le_tableau_de_bord_tient_la_base(
    projet_acme: Path, tmp_path: Path
) -> None:
    """Base ouverte par un autre processus (evalab serve) : la copie SQLite passait ; l'effacement préalable
    lève PermissionError (trace Python, code 1) sous Windows."""
    db = projet_acme / "data" / "evalab.db"
    store = Store(db)
    _campagne(store, "a")
    store.backup(tmp_path / "s.db")
    _campagne(store, "b")
    store.close()
    serveur = sqlite3.connect(db)
    try:
        serveur.execute("SELECT COUNT(*) FROM runs").fetchall()
        res = _invoque("restore", str(tmp_path / "s.db"), "--force")
    finally:
        serveur.close()
    assert res.exit_code == 0, f"{res.output} {res.exception!r}"


def test_erreur_sqlite_non_corruption_ne_conseille_pas_restore_force(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disque plein (OperationalError, sous-classe de DatabaseError) : la racine dit « base illisible,
    restaure une sauvegarde --force », alors que la base est saine ; le suivre efface les campagnes
    postérieures à la sauvegarde."""

    def plein(*a: Any, **k: Any) -> str:
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(Store, "create_run", plein)
    res = _invoque("run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1")
    assert "--force" not in res.output, res.output


def test_base_illisible_ne_suspend_pas_l_echeance_de_noms_txt(projet_acme: Path, tmp_path: Path) -> None:
    """Base de mission illisible : toute la purge d'échéance est sautée (noms.txt, cassettes, rapports ne
    dépendent pas de la base) et la commande continue avec la liste de noms échue. Avant : refus."""
    mission = tmp_path / "missions" / "acme"
    noms = mission / "noms.txt"
    noms.write_text("Dupont\n", encoding="utf-8")
    vieux = time.time() - 400 * 86400
    os.utime(noms, (vieux, vieux))
    (mission / "evalab.db").write_bytes(b"ceci n'est pas une base SQLite " * 64)
    source = tmp_path / "cas.jsonl"
    source.write_text(
        json.dumps({"id": "x1", "question": "Dupont attend ?", "reference": "Oui", "metrics": ["accuracy"]})
        + "\n",
        encoding="utf-8",
    )
    res = _invoque("--mission", "acme", "dataset", "import", str(source), "--name", "j")
    assert res.exit_code != 0 or not noms.exists(), "noms.txt échu conservé et utilisé : " + res.output


def test_api_reference_campagne_partielle_reste_comparable(projet_acme: Path) -> None:
    """Campagne plus courte que la référence (--per-suite 5) : l'API rendait la décision (RÉGRESSION, notes
    absentes listées, comme `evalab gate` en code 1) ; elle répond maintenant 409, et le tableau de bord
    n'offre pas de bouton force quand a = référence (web/src/regression.tsx:130)."""
    from evalab.api.app import create_app

    cas = [
        {"id": f"c{i}", "suite": "s", "question": f"Q{i} ?", "expected": "answer", "reference": f"Q{i}"}
        | {"metrics": ["accuracy"]}
        for i in range(10)
    ]
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )
    toml = projet_acme / "evalab.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + "\n[gate]\nper_suite = 10\n", encoding="utf-8")
    assert _invoque(*PORTE, "--update-baseline").exit_code == 0
    res = _invoque("run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1", "--per-suite", "5")
    assert res.exit_code in (0, 1), res.output
    store = Store(projet_acme / "data" / "evalab.db")
    run = str(store.query("SELECT id FROM runs ORDER BY created_at DESC LIMIT 1")[0]["id"])
    store.close()
    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    reponse = client.get(f"/api/compare?a=reference&b={run}")
    assert reponse.status_code == 200, reponse.text
