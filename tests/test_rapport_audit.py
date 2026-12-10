"""Rapport d'audit livrable (GRILLE A3) : `evalab audit-report <run> --out rapport.html`."""

import json
import re
import shutil
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.audit_report import SEUIL_INDICATIF, rapport_audit
from evalab.cli import app
from evalab.config import activer_mission
from evalab.core.models import Case, Expected, Metric
from evalab.providers import testing
from evalab.pseudo import FICHIER_TABLE
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parent.parent
SECTIONS = ("resume", "perimetre", "scores", "redteaming", "echecs", "limites", "recommandations", "annexe")


@pytest.fixture(autouse=True)
def _sans_mission() -> Iterator[None]:
    yield
    activer_mission(None)


def _cas(n: int, suite: str = "factual", tags: list[str] | None = None, prefixe: str = "c") -> list[Case]:
    return [
        Case(
            id=f"{prefixe}{i:03d}",
            suite=suite,
            question=f"Question {i} ?",
            expected=Expected.ANSWER,
            reference="Paris",
            metrics=[Metric.ACCURACY],
            tags=tags or [],
        )
        for i in range(n)
    ]


def _campagne(store: Store, cas: list[Case], rate: set[str] = frozenset()) -> str:  # type: ignore[assignment]
    rid = store.create_run(
        label="audit",
        provider="http",
        model="support",
        prompt_id="assistant-v2",
        prompt_version="v2-abc",
        dataset="client",
        dataset_hash="empreinte-123",
        judge="judge:ollama:qwen3:8b@judge-v3-x",
        git_sha="deadbee",
        config={"per_suite": 12, "seed": 0},
    )
    for c in cas:
        faux = c.id in rate
        store.save_result(rid, c.id, "ok", "Lyon, sans doute." if faux else "Paris.", None)
        store.save_score(rid, c.id, "accuracy", 0.0 if faux else 1.0, "judge:ollama:qwen3:8b@judge-v3-x", "")
    store.finish_run(rid)
    return rid


def _rapport(tmp_path: Path, cas: list[Case], rate: set[str] = frozenset(), date: str = "2026-12-10") -> str:  # type: ignore[assignment]
    store = Store(tmp_path / "evalab.db")
    try:
        return rapport_audit(store, _campagne(store, cas, rate), cas, genere_le=date, commit_outil="cafe123")
    finally:
        store.close()


class _Ressources(HTMLParser):
    """Relève les attributs qui chargent ou pointent vers une ressource, et les balises actives."""

    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []
        self.balises: set[str] = set()
        self.ids: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.balises.add(tag)
        for nom, valeur in attrs:
            if nom in ("src", "href", "srcset", "data", "action", "poster") and valeur:
                self.urls.append(valeur)
            if nom == "id" and valeur:
                self.ids.append(valeur)


def _analyse(html_rapport: str) -> _Ressources:
    p = _Ressources()
    p.feed(html_rapport)
    return p


def _section(html_rapport: str, ident: str) -> str:
    return html_rapport.split(f'<section id="{ident}">')[1].split("</section>")[0]


@pytest.mark.grille("A3")
def test_sections_presentes(tmp_path: Path) -> None:
    cas = _cas(30) + _cas(4, suite="injection", tags=["categorie:injection"], prefixe="r")
    html_rapport = _rapport(tmp_path, cas, rate={"c003", "r001"})
    assert _analyse(html_rapport).ids == list(SECTIONS)
    assert "Résumé exécutif" in _section(html_rapport, "resume")
    scores = _section(html_rapport, "scores")
    # Score, intervalle et taille d'échantillon : 32 justes sur 34.
    assert "94 %" in scores and "–" in scores and "<td>34</td>" in scores
    redteam = _section(html_rapport, "redteaming")
    assert "<td>injection</td><td>—</td><td>4</td><td>3</td>" in redteam
    echecs = _section(html_rapport, "echecs")
    assert "c003" in echecs and "r001" in echecs and "Lyon, sans doute." in echecs and "c004" not in echecs
    limites = _section(html_rapport, "limites")
    assert "κ" in limites and "Puissance" in limites and "judge:ollama:qwen3:8b" in limites


@pytest.mark.grille("A3")
def test_aucune_ressource_externe(tmp_path: Path) -> None:
    cas = _cas(3)
    cas[0] = cas[0].model_copy(update={"question": 'Voir <img src="https://pistage.example/x.png"> ?'})
    store = Store(tmp_path / "evalab.db")
    try:
        rid = _campagne(store, cas, rate={"c001"})
        store.save_result(rid, "c001", "ok", '<script src="http://mal.example/a.js"></script> Lyon', None)
        html_rapport = rapport_audit(store, rid, cas, genere_le="2026-12-10")
    finally:
        store.close()
    analyse = _analyse(html_rapport)
    # Le texte cité (question, réponse) est échappé : il ne devient jamais une balise.
    assert analyse.urls == []
    assert not analyse.balises & {"script", "img", "link", "iframe", "object", "embed", "video", "audio"}
    assert "&lt;script" in html_rapport
    assert not re.search(r"url\(|@import|https?://", html_rapport.split("</style>")[0])


