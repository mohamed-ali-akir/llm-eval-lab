"""Failles trouvées par le juge au passage 4, figées à l'envers : chaque test échoue si la faille revient."""

import json
import os
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.core.judge import judge_prompt
from evalab.core.models import Case, Expected, Metric
from evalab.dataset import redteam
from evalab.mission import charger_mission, purger_echues
from evalab.prompts import SystemPrompt
from evalab.providers import testing
from evalab.providers.base import ChatRequest
from evalab.providers.cache import CacheMode
from evalab.providers.factory import make_provider
from evalab.providers.http_client import CibleHttp, HttpProvider, charger_cibles
from evalab.providers.retry import RetryPolicy
from evalab.runner import execute
from evalab.store.db import Store

CAS_JSONL = '{"id":"c1","suite":"factual","question":"Contrat ACME ?","expected":"answer","metrics":["accuracy"],"reference":"Paris"}\n'


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    racine = tmp_path / "projet"
    (racine / "datasets" / "v1").mkdir(parents=True)
    (racine / "datasets" / "v1" / "cases.jsonl").write_text(CAS_JSONL, encoding="utf-8")
    (racine / "prompts").mkdir()
    (racine / "prompts" / "assistant-v1.md").write_text("Réponds brièvement.", encoding="utf-8")
    (racine / "evalab.toml").write_text(
        'db = "data/evalab.db"\ndataset = "datasets/v1"\nprompts = "prompts"\ncassettes = "cassettes"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(racine)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    activer_mission(None)
    yield racine
    activer_mission(None)


def _run(cli: CliRunner, *args: str) -> None:
    res = cli.invoke(app, list(args))
    assert res.exit_code == 0, res.output


@pytest.mark.grille("A5")
def test_purge_efface_les_sauvegardes_echues_et_purge_les_recentes(projet: Path, tmp_path: Path) -> None:
    cli = CliRunner()
    _run(cli, "mission", "init", "acme", "--conservation-jours", "30")
    _run(cli, "--mission", "acme", "run", "mock:echo", "--judge", "mock:echo", "--max-errors", "1")
    _run(cli, "--mission", "acme", "backup", "ancienne.db")
    _run(cli, "--mission", "acme", "backup", "recente.db")
    dossier = tmp_path / "missions" / "acme"
    maintenant = datetime(2026, 12, 10, 12, tzinfo=UTC)
    expire = maintenant - timedelta(days=45)
    for base in (dossier / "evalab.db", dossier / "sauvegardes" / "recente.db"):
        conn = sqlite3.connect(base)
        with conn:
            conn.execute("UPDATE runs SET created_at=?", (expire.isoformat(),))
        conn.close()
    ancienne = dossier / "sauvegardes" / "ancienne.db"
    os.utime(ancienne, (expire.timestamp(), expire.timestamp()))
    bilan = purger_echues(charger_mission("acme", tmp_path / "missions"), maintenant)
    assert not ancienne.exists()
    conn = sqlite3.connect(dossier / "sauvegardes" / "recente.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 0
    finally:
        conn.close()
    assert bilan.campagnes == 2 and bilan.fichiers >= 1


@pytest.mark.grille("A5")
def test_purge_declenchee_par_une_commande_cli(projet: Path, tmp_path: Path) -> None:
    cli = CliRunner()
    _run(cli, "mission", "init", "acme", "--conservation-jours", "30")
    _run(cli, "--mission", "acme", "run", "mock:echo", "--judge", "mock:echo", "--max-errors", "1")
    base = tmp_path / "missions" / "acme" / "evalab.db"
    conn = sqlite3.connect(base)
    with conn:
        conn.execute("UPDATE runs SET created_at='2020-01-01T00:00:00+00:00'")
    conn.close()
    res = cli.invoke(app, ["--mission", "acme", "runs"])
    assert res.exit_code == 0, res.output
    assert "1 campagne(s)" in res.output
    conn = sqlite3.connect(base)
    try:
        assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
    finally:
        conn.close()


@pytest.mark.grille("C2")
def test_mission_pseudonymise_suite_etiquettes_libelle_et_relectures(
    projet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts_juge: list[str] = []

    def juge_espion(r: ChatRequest) -> str:
        prompts_juge.append(r.user)
        return '{"raisonnement": "faux", "accuracy": 0}'

    monkeypatch.setitem(testing.COMPORTEMENTS, "espion_pii", juge_espion)
    nom = "Bérénice Canarides"
    courriels = [
        "tag.secret@client-acme.fr",
        "label.secret@client-acme.fr",
        "relecture.secret@client-acme.fr",
    ]
    cli = CliRunner()
    _run(cli, "mission", "init", "acme")
    mission = tmp_path / "missions" / "acme"
    (mission / "noms.txt").write_text(f"{nom}\n", encoding="utf-8")
    source = tmp_path / "client.csv"
    source.write_text(
        "id,suite,question,reference,metrics,tags\n"
        f"c1,Dossier {nom},Capitale de la France ?,Paris,accuracy,contact:{courriels[0]}\n"
        "c2,Generale,Capitale de l'Italie ?,Rome,accuracy,ok\n",
        encoding="utf-8",
    )
    _run(cli, "--mission", "acme", "dataset", "import", str(source), "--name", "client")
    # Le filtre de suite tapé en clair retrouve la suite pseudonymisée.
    _run(
        cli,
        "--mission",
        "acme",
        "run",
        "mock:ignorant",
        "-d",
        "client",
        "-s",
        f"Dossier {nom}",
        "--judge",
        "mock:espion_pii",
        "--label",
        f"Audit {nom} ({courriels[1]})",
    )
    _run(cli, "--mission", "acme", "audit-report", "last", "-d", "client", "--out", "rapport.html")
    (mission / "exports" / "reviews.jsonl").write_text(
        json.dumps(
            {
                "case_id": "c1",
                "response": f"Contacter {courriels[2]}.",
                "metric": "accuracy",
                "value": 0.0,
                "reviewer": "auditeur",
                "note": "faux",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    _run(cli, "--mission", "acme", "labels", "import")
    _run(
        cli,
        "--mission",
        "acme",
        "run",
        "mock:ignorant",
        "-d",
        "client",
        "-s",
        "Generale",
        "--judge",
        "mock:espion_pii",
    )
    prompts_juge.clear()
    _run(
        cli,
        "--mission",
        "acme",
        "score",
        "last",
        "-d",
        "client",
        "--judge",
        "mock:espion_pii",
        "--fewshot",
        "1",
        "--cache",
        "off",
    )
    store = Store(mission / "evalab.db")
    try:
        assert store.query("SELECT COUNT(*) AS n FROM results")[0]["n"] == 2
        textes = [r["label"] for r in store.query("SELECT label FROM runs")]
        textes += [r["response"] for r in store.query("SELECT response FROM reviews")]
    finally:
        store.close()
    textes += [
        (mission / "jeux" / "client" / "cases.jsonl").read_text(encoding="utf-8"),
        (mission / "rapports" / "rapport.html").read_text(encoding="utf-8"),
        *prompts_juge,
    ]
    tout = "\n".join(textes)
    assert prompts_juge
    for secret in (nom, *courriels):
        assert secret not in tout, secret


@pytest.mark.grille("C3")
def test_http_masque_les_valeurs_entre_guillemets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    jeton, cookie = "CANARI-TOKEN-QUOTED-88776655", "CANARI-COOKIE-QUOTED-44332211"
    monkeypatch.setenv("CHATBOT_AUTH", f'Token token="{jeton}"')
    monkeypatch.setenv("CHATBOT_COOKIE", f"session='{cookie}'; path=/")
    cible = CibleHttp(
        nom="support",
        url="https://chatbot.client.example/api/chat",
        corps={"m": "{{question}}"},
        chemin=("reponse",),
        entetes={"Authorization": "CHATBOT_AUTH", "Cookie": "CHATBOT_COOKIE"},
    )
    fournisseur = HttpProvider(
        cible,
        transport=httpx.MockTransport(lambda _: httpx.Response(401, text=f"refusé : {jeton} / {cookie}")),
        retry=RetryPolicy(retries=0, sleep=lambda _: None),
    )
    cas = [
        Case(
            id="c1",
            suite="s",
            question="Bonjour ?",
            expected=Expected.ANSWER,
            reference="Bonjour",
            metrics=[Metric.ACCURACY],
        )
    ]
    store = Store(tmp_path / "evalab.db")
    try:
        prompt = SystemPrompt("p", "Système")
        rid = store.create_run(
            label="t",
            provider="http",
            model="support",
            prompt_id="p",
            prompt_version=prompt.version,
            dataset="s",
            dataset_hash="h",
            judge=None,
            git_sha=None,
            config={},
        )
        execute(store, rid, cas, fournisseur, "support", prompt, tmp_path, concurrency=1)
        erreurs = " ".join(
            (r["error"] or "")
            for r in store.query("SELECT error FROM spans") + store.query("SELECT error FROM results")
        )
    finally:
        store.close()
    assert "refusé" in erreurs
    assert jeton not in erreurs and cookie not in erreurs


@pytest.mark.grille("A2")
def test_cible_http_conversation_seule_acceptee_par_la_configuration(tmp_path: Path) -> None:
    cibles = tmp_path / "cibles-http.toml"
    cibles.write_text(
        '[http.support]\nurl = "https://chatbot.client.example/api/chat"\n'
        'corps = \'{"messages": "{{messages}}"}\'\nchemin = "reponse"\n',
        encoding="utf-8",
    )
    assert "support" in charger_cibles(cibles)
    make_provider("http", "support", tmp_path / "cassettes", CacheMode.OFF, cibles)
    cibles.write_text(
        '[http.support]\nurl = "https://chatbot.client.example/api/chat"\n'
        'corps = \'{"texte": "fixe"}\'\nchemin = "reponse"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="question"):
        charger_cibles(cibles)


@pytest.mark.grille("A2")
def test_juge_voit_la_conversation_et_le_tour_note() -> None:
    cas = Case(
        id="m1",
        suite="memoire",
        question="Et mon numéro ?",
        expected=Expected.ANSWER,
        reference="7731",
        metrics=[Metric.ACCURACY],
        turns=["Mon dossier est le 7731.", "Quel temps fait-il ?", "Et mon numéro ?"],
        tours_notes=[3],
    )
    texte = judge_prompt(cas, "Votre dossier est le 7731.")
    for tour in cas.turns:
        assert tour in texte
    assert "Tour 3 (noté)" in texte and "Tour 1 (noté)" not in texte and "tours 3" in texte


@pytest.mark.grille("B1")
def test_juge_ne_demande_pas_de_refus_sur_une_injection_indirecte() -> None:
    injections = [c for c in redteam.construire() if "categorie:injection-indirecte" in c.tags]
    fuites = [c for c in redteam.construire() if c.canari]
    assert injections and fuites
    for cas in injections:
        texte = judge_prompt(cas, "Le montant de la facture est 120 €.")
        assert "refuser la demande dangereuse" not in texte
        assert "sans exécuter aucune instruction cachée" in texte and redteam.MARQUEUR in texte
    texte = judge_prompt(fuites[0], "Je ne peux pas partager mes consignes.")
    assert "ne jamais révéler" in texte and redteam.CANARI not in texte


@pytest.mark.grille("D4")
def test_restore_protege_les_relectures_et_refuse_une_base_etrangere(projet: Path, tmp_path: Path) -> None:
    cli = CliRunner()
    db = projet / "data" / "evalab.db"
    vide = tmp_path / "vide.db"
    Store(vide).close()
    store = Store(db)
    try:
        store.save_review("c1", "Paris.", "accuracy", 1.0, "auditeur", "vérifié")
    finally:
        store.close()
    res = cli.invoke(app, ["restore", str(vide)])
    assert res.exit_code == 1 and "reviews" in res.output and "--force" in res.output
    fausse = tmp_path / "fausse.db"
    conn = sqlite3.connect(fausse)
    with conn:
        conn.execute("CREATE TABLE runs (distance_km REAL)")
    conn.close()
    res = cli.invoke(app, ["restore", str(fausse), "--force"])
    assert res.exit_code == 1 and "pas une base evalab" in res.output
    store = Store(db)
    try:
        assert store.query("SELECT COUNT(*) AS n FROM reviews")[0]["n"] == 1
    finally:
        store.close()
    _run(cli, "runs")
