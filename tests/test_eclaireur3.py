"""Défauts trouvés par le troisième éclaireur neuf (méthode des portes), gelés après correction."""

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing
from evalab.providers.base import ChatRequest
from evalab.providers.cache import CachedProvider, CacheMode
from evalab.providers.pseudo import PseudoProvider
from evalab.providers.testing import MockProvider
from evalab.pseudo import FICHIER_TABLE, Pseudonymiseur
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parents[1]
TOML = 'db = "data/evalab.db"\ndataset = "datasets/v1"\nprompts = "prompts"\ncassettes = "cassettes"\n'


@pytest.fixture(autouse=True)
def _sans_mission() -> Iterator[None]:
    yield
    activer_mission(None)


def _projet(racine: Path, cas: int, toml: str = "") -> None:
    (racine / "datasets" / "v1").mkdir(parents=True)
    lignes = [
        {"id": f"v1-{i}", "suite": "factual", "question": f"Recopie R{i}", "expected": "answer"}
        | {"metrics": ["accuracy"], "reference": f"R{i}"}
        for i in range(cas)
    ]
    (racine / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in lignes), encoding="utf-8"
    )
    (racine / "prompts").mkdir()
    (racine / "prompts" / "assistant-v1.md").write_text("Réponds brièvement.", encoding="utf-8")
    (racine / "evalab.toml").write_text(TOML + toml, encoding="utf-8")


def test_tout_jeu_passe_par_charger_jeu() -> None:
    """La barrière lisait son jeu par `dataset_store.load` : en mission, ses cas n'étaient pas pseudonymisés
    (référence en clair dans la base, bonne réponse notée fausse). Seule la configuration lit un jeu."""
    fautifs = [
        f"{p.relative_to(RACINE)}:{n}"
        for p in sorted((RACINE / "src" / "evalab").rglob("*.py"))
        if p.name != "config.py"
        for n, ligne in enumerate(p.read_text(encoding="utf-8").splitlines(), start=1)
        if re.search(r"\bdataset_store\.load\(|from evalab\.dataset\.store import .*\bload\b", ligne)
    ]
    assert fautifs == [], "lire un jeu par cfg.charger_jeu (pseudonymisation en mission) : " + ", ".join(
        fautifs
    )


def test_reprise_refusee_si_le_prompt_a_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`resume` relisait le prompt sans le comparer à la version de la campagne : une campagne mélangeait
    deux prompts sous une seule étiquette."""
    _projet(tmp_path, 25)
    monkeypatch.chdir(tmp_path)
    cli = CliRunner()
    res = cli.invoke(app, ["run", "mock:quota", "-c", "1", "--cache", "off"])
    assert res.exit_code == 3, res.output
    (tmp_path / "prompts" / "assistant-v1.md").write_text("Réponds longuement.", encoding="utf-8")
    res = cli.invoke(app, ["resume", "last", "-c", "1"])
    assert res.exit_code == 2, res.output
    assert "le prompt assistant-v1 a changé" in res.output


def test_reponse_rejouee_repseudonymisee(tmp_path: Path) -> None:
    """Une réponse rejouée depuis la cassette repartait telle quelle vers la base : un nom ajouté à noms.txt
    après l'enregistrement revenait en clair."""
    cassette = tmp_path / "c.jsonl"
    requete = ChatRequest(model="m", system="s", user="Qui contacter ?")
    avant = PseudoProvider(
        MockProvider(lambda _: "Contactez Mme Bernadette Vasseur."), Pseudonymiseur(tmp_path / FICHIER_TABLE)
    )
    CachedProvider(avant, cassette, CacheMode.RECORD, "mock").generate(requete)
    rejeu = CachedProvider(None, cassette, CacheMode.REPLAY, "mock")
    rejeu.masque = Pseudonymiseur(tmp_path / FICHIER_TABLE, ["Bernadette Vasseur"]).texte
    assert rejeu.generate(requete).text == "Contactez Mme [NOM-1]."


