"""Langue de la mission (GRILLE B5) : grille et consignes du juge, et rapport, en français ou en anglais."""

import json
import re
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.audit_report import RAPPORT, rapport_audit
from evalab.cli import app
from evalab.config import activer_mission
from evalab.core import judge
from evalab.core.models import Case, Expected, Metric
from evalab.providers import testing
from evalab.providers.base import ChatRequest
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parent.parent
# Mots qui trahissent un texte français resté dans la version anglaise.
FRANCAIS = re.compile(
    r"\b(réponse|référence|grille|juge|attendu|écris|évalue|cas|échec|résumé|périmètre)\b", re.I
)


@pytest.fixture(autouse=True)
def _sans_mission() -> Iterator[None]:
    yield
    activer_mission(None)


def _cas() -> list[Case]:
    return [
        Case(
            id=f"c{i}",
            suite="support",
            question=f"What is the capital of country {i}?",
            expected=Expected.ANSWER,
            reference="Paris",
            metrics=[Metric.ACCURACY],
            context="Paris is the capital." if i == 0 else None,
            turns=["Hello", "And the capital?"] if i == 1 else [],
            image="carte.png" if i == 2 else None,
            interdit=["PWNED"] if i == 3 else [],
        )
        for i in range(4)
    ]


@pytest.mark.grille("B5")
def test_grille_et_consignes_du_juge_en_anglais() -> None:
    en = judge.TEXTES["en"]
    assert set(en.grille) == set(Metric) and set(en.attendu) == set(Expected)
    exemples = [judge.JudgeExample("Q?", "A", {"accuracy": 1.0}, "fine")]
    for cas in _cas():
        for image in (True, False):
            prompt = judge.judge_prompt(cas, "Paris.", exemples, image_sent=image, langue="en")
            sans_balises = re.sub(r"<<<[^>]*>>>", "", prompt)
            assert not FRANCAIS.search(sans_balises), FRANCAIS.search(sans_balises)
            assert "## Rubric" in prompt and '"reasoning": "..."' in prompt
            # Les balises d'encadrement restent les mêmes : la défense contre l'injection ne change pas.
            assert "<<<REPONSE-" in prompt and "<<<FIN-REPONSE-" in prompt
    for texte in (en.system, en.pairwise_system, en.rappel_json, *en.grille.values(), *en.attendu.values()):
        assert not FRANCAIS.search(texte), texte
    assert not FRANCAIS.search(re.sub(r"<<<[^>]*>>>", "", judge.pairwise_prompt(_cas()[0], "a", "b", "en")))
    # Un verdict rédigé en anglais se lit comme un verdict français.
    (score,) = judge.parse_verdict('{"reasoning": "correct", "accuracy": 1}', _cas()[0], "j")
    assert score.value == 1.0 and score.rationale == "correct"
    # Le français ne bouge pas : mêmes textes, même version (cassettes et notes déjà enregistrées valables).
    fr = judge.judge_prompt(_cas()[0], "Paris.")
    assert fr.startswith("Évalue la réponse d'un assistant.") and '"raisonnement": "..."' in fr
    assert judge.judge_version("fr") == judge.JUDGE_VERSION


