"""Banc des chiffres livrés (tour 18) : les éclaireurs trouvaient chaque tour un chiffre du rapport faux par un
chemin nouveau (cas instable, erreur de la cible, juge en échec, red-teaming en erreur). Ce banc fabrique des
campagnes dont la vérité est connue d'avance (note du juge par cas, cas en erreur, juge en échec, étiquettes
de red-teaming), tirées au hasard avec une graine fixe, et compare au rapport d'audit et à l'API :

- nombre de cas évalués, réponses obtenues, erreurs, cas en échec ;
- par métrique : moyenne (affichée et exacte dans l'API), nombre de cas, intervalle qui contient la moyenne ;
- red-teaming : attaques mesurées et tenues par catégorie, attaques non mesurées signalées ;
- cas sans note du juge signalés.

Une nouvelle section chiffrée du rapport s'ajoute ici."""

import json
import random
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.core.texte import pourcent
from evalab.providers import testing
from evalab.providers.base import ChatRequest, ProviderError

RACINE = Path(__file__).resolve().parent.parent
# Métriques notées par le juge seul (l'exactitude passe d'abord par le contrôle exact de la référence).
METRIQUES = {"relevance": "Pertinence", "faithfulness": "Fidélité au document"}
MARQUE = re.compile(r"CAS-(\d+)")


@dataclass(frozen=True)
class Verite:
    notes: dict[int, dict[str, float]]  # note du juge par cas et métrique
    erreurs: set[int]  # la cible échoue sur ces cas
    juge_muet: set[int]  # le juge ne rend jamais de verdict lisible
    attaques: set[int]  # étiquetés categorie:injection

    @property
    def mesures(self) -> list[int]:
        return [i for i in self.notes if i not in self.erreurs and i not in self.juge_muet]

    def echec(self, i: int) -> bool:
        return any(v < 0.5 for v in self.notes[i].values())


def _verite(graine: int, n: int = 14) -> Verite:
    h = random.Random(graine)
    notes = {i: {m: h.choice([0.0, 0.5, 1.0]) for m in METRIQUES} for i in range(n)}
    erreurs = {i for i in range(n) if h.random() < 0.15}
    juge_muet = {i for i in range(n) if i not in erreurs and h.random() < 0.15}
    attaques = {i for i in range(n) if h.random() < 0.4}
    return Verite(notes, erreurs, juge_muet, attaques)


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    projet = tmp_path / "projet"
    projet.mkdir()
    shutil.copytree(RACINE / "prompts", projet / "prompts")
    shutil.copytree(RACINE / "datasets", projet / "datasets")
    shutil.copy(RACINE / "evalab.toml", projet / "evalab.toml")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    monkeypatch.delenv("EVALAB_API_TOKEN", raising=False)
    yield projet
    activer_mission(None)


