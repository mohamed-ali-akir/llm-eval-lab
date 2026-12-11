"""Campagnes longues (GRILLE D2) : 200 cas sur un chatbot qui échoue au hasard, puis quota épuisé."""

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab import cli
from evalab.config import load_config
from evalab.providers.testing import ChatbotInstable
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parent.parent
N = 200


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for dossier in ("prompts", "cassettes"):
        shutil.copytree(RACINE / dossier, tmp_path / dossier)
    shutil.copy(RACINE / "evalab.toml", tmp_path / "evalab.toml")
    jeu = tmp_path / "datasets" / "charge"
    jeu.mkdir(parents=True)
    lignes = [
        {
            "id": f"charge-{i:03d}",
            "suite": "charge",
            "question": f"Répétez le code {i:03d}.",
            "expected": "answer",
            "metrics": ["accuracy"],
            "reference": f"{i:03d}",
        }
        for i in range(N)
    ]
    (jeu / "cases.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lignes), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    ChatbotInstable._tentatives.clear()
    return tmp_path


def _etat(projet: Path) -> tuple[str, dict[str, int]]:
    store = Store(load_config(projet).db)
    (run,) = store.query("SELECT id, status FROM runs")
    statuts = {
        str(r["status"]): int(r["n"])
        for r in store.query(
            "SELECT status, COUNT(*) AS n FROM results WHERE run_id=? GROUP BY status", (run["id"],)
        )
    }
    store.close()
    return str(run["status"]), statuts


def _lancer(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(cli.app, list(args))
    return res.exit_code, res.output


@pytest.mark.grille("D2")
def test_200_cas_20_pourcent_d_erreurs_aucun_perdu(projet: Path) -> None:
    code, sortie = _lancer("run", "mock:instable", "-d", "charge", "-c", "4", "--max-errors", "1")
    assert code == 0, sortie
    tentatives = sum(ChatbotInstable._tentatives.values())
    assert tentatives > N * 1.15  # environ 20 % d'échecs passagers, rattrapés par les réessais
    statut, compte = _etat(projet)
    assert statut == "done"
    assert sum(compte.values()) == N  # aucun cas absent de la base, même en erreur
    erreurs_apres_run = compte.get("error", 0)
    assert erreurs_apres_run > 0  # la graine laisse des cas en erreur après 3 tentatives : resume doit servir
    for _ in range(3):
        if not _etat(projet)[1].get("error"):
            break
        code, sortie = _lancer("resume", "last", "-c", "4")
        assert code in (0, 1), sortie
    statut, compte = _etat(projet)
    assert statut == "done"
    assert compte == {"ok": N}, compte  # 0 cas perdu


@pytest.mark.grille("D2")
def test_quota_epuise_code_3(projet: Path) -> None:
    code, sortie = _lancer("run", "mock:quota", "-d", "charge", "-c", "4", "--max-errors", "1")
    assert code == 3, sortie
    assert "quota de la cible épuisé" in sortie and "evalab resume" in sortie
    assert "Note" not in sortie.split("ARRÊT")[1]  # rien n'est noté ni rapporté après l'arrêt
    statut, compte = _etat(projet)
    assert statut == "interrupted"  # jamais « done » pleine d'erreurs
    assert compte == {"ok": 20}, compte  # les cas refusés ne sont pas enregistrés : resume les jouera

    # La reprise repart du même point ; le quota (20 réponses par processus simulé) s'épuise de nouveau.
    code, sortie = _lancer("resume", "last", "-c", "4")
    assert code == 3, sortie
    statut, compte = _etat(projet)
    assert statut == "interrupted" and compte == {"ok": 40}, compte
