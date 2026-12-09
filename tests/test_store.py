import sqlite3
from pathlib import Path

from evalab.store.db import MIGRATIONS, Store


def test_une_note_exacte_et_une_note_du_juge_coexistent(store: Store) -> None:
    run_id = store.create_run(
        label="t",
        provider="p",
        model="m",
        prompt_id="p",
        prompt_version="v",
        dataset="d",
        dataset_hash="h",
        judge=None,
        git_sha=None,
        config={},
    )
    store.save_score(run_id, "c1", "accuracy", 1.0, "exact", "")
    store.save_score(run_id, "c1", "accuracy", 0.0, "judge:x", "")
    assert len(store.query("SELECT * FROM scores WHERE run_id=?", (run_id,))) == 2


def test_migration_depuis_l_ancien_schema_garde_les_donnees(tmp_path: Path) -> None:
    chemin = tmp_path / "ancien.db"
    with sqlite3.connect(chemin) as c:
        c.executescript(MIGRATIONS[0])
        c.execute(
            "INSERT INTO runs (id, created_at, label, provider, model, prompt_id, prompt_version, dataset,"
            " dataset_hash) VALUES ('r', 't', 'l', 'p', 'm', 'p', 'v', 'd', 'h')"
        )
        c.execute("INSERT INTO scores VALUES ('r', 'c1', 'accuracy', 1.0, 'exact', '')")
    store = Store(chemin)
    assert store.schema_version == len(MIGRATIONS)
    assert store.query("SELECT value FROM scores") == [{"value": 1.0}]
    store.save_score("r", "c1", "accuracy", 0.0, "judge:x", "")
    assert len(store.query("SELECT * FROM scores")) == 2
    assert Store(chemin).schema_version == len(MIGRATIONS)
