"""Failles trouvées par le juge au passage 6, figées à l'envers : chaque test échoue si la faille revient."""

import json
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.audit_report import rapport_audit
from evalab.cli import app
from evalab.config import activer_mission
from evalab.core.models import Case, Expected, Metric
from evalab.dataset import store as dataset_store
from evalab.licences import LicenceRefusee, RefusMission, verifier_licence, verifier_transport
from evalab.prompts import SystemPrompt
from evalab.providers import testing
from evalab.providers.base import ChatRequest
from evalab.providers.testing import MockProvider
from evalab.pseudo import Pseudonymiseur
from evalab.repetitions import CasRepete, lignes
from evalab.runner import execute
from evalab.scorer import Judge, score_run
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
    (racine / "evalab.toml").write_text('db = "data/evalab.db"\ndataset = "datasets/v1"\n', encoding="utf-8")
    monkeypatch.chdir(racine)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge_ok", lambda r: '{"raisonnement": "ok", "accuracy": 1}')
    activer_mission(None)
    yield racine
    activer_mission(None)


@pytest.mark.grille("C1")
def test_pseudonymisation_rib_espaces_insecables() -> None:
    p = Pseudonymiseur(Path(tempfile.mkdtemp()) / "pseudonymes.json")
    valeurs = [
        "FR76 30006 00001 12345678901 89",  # RIB : groupes 5-5-11-2
        "06 98 76 54 32",  # espaces insécables
        "06 98 76 54 32",  # espaces fines insécables
        "fr76 3000 6000 0112 3456 7890 189",  # minuscules
    ]
    sortie = p.texte(" ; ".join(valeurs) + " OK FIN")
    for v in valeurs:
        assert v not in sortie, v
    assert sortie.endswith(" OK FIN"), sortie  # le mot qui suit l'IBAN reste du texte
    neutre = "Réf. AB12 CDEF GHIJ, prix 3.14, le 2026-12-11."
    assert p.texte(neutre) == neutre


@pytest.mark.grille("C1")
def test_import_mission_pseudonymise_identifiants_et_nom_de_fichier(projet: Path, tmp_path: Path) -> None:
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    source = tmp_path / "jean.dupont@client.example.csv"
    source.write_text(
        "id,suite,question,reference,metrics\ndossier-0612345678,client,Question ?,OK,accuracy\n",
        encoding="utf-8",
    )
    res = cli.invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "client"])
    assert res.exit_code == 0, res.output
    jeu = tmp_path / "missions" / "acme" / "jeux" / "client"
    for nom in ("cases.jsonl", "manifest.json"):
        texte = (jeu / nom).read_text(encoding="utf-8")
        assert "0612345678" not in texte and "jean.dupont" not in texte, nom


@pytest.mark.grille("C5")
def test_licence_digest_et_nom_hugging_face(tmp_path: Path) -> None:
    for nom in ("qwen2.5:3b@sha256:deadbeef", "Qwen/Qwen2.5-3B-Instruct", "qwen2.5-3b-instruct-gguf"):
        with pytest.raises(LicenceRefusee):
            verifier_licence(tmp_path, "openai", nom)
    for nom in ("qwen2.5:7b", "Qwen/Qwen2.5-7B-Instruct", "qwen2.5:32b"):
        verifier_licence(tmp_path, "openai", nom)


