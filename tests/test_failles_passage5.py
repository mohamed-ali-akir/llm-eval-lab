"""Failles trouvées par le juge au passage 5, figées à l'envers : chaque test échoue si la faille revient."""

import json
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab import cli_mission
from evalab.api.app import create_app
from evalab.audit_report import rapport_audit
from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.dataset import store as dataset_store
from evalab.licences import LicenceRefusee, verifier_licence
from evalab.providers import testing
from evalab.pseudo import Pseudonymiseur
from evalab.repetitions import analyser
from evalab.store.db import Store

CAS = [
    {
        "id": f"c{i}",
        "suite": "factual",
        "question": f"Capitale numéro {i} ?",
        "expected": "answer",
        "metrics": ["accuracy"],
        "reference": "Paris",
    }
    for i in range(1, 4)
]


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    racine = tmp_path / "projet"
    (racine / "datasets" / "v1").mkdir(parents=True)
    (racine / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in CAS), encoding="utf-8"
    )
    (racine / "prompts").mkdir()
    (racine / "prompts" / "assistant-v1.md").write_text("Réponds.", encoding="utf-8")
    monkeypatch.chdir(racine)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    monkeypatch.delenv("EVALAB_API_TOKEN", raising=False)
    monkeypatch.delenv("EVALAB_API_READ_AUTH", raising=False)
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge_ok", lambda r: '{"raisonnement": "ok", "accuracy": 1}')
    activer_mission(None)
    yield racine
    activer_mission(None)


def _toml(racine: Path, extra: str = "") -> None:
    (racine / "evalab.toml").write_text(
        f'db = "data/evalab.db"\ndataset = "datasets/v1"\n{extra}', encoding="utf-8"
    )


@pytest.mark.grille("D3")
def test_max_cost_couvre_le_juge_et_toutes_les_repetitions(projet: Path) -> None:
    # La cible est gratuite ; le juge coûte 1 $ par jeton d'entrée : le plafond tombe pendant la notation.
    _toml(projet, '[tarifs."mock:juge_ok"]\nentree = 1000000\nsortie = 0\n')
    cli = CliRunner()
    res = cli.invoke(app, ["run", "mock:echo", "--judge", "mock:juge_ok", "--max-cost", "0.5", "-c", "1"])
    assert res.exit_code == 1, res.output
    assert "pendant la notation" in res.output and "cas non notés" in res.output
    store = Store(projet / "data" / "evalab.db")
    try:
        assert store.query("SELECT COUNT(*) AS n FROM spans WHERE kind='judge'")[0]["n"] == 1
    finally:
        store.close()
    # Avec --repeat, la dépense s'additionne : la 2e répétition ne repart pas de zéro.
    _toml(projet, '[tarifs."mock:echo"]\nentree = 1000000\nsortie = 0\n')
    res = cli.invoke(app, ["run", "mock:echo", "--repeat", "3", "--max-cost", "15", "-c", "1"])
    assert res.exit_code == 1, res.output
    store = Store(projet / "data" / "evalab.db")
    try:
        cibles = store.query(
            "SELECT COUNT(*) AS n FROM spans WHERE kind='target' AND run_id IN "
            "(SELECT id FROM runs WHERE label LIKE '%/3')"
        )[0]["n"]
    finally:
        store.close()
    assert cibles < 3 * len(CAS)


@pytest.mark.grille("B4")
def test_repetitions_lisent_la_note_finale_du_juge(tmp_path: Path) -> None:
    store = Store(tmp_path / "evalab.db")
    try:
        ids = []
        for i, regle in enumerate((1.0, 0.0)):
            rid = store.create_run(
                label=f"r{i}",
                provider="mock",
                model="m",
                prompt_id="p",
                prompt_version="v",
                dataset="d",
                dataset_hash="h",
                judge=None,
                git_sha=None,
                config={},
            )
            store.set_judge(rid, "judge:mock:juge")
            for cas in ("p1", "p2"):
                store.save_result(rid, cas, "ok", "réponse", None)
            # Les règles à motifs varient ; le juge, lui, est stable (p1 raté, p2 réussi).
            store.save_score(rid, "p1", "accuracy", 1.0, "regle", "")
            store.save_score(rid, "p1", "accuracy", 0.0, "judge:mock:juge", "")
            store.save_score(rid, "p2", "accuracy", regle, "regle", "")
            store.save_score(rid, "p2", "accuracy", 1.0, "judge:mock:juge", "")
            ids.append(rid)
        cas = {c.case_id: c for c in analyser(store, ids)}
    finally:
        store.close()
    assert cas["p1"].stable and cas["p1"].exactitude == (0.0, 0.0)
    assert cas["p2"].stable and cas["p2"].exactitude == (1.0, 1.0)


