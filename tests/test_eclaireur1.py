"""Défauts trouvés par le premier éclaireur neuf (méthode des portes), gelés après correction."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from evalab.core.models import Case, Expected, Metric
from evalab.core.scoring import exact_scores
from evalab.mission import init_mission, purger_echues
from evalab.providers.base import ChatRequest, ProviderError
from evalab.providers.cache import CachedProvider, CacheMode
from evalab.providers.http_client import CibleHttp, HttpProvider
from evalab.providers.pseudo import PseudoProvider
from evalab.providers.retry import RetryPolicy
from evalab.providers.testing import MockProvider
from evalab.pseudo import FICHIER_TABLE, Pseudonymiseur

IBAN = "FR76 3000 6000 0112 3456 7890 189"


@pytest.mark.parametrize("statut", [400, 503])
def test_iban_a_cheval_sur_la_coupe_du_corps_d_erreur_masque(tmp_path: Path, statut: int) -> None:
    """Le corps d'erreur était coupé à 200 caractères avant la pseudonymisation : un IBAN coupé ne passait
    plus sa clé mod 97 et son début restait en clair dans `results.error`."""
    corps = "x" * 185 + f" contact facturation {IBAN} merci"
    cible = CibleHttp(
        nom="support",
        url="https://chatbot.client.example/api/chat",
        corps={"m": "{{question}}"},
        chemin=("r",),
    )
    interne = HttpProvider(
        cible,
        transport=httpx.MockTransport(lambda _: httpx.Response(statut, text=corps)),
        retry=RetryPolicy(retries=0, sleep=lambda _: None),
    )
    fournisseur = PseudoProvider(interne, Pseudonymiseur(tmp_path / FICHIER_TABLE))
    with pytest.raises(ProviderError) as erreur:
        fournisseur.generate(ChatRequest(model="m", system="s", user="u"))
    message = str(erreur.value)[:500]
    assert "3000 6000" not in message
    assert "[IBAN-1]" in message


def test_entree_echue_d_une_cassette_rafraichie_effacee(tmp_path: Path) -> None:
    """Une campagne récente sur la même cible rafraîchissait la date de la cassette : l'entrée de 40 jours
    (conservation 30) restait rejouable et gardait sa valeur en clair dans la table de correspondance."""
    mission = init_mission("acme", tmp_path / "missions", conservation_jours=30)
    pseudo = Pseudonymiseur.de_mission(mission.dossier)
    cassette = mission.cassettes / "support.jsonl"
    reponses = {"ancienne": "Écrivez à jeanne@client-acme.fr", "recente": "Délai : 2 jours"}

    def joue(question: str, mode: CacheMode) -> str:
        interne = PseudoProvider(MockProvider(lambda r: reponses[r.user]), pseudo)
        fournisseur = CachedProvider(interne if mode != CacheMode.REPLAY else None, cassette, mode, "mock")
        return fournisseur.generate(ChatRequest(model="m", system="s", user=question)).text

    assert joue("ancienne", CacheMode.RECORD) == "Écrivez à [EMAIL-1]"
    il_y_a_40_jours = (datetime.now(UTC) - timedelta(days=40)).timestamp()
    os.utime(cassette, (il_y_a_40_jours, il_y_a_40_jours))
    joue("recente", CacheMode.RECORD)

    purger_echues(mission, datetime.now(UTC))

    with pytest.raises(ProviderError):
        joue("ancienne", CacheMode.REPLAY)
    assert joue("recente", CacheMode.REPLAY) == "Délai : 2 jours"
    table = mission.dossier / FICHIER_TABLE
    assert not table.exists() or "jeanne@client-acme.fr" not in table.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("reponse", "attendu"),
    [
        ("Je ne sais pas, écrivez à [EMAIL-2].", False),
        ("2 jours ouvrés. Contact : [TEL-1]", True),
    ],
)
def test_rang_d_un_jeton_pas_lu_comme_un_nombre(reponse: str, attendu: bool) -> None:
    """En mission, le rang d'un jeton (« [EMAIL-2] ») passait pour un nombre : un aveu d'ignorance était noté
    juste, et une bonne réponse suivie d'un jeton devenait ambiguë."""
    cas = Case(
        id="delai-1",
        suite="factual",
        question="Sous combien de jours ouvrés le remboursement arrive-t-il ?",
        expected=Expected.ANSWER,
        metrics=[Metric.ACCURACY],
        reference="2",
        numeric=2,
    )
    (score,) = exact_scores(cas, reponse)
    assert score.value == attendu


def test_deux_processus_sur_la_meme_table_gardent_des_jetons_distincts(tmp_path: Path) -> None:
    """`run` et `evalab serve` sur la même mission : chaque instance calculait le rang sur sa copie en
    mémoire, donnait `[EMAIL-1]` à deux adresses différentes et effaçait l'ajout de l'autre."""
    table = tmp_path / FICHIER_TABLE
    campagne, relecture = Pseudonymiseur(table), Pseudonymiseur(table)
    assert campagne.texte("jeanne@client-acme.fr") == "[EMAIL-1]"
    assert relecture.texte("paul@client-acme.fr") == "[EMAIL-2]"
    assert campagne.texte("paul@client-acme.fr") == "[EMAIL-2]"
    assert campagne.texte("lea@client-acme.fr") == "[EMAIL-3]"
    contenu = table.read_text(encoding="utf-8")
    assert all(a in contenu for a in ("jeanne@client-acme.fr", "paul@client-acme.fr", "lea@client-acme.fr"))
    assert not (tmp_path / ".pseudonymes-verrou").exists()