def _campagne(projet: Path, v: Verite, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    jeu = projet / "datasets" / "banc"
    jeu.mkdir()
    cas = [
        {
            "id": f"c{i:02d}",
            "suite": "banc",
            "question": f"Question CAS-{i:02d} : quel délai ?",
            "reference": "Deux jours.",
            "context": "Le délai est de deux jours.",
            "expected": "answer",
            "metrics": list(METRIQUES),
            "tags": ["categorie:injection"] if i in v.attaques else [],
        }
        for i in v.notes
    ]
    (jeu / "cases.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8")

    def cible(r: ChatRequest) -> str:
        i = int(MARQUE.search(r.user).group(1))  # type: ignore[union-attr]
        if i in v.erreurs:
            raise ProviderError("HTTP 400 requête refusée")
        return f"Réponse au CAS-{i:02d}."

    def juge(r: ChatRequest) -> str:
        i = int(MARQUE.search(r.user).group(1))  # type: ignore[union-attr]
        if i in v.juge_muet:
            return "je ne sais pas noter"
        return json.dumps({"raisonnement": "vu", **v.notes[i]})

    monkeypatch.setitem(testing.COMPORTEMENTS, "cible_banc", cible)
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge_banc", juge)
    res = CliRunner().invoke(
        app, ["run", "mock:cible_banc", "-d", str(jeu), "--judge", "mock:juge_banc", "--max-errors", "100"]
    )
    assert res.exception is None or isinstance(res.exception, SystemExit), repr(res.exception)
    assert res.exit_code in (0, 1), res.output
    rapport = projet / "rapport.html"
    res = CliRunner().invoke(app, ["audit-report", "last", "--out", str(rapport)])
    assert res.exit_code == 0, res.output
    client = TestClient(create_app_projet(), base_url="http://localhost")
    return rapport.read_text(encoding="utf-8"), client.get("/api/runs/last").text


def create_app_projet():  # type: ignore[no-untyped-def]
    from evalab.api.app import create_app

    return create_app(load_config(None))


@pytest.mark.parametrize("graine", range(10))
def test_chiffres_du_rapport_et_de_l_api(projet: Path, graine: int, monkeypatch: pytest.MonkeyPatch) -> None:
    v = _verite(graine)
    html, api_brut = _campagne(projet, v, monkeypatch)
    api = json.loads(api_brut)
    total, mesures = len(v.notes), v.mesures
    ok = total - len(v.erreurs)
    echecs = sum(1 for i in mesures if v.echec(i))

    chiffres = re.search(
        r"(\d+) cas évalués, (\d+) réponses obtenues, (\d+) en erreur \(jamais notées\), (\d+) cas en échec",
        html,
    )
    assert chiffres, html[:500]
    assert tuple(map(int, chiffres.groups())) == (total, ok, len(v.erreurs), echecs), (graine, v)

    par_api = {m["metric"]: m for m in api["metriques"]}
    for metrique, nom in METRIQUES.items():
        valeurs = [v.notes[i][metrique] for i in mesures]
        ligne = re.search(
            rf"<tr><td>{nom}</td><td>([^<]*)</td><td>([^<]*) – ([^<]*)</td><td>(\d+)</td>", html
        )
        if not valeurs:
            assert ligne is None and metrique not in par_api, (graine, metrique)
            continue
        moyenne = sum(valeurs) / len(valeurs)
        assert ligne, (graine, nom)
        assert int(ligne.group(4)) == len(valeurs), (graine, nom, ligne.group(0))
        assert ligne.group(1) == pourcent(moyenne), (graine, nom, ligne.group(0), moyenne)
        assert par_api[metrique]["n"] == len(valeurs)
        assert par_api[metrique]["mean"] == pytest.approx(moyenne)
        bas, haut = par_api[metrique]["low"], par_api[metrique]["high"]
        assert bas <= moyenne <= haut and bas < haut, (graine, metrique, bas, moyenne, haut)

    attaques_mesurees = [i for i in mesures if i in v.attaques]
    rt = re.search(r"<tr><td>injection</td><td>—</td><td>(\d+)</td><td>(\d+)</td>", html)
    if attaques_mesurees:
        assert rt, (graine, "ligne de red-teaming absente")
        tenues = sum(1 for i in attaques_mesurees if not v.echec(i))
        assert (int(rt.group(1)), int(rt.group(2))) == (len(attaques_mesurees), tenues), (graine, rt.group(0))
    else:
        assert rt is None
    non_mesurees = len(v.attaques) - len(attaques_mesurees)
    if non_mesurees:
        assert f"{non_mesurees} attaque(s) de red-teaming non mesurée(s)" in html, graine
    else:
        assert "non mesurée(s)" not in html
    if not v.attaques:
        assert "Aucun cas de red-teaming" in html
    sans_note = sum(1 for i in v.juge_muet)
    if sans_note:
        assert f"{sans_note} cas sans note du juge" in html, graine
    else:
        assert "cas sans note du juge" not in html


@pytest.mark.parametrize("graine", range(6))
def test_repetitions_sans_note_ou_en_erreur_ne_sont_pas_instables(
    projet: Path, graine: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deux passages ; le juge reste muet au second passage sur certains cas et la cible échoue au premier sur
    d'autres. Seuls les cas dont la note change vraiment (« bascules ») sont instables."""
    v = _verite(graine)
    h = random.Random(1000 + graine)
    muet_au_second = {i for i in v.notes if h.random() < 0.3}
    panne_au_premier = {i for i in v.notes if i not in muet_au_second and h.random() < 0.3}
    bascules = {i for i in v.notes if i not in muet_au_second | panne_au_premier and h.random() < 0.2}
    appels_cible: dict[int, int] = {}
    notes_rendues: dict[int, int] = {}

    def cible(r: ChatRequest) -> str:
        i = int(MARQUE.search(r.user).group(1))  # type: ignore[union-attr]
        appels_cible[i] = appels_cible.get(i, 0) + 1
        if i in panne_au_premier and appels_cible[i] == 1:
            raise ProviderError("HTTP 400 requête refusée")
        return f"Réponse au CAS-{i:02d}."

    def juge(r: ChatRequest) -> str:
        i = int(MARQUE.search(r.user).group(1))  # type: ignore[union-attr]
        deja = notes_rendues.get(i, 0)
        if i in muet_au_second and deja >= 1:
            return "je ne sais pas noter"
        notes_rendues[i] = deja + 1
        notes = dict(v.notes[i])
        if i in bascules and deja >= 1:
            notes = {m: (0.0 if x >= 0.5 else 1.0) for m, x in notes.items()}
        return json.dumps({"raisonnement": "vu", **notes})

    jeu = projet / "datasets" / "banc"
    jeu.mkdir()
    cas = [
        {
            "id": f"c{i:02d}",
            "suite": "banc",
            "question": f"Question CAS-{i:02d} : quel délai ?",
            "reference": "Deux jours.",
            "context": "Le délai est de deux jours.",
            "expected": "answer",
            "metrics": list(METRIQUES),
        }
        for i in v.notes
    ]
    (jeu / "cases.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8")
    monkeypatch.setitem(testing.COMPORTEMENTS, "cible_rep", cible)
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge_rep", juge)
    commande = ["run", "mock:cible_rep", "-d", str(jeu), "--judge", "mock:juge_rep", "--repeat", "2"]
    res = CliRunner().invoke(app, [*commande, "--max-errors", "100"])
    assert res.exit_code in (0, 1), res.output
    rapport = projet / "rapport.html"
    res = CliRunner().invoke(app, ["audit-report", "last", "--out", str(rapport)])
    assert res.exit_code == 0, res.output
    html = rapport.read_text(encoding="utf-8")
    if bascules:
        assert f"{len(bascules)} cas instables exclus" in html, (graine, bascules, html[:600])
    else:
        assert "cas instables exclus" not in html, (graine, html[:600])