def test_juge_rejoue_apres_ajout_d_un_nom(tmp_path: Path) -> None:
    """La réponse rejouée est repseudonymisée : la question au juge contient « [NOM-1] » au lieu du nom
    enregistré. Sa cassette doit encore la retrouver (sinon 100 % d'erreurs de juge au rejeu)."""
    table = tmp_path / FICHIER_TABLE
    cassette = tmp_path / "juge.jsonl"
    enregistre = CachedProvider(MockProvider(lambda _: '{"accuracy": 1}'), cassette, CacheMode.RECORD, "mock")
    enregistre.masque = Pseudonymiseur(table).texte
    enregistre.generate(
        ChatRequest(model="j", system="Juge.", user="Réponse : Contactez Mme Bernadette Vasseur.")
    )
    rejeu = CachedProvider(None, cassette, CacheMode.REPLAY, "mock")
    rejeu.masque = Pseudonymiseur(table, ["Bernadette Vasseur"]).texte
    reponse = rejeu.generate(ChatRequest(model="j", system="Juge.", user="Réponse : Contactez Mme [NOM-1]."))
    assert reponse.text == '{"accuracy": 1}' and reponse.cached


def test_cout_affiche_suit_le_tarif_et_ignore_le_rejeu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`traces` ne sommait que le coût rapporté par le fournisseur (0 pour http:, openai:, mock) : une cible
    tarifée arrêtée par --max-cost affichait « coût estimé $0.0000 »."""
    _projet(tmp_path, 2, '[tarifs."mock:echo"]\nentree = 1000000\nsortie = 0\n')
    monkeypatch.chdir(tmp_path)
    cli = CliRunner()
    assert cli.invoke(app, ["run", "mock:echo", "--cache", "record"]).exit_code == 0
    res = cli.invoke(app, ["traces", "last"])
    assert res.exit_code == 0, res.output
    assert "coût estimé $0.0000" not in res.output
    assert cli.invoke(app, ["run", "mock:echo", "--cache", "replay"]).exit_code == 0
    res = cli.invoke(app, ["traces", "last"])
    assert "coût estimé $0.0000" in res.output  # tout est rejoué : rien n'a été payé


def test_relecture_ne_passe_pas_d_un_jeu_a_l_autre(tmp_path: Path) -> None:
    """Deux jeux qui numérotent leurs cas pareil : la relecture « Je ne sais pas. = juste » du jeu A notait
    100 % la même réponse à la question du jeu B."""
    store = Store(tmp_path / "e.db")
    campagnes = {}
    for jeu in ("jeu-a", "jeu-b"):
        campagnes[jeu] = store.create_run(
            label=jeu, provider="mock", model="ignorant", prompt_id="p", prompt_version="1", dataset=jeu,
            dataset_hash=jeu, judge=None, git_sha=None, config={},
        )  # fmt: skip
        store.save_result(campagnes[jeu], "1", "ok", "Je ne sais pas.", None)
    store.save_review("1", "Je ne sais pas.", "accuracy", 1.0, "alice", dataset="jeu-a")
    assert [r["value"] for r in store.reviews_for_run(campagnes["jeu-a"])] == [1.0]
    assert store.reviews_for_run(campagnes["jeu-b"]) == []
    assert store.relues(campagnes["jeu-b"]) == set()
    store.close()


def test_campagne_rejouee_en_mission_apres_ajout_a_noms_txt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """De bout en bout : enregistrement, nom ajouté à noms.txt, rejeu. La nouvelle campagne ne contient plus
    le nom, et le juge rejoué la note encore (les balises de sa question changent avec le texte)."""
    _projet(tmp_path / "projet", 3)
    monkeypatch.chdir(tmp_path / "projet")
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    monkeypatch.setitem(testing.COMPORTEMENTS, "vasseur", lambda r: "Contactez Mme Bernadette Vasseur.")
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge", lambda r: '{"raisonnement": "ok", "accuracy": 1}')
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    campagne = ["--mission", "acme", "run", "mock:vasseur", "-d", "v1", "--judge", "mock:juge", "--cache"]
    assert cli.invoke(app, [*campagne, "record"]).exit_code == 0
    activer_mission(None)
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Bernadette Vasseur\n", encoding="utf-8")
    res = cli.invoke(app, [*campagne, "replay"])
    assert res.exit_code == 0, res.output
    assert "juge : 3 cas notés, 0 erreurs" in res.output
    store = Store(tmp_path / "missions" / "acme" / "evalab.db")
    reponses = store.query("SELECT response FROM results WHERE run_id=?", (store.resolve_run("last"),))
    store.close()
    assert reponses and all(r["response"] == "Contactez Mme [NOM-1]." for r in reponses)