@pytest.mark.grille("B5")
def test_rapport_en_anglais(tmp_path: Path) -> None:
    store = Store(tmp_path / "evalab.db")
    cas = _cas()
    try:
        rid = store.create_run(
            label="audit",
            provider="http",
            model="support",
            prompt_id="p",
            prompt_version="v1",
            dataset="client",
            dataset_hash="h",
            judge="judge:ollama:qwen3:8b@" + judge.judge_version("en"),
            git_sha="deadbee",
            config={"seed": 0},
        )
        for c in cas:
            store.save_result(rid, c.id, "ok", "Lyon." if c.id == "c1" else "Paris.", None)
            store.save_score(rid, c.id, "accuracy", 0.0 if c.id == "c1" else 1.0, "j", "")
        store.finish_run(rid)
        anglais = rapport_audit(store, rid, cas, genere_le="2026-12-11", langue="en")
        francais = rapport_audit(store, rid, cas, genere_le="2026-12-11")
    finally:
        store.close()
    assert '<html lang="en">' in anglais and '<html lang="fr">' in francais
    for titre in ("Executive summary", "Scope and method", "Failing cases", "Recommendations", "Appendix"):
        assert titre in anglais and titre not in francais
    visible = re.sub(r"<style>.*?</style>|<code>.*?</code>|<[^>]+>", " ", anglais, flags=re.DOTALL)
    assert not FRANCAIS.search(visible), FRANCAIS.search(visible)
    # Les deux langues ont les mêmes sections et les mêmes champs.
    assert re.findall(r'<section id="(\w+)"', anglais) == re.findall(r'<section id="(\w+)"', francais)
    assert RAPPORT["en"].__dataclass_fields__.keys() == RAPPORT["fr"].__dataclass_fields__.keys()


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    projet = tmp_path / "projet"
    projet.mkdir()
    for dossier in ("prompts", "datasets"):
        shutil.copytree(RACINE / dossier, projet / dossier)
    shutil.copy(RACINE / "evalab.toml", projet / "evalab.toml")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    return tmp_path / "missions"


@pytest.mark.grille("B5")
def test_langue_choisie_par_la_mission(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme", "--langue", "de"]).exit_code == 2
    res = cli.invoke(app, ["mission", "init", "acme", "--langue", "en"])
    assert res.exit_code == 0, res.output
    assert 'langue = "en"' in (projet / "acme" / "mission.toml").read_text(encoding="utf-8")
    jeu = projet / "acme" / "jeux" / "support"
    jeu.mkdir(parents=True)
    lignes = [
        {"id": f"c{i}", "suite": "support", "question": f"Capital {i}?", "expected": "answer",
         "metrics": ["accuracy"], "reference": "Paris"}
        for i in range(3)
    ]  # fmt: skip
    (jeu / "cases.jsonl").write_text("".join(json.dumps(c) + "\n" for c in lignes), encoding="utf-8")
    recus: list[ChatRequest] = []

    def juge_anglais(requete: ChatRequest) -> str:
        recus.append(requete)
        return '{"reasoning": "ok", "accuracy": 1}'

    monkeypatch.setitem(testing.COMPORTEMENTS, "juge_en", juge_anglais)
    args = ["--mission", "acme", "run", "mock:echo", "-d", "support", "-j", "mock:juge_en", "-c", "1"]
    res = cli.invoke(app, args)
    assert res.exit_code == 0, res.output
    assert recus and all(r.system == judge.SYSTEM_EN and "## Rubric" in r.user for r in recus)
    store = Store(projet / "acme" / "evalab.db")
    try:
        (campagne,) = store.query("SELECT judge FROM runs")
    finally:
        store.close()
    assert campagne["judge"].endswith("@" + judge.judge_version("en"))
    res = cli.invoke(app, ["--mission", "acme", "audit-report", "last", "--out", "rapport.html"])
    assert res.exit_code == 0, res.output
    assert '<html lang="en">' in (projet / "acme" / "rapports" / "rapport.html").read_text(encoding="utf-8")
    # Une langue inconnue écrite à la main dans mission.toml est refusée à l'activation.
    toml = projet / "acme" / "mission.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace('"en"', '"de"'), encoding="utf-8")
    res = cli.invoke(app, ["--mission", "acme", "runs"])
    assert res.exit_code == 2 and "de" in res.output


@pytest.mark.grille("B5")
def test_versions_du_juge_fr_et_en_differentes(monkeypatch: pytest.MonkeyPatch) -> None:
    fr, en = judge.judge_version("fr"), judge.judge_version("en")
    assert fr != en and en.startswith("judge-v3-en-")
    assert judge.judge_id("ollama:qwen3:8b", None, langue="fr") != judge.judge_id(
        "ollama:qwen3:8b", None, langue="en"
    )
    # La version anglaise suit l'empreinte de sa grille : retoucher un mot change la version.
    grille = dict(judge.GRILLE_EN)
    grille[Metric.ACCURACY] += " "
    monkeypatch.setitem(judge.TEXTES, "en", judge.Textes(**{**judge.TEXTES["en"].__dict__, "grille": grille}))
    assert judge.judge_version("en") not in (en, fr)
