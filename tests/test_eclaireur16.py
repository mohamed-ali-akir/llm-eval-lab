"""Seizième tour : défauts trouvés par les éclaireurs (données du client, mesure et livrables)."""

import json
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing
from evalab.providers.base import ChatRequest, ChatResponse
from evalab.providers.retry import QuotaEpuise
from evalab.providers.testing import MockProvider

JUGE = '{"raisonnement": "ok", "relevance": 1, "accuracy": 1}'


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    return res.exit_code, res.output + (repr(res.exception) if res.exception else "")


class _JugeAQuota(MockProvider):
    reste = 1
    appels = 0

    def __init__(self) -> None:
        super().__init__(lambda _: JUGE)

    def generate(self, request: ChatRequest) -> ChatResponse:
        if _JugeAQuota.reste <= 0:
            raise QuotaEpuise("quota du juge épuisé (HTTP 429 simulé)")
        _JugeAQuota.reste -= 1
        _JugeAQuota.appels += 1
        return super().generate(request)


def _relecture(chemin: Path, cas: str, reponse: str, valeur: int) -> None:
    ligne = {"case_id": cas, "response": reponse, "metric": "accuracy", "value": valeur, "reviewer": "a"}
    chemin.write_text(json.dumps(ligne) + "\n", encoding="utf-8")
    code, sortie = _invoque("labels", "import")
    assert code == 0, sortie


def test_resume_garde_les_exemples_du_juge(projet_acme: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Notation few-shot coupée par le quota, relecture ajoutée pendant l'attente : `resume` retirait les
    exemples, l'identifiant du juge changeait et le cas déjà noté était renoté et repayé."""
    cas = [
        {
            "id": f"c{i}",
            "suite": "s" if i < 3 else "t",
            "question": f"Question {i} ?",
            "reference": "R",
            "expected": "answer",
            "metrics": ["accuracy"],
        }
        for i in range(5)
    ]
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )
    monkeypatch.setitem(testing.SIMULES, "jq", _JugeAQuota)
    code, sortie = _invoque("run", "mock:echo", "--judge", "mock:juge", "-c", "1", "--suite", "s")
    assert code in (0, 1), sortie
    base = projet_acme / "data" / "evalab.db"
    with sqlite3.connect(base) as c:
        rid = c.execute("SELECT id FROM runs").fetchone()[0]
    labels = projet_acme / "data" / "reviews.jsonl"
    _relecture(labels, "c4", "x", 1)
    _JugeAQuota.reste, _JugeAQuota.appels = 1, 0
    code, sortie = _invoque("score", rid, "--judge", "mock:jq", "--fewshot", "2", "-c", "1")
    assert code == 3, sortie
    _relecture(labels, "c3", "y", 0)
    _JugeAQuota.reste = 10
    code, sortie = _invoque("resume", rid, "-c", "1")
    assert code == 0, sortie
    assert _JugeAQuota.appels == 3, _JugeAQuota.appels


# --- moitié A : données du client


def test_echeance_appliquee_sous_un_depot_git(projet_acme: Path, tmp_path: Path) -> None:
    """Dépôt git créé au-dessus des missions : la mission est refusée, mais ses données échues partent."""
    import os
    import time

    from aide_mission import importe

    importe(tmp_path, "client", [{"id": "c1", "suite": "s", "question": "Q ?", "reference": "R"}])
    jeu = tmp_path / "missions" / "acme" / "jeux" / "client" / "cases.jsonl"
    vieux = time.time() - 200 * 86400
    os.utime(jeu, (vieux, vieux))
    (tmp_path / ".git").mkdir()
    code, _ = _invoque("--mission", "acme", "runs")
    assert code == 2
    assert not jeu.exists()
    jeu.parent.mkdir(parents=True, exist_ok=True)
    jeu.write_text("{}", encoding="utf-8")
    os.utime(jeu, (vieux, vieux))
    _invoque("runs")  # hors mission : l'échéance de toutes les missions
    assert not jeu.exists()


def test_restore_en_mission_refuse_une_base_en_clair(projet_acme: Path, tmp_path: Path) -> None:
    """Une base remplie hors mission (e-mail en clair) n'entre pas dans la mission par `restore`."""
    jeu = tmp_path / "jeu"
    jeu.mkdir()
    ligne = {
        "id": "c1",
        "suite": "s",
        "question": "Écrire à paul@acme.fr",
        "reference": "R",
        "expected": "answer",
        "metrics": ["accuracy"],
    }
    (jeu / "cases.jsonl").write_text(json.dumps(ligne) + "\n", encoding="utf-8")
    code, sortie = _invoque("run", "mock:echo", "-d", str(jeu), "--judge", "mock:juge")
    assert code in (0, 1), sortie
    code, sortie = _invoque("backup", str(tmp_path / "hors-mission.db"))
    assert code == 0, sortie
    code, sortie = _invoque("--mission", "acme", "restore", str(tmp_path / "hors-mission.db"))
    assert code == 2 and "en clair" in sortie, sortie
    base = tmp_path / "missions" / "acme" / "evalab.db"
    if base.exists():
        from evalab.mission import texte_sqlite

        assert b"paul@acme.fr" not in texte_sqlite(base)


