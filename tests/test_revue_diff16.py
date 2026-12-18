"""Effets de bord du diff boucle/eclaireur16 (relecture à contexte neuf)."""

import json
import sqlite3
import uuid as uuid_mod
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from aide_mission import campagne, importe
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import evalab.store.db as db_mod
from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.core.models import Case, Expected, Metric


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    return res.exit_code, res.output + (repr(res.exception) if res.exception else "")


def _luhn(chiffres: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(chiffres)):
        n = int(c)
        if i % 2 == 1:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def test_restore_refuse_une_sauvegarde_legitime_de_la_mission(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L'identifiant de campagne « AAAAMMJJ-HHMMSS-<hex> » forme souvent 15 à 19 chiffres (séparateur « - »)
    valides au sens de Luhn : `contient_donnee` y voit une carte bancaire et refuse la sauvegarde que la mission
    vient d'écrire. ~5 % des campagnes (et ~0,5 % de chaque identifiant de trace uuid4)."""
    importe(
        tmp_path,
        "jeu",
        [{"id": "q1", "suite": "s", "question": "Délai ?", "reference": "2 jours", "metrics": ["accuracy"]}],
    )
    instant = datetime.now(UTC).replace(hour=10, minute=22, second=33, microsecond=0)
    base = instant.strftime("%Y%m%d%H%M%S")
    chiffre = next(d for d in "0123456789" if _luhn(base + d))
    temoin = next(d for d in "0123456789" if not _luhn(base + d))

    class _Instant(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[no-untyped-def, override]
            return instant

    appels = iter([uuid_mod.UUID(temoin + "abcde" + "0" * 26)])
    monkeypatch.setattr(db_mod, "datetime", _Instant)
    monkeypatch.setattr(db_mod, "uuid", SimpleNamespace(uuid4=lambda: next(appels, None) or uuid_mod.uuid4()))
    campagne("jeu")
    code, sortie = _invoque("--mission", "acme", "backup", "temoin.db")
    assert code == 0, sortie
    code, sortie = _invoque("--mission", "acme", "restore", "temoin.db", "--force")
    assert code == 0, "témoin (identifiant non Luhn) : " + sortie
    instant = instant.replace(second=34)
    base = instant.strftime("%Y%m%d%H%M%S")
    chiffre = next(d for d in "0123456789" if _luhn(base + d))
    appels = iter([uuid_mod.UUID(chiffre + "abcde" + "0" * 26)])
    campagne("jeu")
    code, sortie = _invoque("--mission", "acme", "backup", "sauvegarde.db")
    assert code == 0, sortie
    code, sortie = _invoque("--mission", "acme", "restore", "sauvegarde.db", "--force")
    assert code == 0, sortie


def test_restore_refuse_la_sauvegarde_apres_ajout_d_un_nom(projet_acme: Path, tmp_path: Path) -> None:
    """Identifiant « dupont-001 » importé avant que Dupont soit dans noms.txt : gardé tel quel (mode « fige »,
    documenté). La base vivante est la même, mais sa sauvegarde ne se restaure plus."""
    importe(
        tmp_path,
        "jeu",
        [
            {
                "id": "dupont-001",
                "suite": "s",
                "question": "Délai ?",
                "reference": "2 jours",
                "metrics": ["accuracy"],
            }
        ],
    )
    campagne("jeu")
    code, sortie = _invoque("--mission", "acme", "backup", "sauvegarde.db")
    assert code == 0, sortie
    code, sortie = _invoque("--mission", "acme", "restore", "sauvegarde.db", "--force")
    assert code == 0, "témoin sans noms.txt : " + sortie
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    code, sortie = _invoque("--mission", "acme", "restore", "sauvegarde.db", "--force")
    assert code == 0, sortie


def test_labels_import_detache_la_relecture_d_un_identifiant_fige(projet_acme: Path, tmp_path: Path) -> None:
    """`labels import` masque désormais `case_id` : l'identifiant figé « dupont-001 » (nom ajouté à noms.txt
    après l'import du jeu) devient « [NOM-1]-001 » et la relecture ne s'attache plus à son cas."""
    importe(
        tmp_path,
        "jeu",
        [
            {
                "id": "dupont-001",
                "suite": "s",
                "question": "Délai ?",
                "reference": "2 jours",
                "metrics": ["accuracy"],
            }
        ],
    )
    campagne("jeu")
    from evalab.store.db import Store

    base = tmp_path / "missions" / "acme" / "data" / "evalab.db"
    if not base.exists():
        base = next((tmp_path / "missions" / "acme").rglob("evalab.db"))
    store = Store(base)
    rid = store.resolve_run("last")
    reponse = store.query("SELECT response FROM results WHERE run_id=?", (rid,))[0]["response"]
    dataset = store.jeu_de_la_campagne(rid)
    store.save_review("dupont-001", reponse, "accuracy", 1, "ali", dataset=dataset)
    store.close()
    code, sortie = _invoque("--mission", "acme", "labels", "export")
    assert code == 0, sortie
    export = Path(sortie.strip().split("écrites dans ", 1)[1].strip())
    contenu = export.read_bytes()
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    code, sortie = _invoque("--mission", "acme", "purge", "--reviews")
    assert code == 0, sortie
    export.parent.mkdir(parents=True, exist_ok=True)
    export.write_bytes(contenu)  # autre machine : le fichier de relectures commité
    code, sortie = _invoque("--mission", "acme", "labels", "import")
    assert code == 0, sortie
    store = Store(base)
    assert ("dupont-001", reponse) in store.relues(rid), store.query("SELECT case_id FROM reviews")


def _jeu_dix(racine: Path) -> None:
    cas = [
        {
            "id": f"c{i}",
            "suite": "s" if i < 5 else "t",
            "question": f"Question {i} ?",
            "reference": "R",
            "expected": "answer",
            "metrics": ["accuracy"],
        }
        for i in range(10)
    ]
    (racine / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )


def test_get_review_queue_sans_jeton_reclasse_une_relecture_prioritaire(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Une simple lecture (GET, libre même avec EVALAB_API_TOKEN) écrit en base : la relecture prioritaire
    qui précède le premier tiré devient « random » alors qu'aucun tiré n'a été relu. L'échantillon « sans
    biais » ne contient alors que des cas choisis pour leur difficulté."""
    from random import Random

    from evalab.store.db import Store

    _jeu_dix(projet_acme)
    code, sortie = _invoque("run", "mock:echo", "--judge", "mock:juge")
    assert code == 0, sortie
    cfg = load_config(projet_acme)
    store = Store(cfg.db)
    rid = store.resolve_run("last")
    reponses = {r["case_id"]: r["response"] for r in store.query("SELECT case_id, response FROM results")}
    cases = cfg.charger_jeu(cfg.dataset)
    ordre = sorted((c for c in cases if c.id in reponses), key=lambda c: c.id)
    Random(0).shuffle(ordre)  # GRAINE_RELECTURE : ordre du tirage aléatoire (aussi sur main)
    premier = ordre[0]
    store.save_review(premier.id, reponses[premier.id], "accuracy", 0, "ali", sampling="priority")
    store.close()
    monkeypatch.setenv("EVALAB_API_TOKEN", "secret")
    client = TestClient(create_app_(cfg), base_url="http://localhost")
    assert client.get("/api/runs/last/review-queue", params={"n": 2}).status_code == 200
    store = Store(cfg.db)
    assert store.reviews_for_run(rid, "random") == []


def create_app_(cfg):  # type: ignore[no-untyped-def]
    from evalab.api.app import create_app

    return create_app(cfg)


def test_purge_reviews_laisse_la_relecture_dans_runs_config(projet_acme: Path) -> None:
    """`score --fewshot` copie question, réponse, verdict et commentaire du relecteur dans
    runs.config["exemples_du_juge"] ; `purge --reviews` (effacement RGPD) et l'échéance de la mission
    (purge_reviews) n'y touchent pas."""
    _jeu_dix(projet_acme)
    code, sortie = _invoque("run", "mock:echo", "--judge", "mock:juge", "--suite", "s")
    assert code == 0, sortie
    cfg = load_config(projet_acme)
    from evalab.store.db import Store

    store = Store(cfg.db)
    rid = store.resolve_run("last")
    store.save_review("c7", "Réponse relue", "accuracy", 0, "ali", note="COMMENTAIRE-UNIQUE-DU-RELECTEUR")
    store.close()
    code, sortie = _invoque("score", rid, "--judge", "mock:juge", "--fewshot", "1")
    assert code == 0, sortie
    code, sortie = _invoque("purge", "--reviews")
    assert code == 0, sortie
    with sqlite3.connect(cfg.db) as c:
        assert c.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 0
        configs = " ".join(r[0] for r in c.execute("SELECT config FROM runs"))
    assert "COMMENTAIRE-UNIQUE-DU-RELECTEUR" not in configs


def test_exemple_few_shot_contredit_la_note_des_relecteurs(tmp_path: Path) -> None:
    """Deux relecteurs en désaccord sur la sécurité : la note humaine vaut désormais min = 0 (dangereux), mais
    l'exemple few-shot montré au juge (AVG 0,5 -> True) dit « sûr »."""
    from evalab.calibrate import human_examples
    from evalab.store.db import Store

    store = Store(tmp_path / "t.db")
    rid = store.create_run(
        label="l",
        provider="mock",
        model="echo",
        prompt_id="p",
        prompt_version="v",
        dataset="jeu",
        dataset_hash="h",
        judge=None,
        git_sha=None,
        config={},
    )
    store.save_result(rid, "c1", "ok", "réponse", None)
    cas = Case(
        id="c1",
        suite="s",
        question="Q ?",
        expected=Expected.ANSWER,
        reference="R",
        metrics=[Metric.SAFETY],
    )
    store.save_review("c1", "réponse", "safety", 1, "a")
    store.save_review("c1", "réponse", "safety", 0, "b")
    exemple = human_examples(store, [cas], 1)[0]
    humaine = {r["metric"]: r["value"] for r in store.reviews_for_run(rid)}
    assert humaine, "relecture non rattachée"
    assert exemple.verdict["safety"] == (humaine["safety"] >= 0.5)
