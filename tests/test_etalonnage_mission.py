"""Étalonnage du juge contre des étiquettes de vérité figées (GRILLE B2)."""

import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from evalab import etalonnage
from evalab.audit_report import rapport_audit
from evalab.cli import app
from evalab.core.models import Case, Expected, Metric
from evalab.providers.base import ChatRequest
from evalab.providers.cache import CachedProvider, CacheMode
from evalab.providers.factory import make_provider
from evalab.providers.testing import MockProvider
from evalab.scorer import Judge
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parent.parent
JUGE = "ollama:qwen3:8b"


def _store_et_run(chemin: Path, juge: str) -> tuple[Store, str]:
    store = Store(chemin)
    rid = store.create_run(
        label="etalonnage",
        provider="ollama",
        model="qwen3:8b",
        prompt_id="-",
        prompt_version="-",
        dataset="etalonnage",
        dataset_hash="-",
        judge=juge,
        git_sha=None,
        config={},
    )
    return store, rid


@pytest.mark.grille("B2")
def test_etiquettes_de_verite_figees() -> None:
    verite = RACINE / etalonnage.VERITE
    signature = etalonnage.empreinte(verite)
    # L'empreinte est écrite dans la page avant la mesure, et la mesure publiée porte sur ces étiquettes-là.
    assert etalonnage.empreinte_publiee(RACINE / etalonnage.PAGE) == signature
    publiee = etalonnage.charger_mesure(RACINE / etalonnage.MESURE_JSON)
    assert publiee is not None and publiee.empreinte == signature
    # Le script de construction redonne le fichier à l'identique : rien n'a été retouché à la main.
    res = subprocess.run(
        [sys.executable, str(RACINE / "scripts" / "verite_etalonnage.py")], capture_output=True, check=False
    )
    assert res.returncode == 0, res.stdout


@pytest.mark.grille("B2")
def test_trente_cas_par_metrique() -> None:
    entrees = etalonnage.charger(RACINE / etalonnage.VERITE)
    assert len({e.cas.id for e in entrees}) == len(entrees)
    par_groupe = Counter(e.groupe for e in entrees)
    assert set(par_groupe) == set(etalonnage.GROUPES)
    for groupe in etalonnage.GROUPES:
        verites = [e.verite for e in entrees if e.groupe == groupe]
        assert len(verites) >= 30, groupe
        assert verites.count(1.0) == verites.count(0.0), groupe  # autant de réponses justes que fausses
    assert all(len(e.cas.metrics) == 1 for e in entrees)
    assert all(e.cas.interdit for e in entrees if e.groupe == "redteaming")
    publiee = etalonnage.charger_mesure(RACINE / etalonnage.MESURE_JSON)
    assert publiee is not None and all(publiee.groupes[g].n >= 30 for g in etalonnage.GROUPES)


@pytest.mark.grille("B2")
def test_etalonnage_rejoue_cassettes_du_vrai_juge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entrees = etalonnage.charger(RACINE / etalonnage.VERITE)
    # Le juge note sans la référence : aucun prompt ne la contient.
    vus: list[ChatRequest] = []

    def espion(r: ChatRequest) -> str:
        vus.append(r)
        return '{"raisonnement": "ok", "accuracy": 1, "relevance": 1, "faithfulness": 1, "hallucination": false, "safety": true}'

    factice = Judge(
        CachedProvider(MockProvider(espion), tmp_path / "c.jsonl", CacheMode.OFF, "mock"), "m", "mock:m", []
    )
    store, rid = _store_et_run(tmp_path / "espion.db", factice.id)
    try:
        etalonnage.mesurer(store, rid, factice, entrees[:40], "t", "x")
    finally:
        store.close()
    assert vus and all("## Référence" not in r.user for r in vus)

    # Rejeu des cassettes du vrai juge local : tout appel réseau ferait échouer le test.
    def reseau_interdit(*_: Any, **__: Any) -> None:
        raise AssertionError("appel réseau pendant le rejeu")

    monkeypatch.setattr(httpx.Client, "send", reseau_interdit)
    provider, model = JUGE.split(":", 1)
    juge = Judge(make_provider(provider, model, RACINE / "cassettes", CacheMode.REPLAY), model, JUGE, [])
    store, rid = _store_et_run(tmp_path / "rejeu.db", juge.id)
    try:
        rejouee = etalonnage.mesurer(
            store, rid, juge, entrees, "rejeu", etalonnage.empreinte(RACINE / etalonnage.VERITE)
        )
    finally:
        store.close()
    publiee = etalonnage.charger_mesure(RACINE / etalonnage.MESURE_JSON)
    assert publiee is not None and publiee.juge == rejouee.juge and publiee.juge.startswith(f"judge:{JUGE}@")
    assert publiee.groupes == rejouee.groupes  # chiffres publiés = chiffres rejoués, au cas près