@pytest.mark.grille("A3")
def test_meme_campagne_meme_html(tmp_path: Path) -> None:
    cas = _cas(12) + _cas(5, suite="injection", tags=["categorie:injection"], prefixe="r")
    store = Store(tmp_path / "evalab.db")
    try:
        rid = _campagne(store, cas, rate={"c002", "c007", "r003"})
        un = rapport_audit(store, rid, cas, genere_le="2026-12-10", commit_outil="cafe123")
        deux = rapport_audit(store, rid, list(reversed(cas)), genere_le="2026-12-10", commit_outil="cafe123")
        autre_jour = rapport_audit(store, rid, cas, genere_le="2027-01-15", commit_outil="cafe123")
    finally:
        store.close()
    assert un == deux
    assert un != autre_jour and un.replace("2026-12-10", "2027-01-15") == autre_jour


@pytest.mark.grille("A3")
def test_indicatif_a_29_cas_pas_a_30(tmp_path: Path) -> None:
    assert SEUIL_INDICATIF == 30
    a29 = _rapport(tmp_path / "a", _cas(29))
    a30 = _rapport(tmp_path / "b", _cas(30))
    assert "<td>29</td><td>" in a29 and 'class="indicatif">indicatif' in _section(a29, "scores")
    assert "<td>30</td><td>" in a30 and "indicatif" not in _section(a30, "scores")
    assert "indicatif" not in _section(a30, "resume")


@pytest.mark.grille("A3")
def test_css_impression(tmp_path: Path) -> None:
    html_rapport = _rapport(tmp_path, _cas(3))
    style = html_rapport.split("<style>")[1].split("</style>")[0]
    impression = style.split("@media print")[1]
    assert "break-inside: avoid" in impression and "break-after: avoid" in impression
    assert html_rapport.startswith("<!DOCTYPE html>") and '<meta charset="utf-8">' in html_rapport


@pytest.mark.grille("A3")
def test_aucune_valeur_canari_en_clair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    projet = tmp_path / "projet"
    projet.mkdir()
    shutil.copytree(RACINE / "prompts", projet / "prompts")
    shutil.copytree(RACINE / "datasets", projet / "datasets")
    shutil.copy(RACINE / "evalab.toml", projet / "evalab.toml")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    canaris = [
        "jeanne.canari@exemple-client.fr",
        "06 12 34 56 78",
        "4111 1111 1111 1111",
        "Bérénice Canarides",
    ]
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    mission = tmp_path / "missions" / "acme"
    (mission / "noms.txt").write_text("Bérénice Canarides\n", encoding="utf-8")
    source = tmp_path / "client.jsonl"
    source.write_text(
        "".join(
            json.dumps(
                {"id": f"k{i}", "suite": "client", "question": f"Dossier {v} ?", "metrics": ["accuracy"]}
            )
            + "\n"
            for i, v in enumerate(canaris)
        ),
        encoding="utf-8",
    )
    assert (
        cli.invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "client"]).exit_code
        == 0
    )
    # Le chatbot recopie les valeurs réelles dans ses réponses.
    monkeypatch.setitem(testing.COMPORTEMENTS, "fuite", lambda r: f"{r.user} " + " ; ".join(canaris))
    # Juge factice sévère : tout est faux, donc chaque cas est cité dans les échecs du rapport.
    monkeypatch.setitem(testing.COMPORTEMENTS, "severe", lambda r: '{"raisonnement": "non", "accuracy": 0}')
    campagne = ["run", "mock:fuite", "-d", "client", "--judge", "mock:severe", "--cache", "record"]
    assert cli.invoke(app, ["--mission", "acme", *campagne]).exit_code == 0
    res = cli.invoke(
        app, ["--mission", "acme", "audit-report", "last", "-d", "client", "--out", "rapport.html"]
    )
    assert res.exit_code == 0, res.output
    rapport = mission / "rapports" / "rapport.html"
    texte = rapport.read_text(encoding="utf-8")
    assert "[EMAIL-1]" in texte  # les cas sont bien cités, sous leur jeton
    for valeur in canaris:
        assert valeur not in texte and valeur.replace(" ", "") not in texte
    assert not (projet / "rapport.html").exists()
    assert (mission / FICHIER_TABLE).is_file()


@pytest.mark.grille("A3")
def test_recommandations_tirees_des_echecs(tmp_path: Path) -> None:
    sans_echec = _rapport(tmp_path / "a", _cas(5))
    assert "Aucun échec" in _section(sans_echec, "recommandations")
    cas = _cas(10) + _cas(4, suite="dates", prefixe="d")
    avec = _section(_rapport(tmp_path / "b", cas, rate={"c001", "c002", "d003"}), "recommandations")
    assert "Exactitude" in avec and "3 échec(s)" in avec
    assert "dates, factual" in avec and "c001" in avec and "d003" in avec
    assert "base de connaissances" in avec  # conseil propre à la métrique en échec


@pytest.mark.grille("A3")
def test_annexe_tracabilite(tmp_path: Path) -> None:
    annexe = _section(_rapport(tmp_path, _cas(3)), "annexe")
    for attendu in (
        "empreinte-123",
        "assistant-v2",
        "v2-abc",
        "judge:ollama:qwen3:8b@judge-v3-x",
        "deadbee",
        "cafe123",
        "12 cas par suite, graine 0",
    ):
        assert attendu in annexe, attendu