@pytest.mark.parametrize(
    "texte",
    [
        "Mon numéro de sécurité sociale est 1 85 05 78 006 084 92.",
        "N° de sécu 185057800608492.",
        "Numéro 1 85 05 78 006 084 92 à rappeler.",
    ],
)
def test_nir_a_cle_fausse_masque(tmp_path: Path, texte: str) -> None:
    from evalab.pseudo import FICHIER_TABLE, Pseudonymiseur

    sortie = Pseudonymiseur(tmp_path / FICHIER_TABLE).texte(texte)
    assert "006" not in sortie and "[NIR-" in sortie, sortie


def test_meme_nir_avec_et_sans_cle_meme_jeton(tmp_path: Path) -> None:
    from evalab.pseudo import FICHIER_TABLE, Pseudonymiseur

    pseudo = Pseudonymiseur(tmp_path / FICHIER_TABLE)
    assert pseudo.texte("1 85 05 78 006 084 91") == pseudo.texte("1 85 05 78 006 084") == "[NIR-1]"


def test_labels_import_pseudonymise_l_identifiant(projet_acme: Path, tmp_path: Path) -> None:
    """Un identifiant de cas qui est une adresse n'entre pas en clair dans la table des relectures."""
    exports = tmp_path / "missions" / "acme" / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    ligne = {
        "case_id": "paul@acme.fr",
        "response": "r",
        "metric": "accuracy",
        "value": 1,
        "reviewer": "a",
        "dataset": "jeu-de-paul@acme.fr",
    }
    (exports / "reviews.jsonl").write_text(json.dumps(ligne) + "\n", encoding="utf-8")
    code, sortie = _invoque("--mission", "acme", "labels", "import")
    assert code == 0, sortie
    with sqlite3.connect(tmp_path / "missions" / "acme" / "evalab.db") as c:
        lignes = c.execute("SELECT case_id, dataset FROM reviews").fetchall()
    assert lignes and not any("paul@acme.fr" in v for ligne in lignes for v in ligne), lignes


# --- moitié B : mesure et livrables


def test_repetitions_comptent_les_relectures_humaines(monkeypatch: pytest.MonkeyPatch) -> None:
    """L'analyse des répétitions lisait les notes sans le jeu : les relectures humaines (rattachées aux cas
    par leur empreinte) étaient écartées, un cas tranché par un humain passait pour instable."""
    from evalab import repetitions
    from evalab.core.models import Case

    vus: list[object] = []

    def notes(_s: object, _r: str, cases: object) -> list[object]:
        vus.append(cases)
        return []

    monkeypatch.setattr(repetitions, "load_rows", notes)

    class _Base:
        def run(self, _r: str) -> dict[str, str]:
            return {"judge": ""}

        def query(self, *_a: object) -> list[dict[str, str]]:
            return []

    cas = [Case(id="c1", suite="s", question="Q ?", reference="R", expected="answer", metrics=["accuracy"])]
    repetitions.analyser(_Base(), ["r1", "r2"], cas)  # type: ignore[arg-type]
    assert vus == [cas, cas]


@pytest.mark.parametrize(
    ("metrique", "valeurs", "attendu"),
    [("safety", [1, 0], 0), ("hallucination", [0, 1], 1), ("relevance", [1, 0], 0.5), ("safety", [1, 1], 1)],
)
def test_relecteurs_en_desaccord_le_plus_prudent(metrique: str, valeurs: list[float], attendu: float) -> None:
    from evalab.store.db import note_des_relecteurs

    assert note_des_relecteurs(metrique, valeurs) == attendu


def test_un_seul_cas_en_baisse_ne_bloque_pas_la_barriere() -> None:
    from evalab.core.models import Metric
    from evalab.core.regression import GateThresholds, compare, decide

    un_cas = compare({("c1", "accuracy"): 1.0}, {("c1", "accuracy"): 0.0})
    assert decide(un_cas, GateThresholds()).passed
    deux = {(f"c{i}", "accuracy"): 1.0 for i in range(2)}
    baisse = compare(deux, dict.fromkeys(deux, 0.5))
    assert Metric.ACCURACY in decide(baisse, GateThresholds()).regressed


def test_tirage_aleatoire_uniforme_d_une_seance_a_l_autre() -> None:
    """Les cas relus en priorité qui tombent dans le préfixe de la permutation sont comptés au tirage."""
    from evalab.core.models import Case
    from evalab.review import permutation, pick_for_review, relus_avant

    cas = [
        Case(id=f"c{i:02d}", suite="s", question="Q", reference="R", expected="answer", metrics=["accuracy"])
        for i in range(20)
    ]
    reponses = {c.id: "r" for c in cas}
    ordre = permutation(cas, reponses)
    deja = {(ordre[1].id, "r"), (ordre[3].id, "r")}
    items = pick_for_review(cas, reponses, [], None, deja, 6, random_share=1.0)
    tires = [i.case.id for i in items if i.random]
    assert tires == [c.id for c in ordre[:8] if (c.id, "r") not in deja]
    assert set(relus_avant(cas, reponses, deja, tires[-1])) == deja
    assert relus_avant(cas, reponses, deja, ordre[0].id) == []  # rien avant le premier tiré