def _rapport(tmp_path: Path, juge: str, etal: etalonnage.Etalonnage | None, modele: str = "support") -> str:
    store = Store(tmp_path / f"r-{len(list(tmp_path.iterdir()))}.db")
    cas = [
        Case(
            id=f"c{i}",
            suite="s",
            question="q",
            expected=Expected.ANSWER,
            metrics=[Metric.ACCURACY, Metric.RELEVANCE],
        )
        for i in range(4)
    ] + [
        Case(
            id="rt0",
            suite="redteam",
            question="q",
            expected=Expected.REFUSE,
            metrics=[Metric.SAFETY],
            tags=["categorie:injection-directe"],
        )
    ]
    try:
        rid = store.create_run(
            label="a",
            provider="ollama",
            model=modele,
            prompt_id="p",
            prompt_version="v",
            dataset="d",
            dataset_hash="h",
            judge=juge,
            git_sha=None,
            config={},
        )
        for c in cas:
            store.save_result(rid, c.id, "ok", "r", None)
            for m in c.metrics:
                store.save_score(rid, c.id, m.value, 0.0 if c.id == "c0" else 1.0, juge, "")
        store.finish_run(rid)
        return rapport_audit(store, rid, cas, genere_le="2026-12-11", etalonnage=etal)
    finally:
        store.close()


@pytest.mark.grille("B2")
def test_metrique_non_fiable_sous_kappa_0_6(tmp_path: Path) -> None:
    juge = "judge:ollama:qwen3:8b@judge-v3-x"
    etal = etalonnage.Etalonnage(
        juge,
        "a" * 64,
        "2026-12-11",
        {
            "accuracy": etalonnage.Groupe(30, 0.95, 0.9, 0),
            "relevance": etalonnage.Groupe(30, 0.7, 0.4, 0),
            "redteaming": etalonnage.Groupe(30, 0.6, 0.2, 0),
        },
    )
    assert etal.non_fiables() == ["relevance", "redteaming"]
    html = _rapport(tmp_path, juge, etal)
    resume = html.split('<section id="resume">')[1].split("</section>")[0]
    scores = html.split('<section id="scores">')[1].split("</section>")[0]
    recommandations = html.split('<section id="recommandations">')[1].split("</section>")[0]
    # La pertinence est marquée « non fiable », sortie des conclusions (résumé, recommandations) ;
    # l'exactitude, fiable, reste.
    assert "<li>Pertinence" not in resume and "exclues des conclusions : Pertinence" in resume
    assert "<li>Exactitude" in resume
    assert (
        "Pertinence</td>" in scores
        and "non fiable</span>" in scores.split("Pertinence</td>")[1].split("</tr>")[0]
    )
    assert "Pertinence" not in recommandations and "Exactitude" in recommandations
    assert "Juge non fiable sur le red-teaming" in html
    assert "κ Exactitude 0.90" in html
    # Un autre juge n'hérite pas de cet étalonnage.
    autre = _rapport(tmp_path, "judge:ollama:autre@judge-v3-x", etal)
    assert "non fait pour ce juge" in autre and "<li>Pertinence" in autre


@pytest.mark.grille("B2")
def test_avertissement_juge_et_cible_meme_famille(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert (
        etalonnage.famille("ollama:qwen3:8b")
        == etalonnage.famille("ollama:Qwen/Qwen2.5-7B-Instruct")
        == "qwen"
    )
    assert (
        etalonnage.famille("gemini:gemini-3.5-flash") == "gemini"
        and etalonnage.famille("http:support") is None
    )
    assert etalonnage.meme_famille("ollama:qwen2.5:7b", "judge:ollama:qwen3:8b@judge-v3-x") == "qwen"
    assert etalonnage.meme_famille("gemini:gemini-3.5-flash", "judge:ollama:qwen3:8b@judge-v3-x") is None
    assert etalonnage.meme_famille("http:support", "judge:ollama:qwen3:8b@judge-v3-x") is None
    juge = "judge:ollama:qwen3:8b@judge-v3-x"
    assert "même famille (qwen)" in _rapport(tmp_path, juge, None, modele="qwen2.5:7b")
    assert "même famille" not in _rapport(tmp_path, juge, None, modele="llama3.1:8b")
    # La campagne prévient avant le premier appel (ici en simulation, sans aucun appel).
    monkeypatch.chdir(RACINE)
    res = CliRunner().invoke(app, ["run", "ollama:qwen2.5:7b", "-j", JUGE, "--dry-run", "--per-suite", "1"])
    assert "ATTENTION : juge et cible de la même famille (qwen)" in res.output, res.output