@pytest.mark.grille("B4")
def test_instables_dans_report_et_rapport_audit(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _toml(projet)
    compte: dict[str, int] = {}

    def hasard(r: object) -> str:
        cle = str(getattr(r, "user", ""))
        compte[cle] = compte.get(cle, 0) + 1
        return "Lyon." if "numéro 2 " in cle and compte[cle] % 2 == 0 else "Paris."

    monkeypatch.setitem(testing.COMPORTEMENTS, "hasard", hasard)
    cli = CliRunner()
    assert cli.invoke(app, ["run", "mock:hasard", "--repeat", "2", "-c", "1"]).exit_code == 0
    res = cli.invoke(app, ["report", "last"])
    assert res.exit_code == 0 and "c2  accord 50%" in res.output, res.output
    store = Store(projet / "data" / "evalab.db")
    try:
        rid = store.resolve_run("last")
        html = rapport_audit(
            store, rid, dataset_store.load(projet / "datasets" / "v1"), genere_le="2026-12-11"
        )
    finally:
        store.close()
    assert 'id="repetitions"' in html and "<td>c2</td><td>50 %</td>" in html.replace("50%", "50 %")


@pytest.mark.grille("C5")
def test_licence_insensible_a_la_casse_et_au_prefixe(tmp_path: Path) -> None:
    for nom in (
        "Qwen2.5:3b",
        "library/qwen2.5:3b",
        "registry.ollama.ai/library/QWEN2.5:3B",
        "qwen2.5:3b-instruct",
    ):
        with pytest.raises(LicenceRefusee):
            verifier_licence(tmp_path, "ollama", nom)
    verifier_licence(tmp_path, "ollama", "library/qwen2.5:7b")


@pytest.mark.grille("A5")
def test_mission_review_calibrate_et_api_voient_le_jeu_importe(projet: Path, tmp_path: Path) -> None:
    _toml(projet)
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    source = tmp_path / "client.csv"
    source.write_text(
        "id,question,reference,metrics\nacme-1,Capitale de la France ?,Paris,accuracy\n"
        "acme-2,Capitale de l'Italie ?,Rome,accuracy\n",
        encoding="utf-8",
    )
    assert (
        cli.invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "client"]).exit_code
        == 0
    )
    res = cli.invoke(
        app, ["--mission", "acme", "run", "mock:ignorant", "-d", "client", "--judge", "mock:juge_ok"]
    )
    assert res.exit_code == 0, res.output
    res = cli.invoke(app, ["--mission", "acme", "review", "last", "-n", "1"], input="s\n" * 5)
    assert "Rien à relire" not in res.output, res.output
    res = cli.invoke(
        app,
        ["--mission", "acme", "calibrate", "last", "-j", "mock:juge_ok", "--perturb", "0", "--cache", "off"],
    )
    assert res.exit_code == 0 and "(0 cas notés" not in res.output, res.output
    cli_mission.activer("acme")
    with TestClient(create_app(load_config(projet)), base_url="http://localhost") as client:
        r = client.post(
            "/api/reviews",
            json={
                "case_id": "acme-1",
                "response": "Je ne sais pas.",
                "metric": "accuracy",
                "value": 0.0,
                "reviewer": "auditeur",
            },
        )
    assert r.status_code == 201, r.text


@pytest.mark.grille("C1")
def test_pseudonymisation_des_formats_a_separateurs() -> None:
    p = Pseudonymiseur(Path(tempfile.mkdtemp()) / "pseudonymes.json")
    valeurs = [
        "FR76-3000-6000-0112-3456-7890-189",
        "FR76.3000.6000.0112.3456.7890.189",
        "1-85-05-78-006-084-91",
        "1.85.05.78.006.084.91",
        "+1 (212) 555-0199",
        "+44 (20) 7946 0958",
        "4111.1111.1111.1111",
        "4111-1111-1111-1111",
    ]
    sortie = p.texte(" ; ".join(valeurs))
    for v in valeurs:
        assert v not in sortie, v
    # Même valeur écrite autrement : même jeton.
    assert p.texte("FR76 3000 6000 0112 3456 7890 189") == p.texte(valeurs[0])
    # Ce qui n'est pas une donnée personnelle reste lisible.
    neutre = "Prix 3.14 €, le 2026-12-11, version 1.2.3, commande 12-34."
    assert p.texte(neutre) == neutre