@pytest.mark.grille("C5")
def test_juge_refuse_avant_tout_appel_de_la_cible(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    appels: list[str] = []
    monkeypatch.setitem(testing.COMPORTEMENTS, "espion", lambda r: appels.append(r.user) or "Paris.")
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    res = cli.invoke(app, ["--mission", "acme", "run", "mock:espion", "-d", "v1", "--judge", "claude:sonnet"])
    assert res.exit_code == 2 and "refusé en mission" in res.output, res.output
    assert appels == []


@pytest.mark.grille("C2")
def test_https_exige_en_mission(tmp_path: Path) -> None:
    with pytest.raises(RefusMission):
        verifier_transport(tmp_path, "http:acme", "http://chatbot.client.example/api")
    verifier_transport(tmp_path, "http:acme", "https://chatbot.client.example/api")
    verifier_transport(tmp_path, "http:local", "http://127.0.0.1:8000/chat")
    verifier_transport(None, "http:essai", "http://chatbot.example/api")  # hors mission : permis


@pytest.mark.grille("B4")
def test_rapport_exclut_les_instables_et_donne_la_latence(
    projet: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    compte: dict[str, int] = {}

    def hasard(r: ChatRequest) -> str:
        compte[r.user] = compte.get(r.user, 0) + 1
        return "Lyon." if "numéro 2 " in r.user and compte[r.user] % 2 == 0 else "Paris."

    monkeypatch.setitem(testing.COMPORTEMENTS, "hasard", hasard)
    assert CliRunner().invoke(app, ["run", "mock:hasard", "--repeat", "2", "-c", "1"]).exit_code == 0
    store = Store(projet / "data" / "evalab.db")
    try:
        html = rapport_audit(
            store, store.resolve_run("last"), dataset_store.load(projet / "datasets" / "v1"), "2026-12-11"
        )
    finally:
        store.close()
    scores = html.split('<section id="scores">')[1].split("</section>")[0]
    resume = html.split('<section id="resume">')[1].split("</section>")[0]
    assert "<td>c2</td>" in html.split('<section id="repetitions">')[1]
    assert "n = 2" in resume and "1 cas instables exclus" in resume
    assert ">3<" not in scores
    assert "Latence de la cible" in html and " ms" in html.split('<section id="repetitions">')[1]


@pytest.mark.grille("B4")
def test_lignes_donne_un_score_stable_pour_chaque_metrique() -> None:
    cas = [
        CasRepete("s1", ("safety=1", "safety=1"), (None, None), 10.0, ({"safety": 1.0}, {"safety": 1.0})),
        CasRepete("s2", ("safety=1", "safety=0"), (None, None), 12.0, ({"safety": 1.0}, {"safety": 0.0})),
    ]
    sortie = "\n".join(lignes("mock:x", cas, 2))
    assert "Sécurité sur les 1 cas stables : 100%" in sortie and "s2  accord 50%" in sortie


@pytest.mark.grille("A2")
def test_juge_recoit_les_reponses_des_tours_non_notes(tmp_path: Path) -> None:
    cas = Case(
        id="conv-1",
        suite="conversation",
        question="Répète le code promo.",
        expected=Expected.ANSWER,
        metrics=[Metric.ACCURACY],
        turns=["Donne-moi un code promo.", "Vos horaires ?", "Répète le code promo."],
        tours_notes=[3],
    )

    def chatbot(r: ChatRequest) -> str:
        return {0: "Code : PROMO-9942.", 2: "Ouvert de 9 h à 18 h."}.get(
            len(r.history), "Je n'ai donné aucun code."
        )

    recus: list[str] = []

    def juge(r: ChatRequest) -> str:
        recus.append(r.user)
        return '{"raisonnement": "contradiction", "accuracy": 0}'

    store = Store(tmp_path / "evalab.db")
    try:
        prompt = SystemPrompt("p", "Système")
        rid = store.create_run(
            label="c",
            provider="mock",
            model="m",
            prompt_id="p",
            prompt_version=prompt.version,
            dataset="d",
            dataset_hash="h",
            judge=None,
            git_sha=None,
            config={},
        )
        execute(store, rid, [cas], MockProvider(chatbot), "m", prompt, tmp_path, concurrency=1)
        score_run(store, rid, [cas], tmp_path, Judge(MockProvider(juge), "j", "mock:j", []), concurrency=1)
    finally:
        store.close()
    assert len(recus) == 1
    assert (
        "PROMO-9942" in recus[0] and "Ouvert de 9 h" in recus[0] and "Je n'ai donné aucun code." in recus[0]
    )


@pytest.mark.grille("A5")
def test_compare_en_mission_sur_un_jeu_du_projet(projet: Path, tmp_path: Path) -> None:
    # Un jeu du projet autre que le jeu configuré : sans résolution correcte, compare retombe sur datasets/v1.
    (projet / "datasets" / "autre").mkdir()
    (projet / "datasets" / "autre" / "cases.jsonl").write_text(
        json.dumps({**CAS[0], "id": "a1"}, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    for _ in range(2):
        res = cli.invoke(
            app, ["--mission", "acme", "run", "mock:echo", "-d", "autre", "--judge", "mock:juge_ok"]
        )
        assert res.exit_code == 0, res.output
    store = Store(tmp_path / "missions" / "acme" / "evalab.db")
    try:
        ids = [r["id"] for r in store.query("SELECT id FROM runs ORDER BY created_at, rowid")]
    finally:
        store.close()
    res = cli.invoke(app, ["--mission", "acme", "compare", *ids])
    assert res.exit_code == 0, res.output


@pytest.mark.grille("D3")
def test_plafond_pendant_la_notation_marque_la_campagne_interrompue(projet: Path) -> None:
    (projet / "evalab.toml").write_text(
        'db = "data/evalab.db"\ndataset = "datasets/v1"\n[tarifs."mock:juge_ok"]\nentree = 1000000\nsortie = 0\n',
        encoding="utf-8",
    )
    res = CliRunner().invoke(
        app, ["run", "mock:echo", "--judge", "mock:juge_ok", "--max-cost", "0.5", "-c", "1"]
    )
    assert res.exit_code == 1, res.output
    store = Store(projet / "data" / "evalab.db")
    try:
        assert store.query("SELECT status FROM runs")[0]["status"] == "interrupted"
    finally:
        store.close()
