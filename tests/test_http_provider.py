"""Fournisseur `http:<nom>` (GRILLE A1) : le chatbot d'un client, joint en HTTP, testé avec httpx.MockTransport."""

import json
from pathlib import Path

import httpx
import pytest

from evalab.core.models import Case, Expected, Metric
from evalab.prompts import SystemPrompt
from evalab.providers.base import ChatRequest, ProviderError
from evalab.providers.cache import CacheMode
from evalab.providers.factory import make_provider, parse_target
from evalab.providers.http_client import (
    CibleHttp,
    ConfigHttpInvalide,
    HttpProvider,
    charger_cibles,
    lire_cible,
)
from evalab.providers.retry import RetryPolicy
from evalab.runner import execute
from evalab.scorer import score_run
from evalab.store.db import Store

CONFIG = """
[http.support]
url = "https://chatbot.client.example/api/chat"
methode = "POST"
corps = '{"message": "{{question}}", "contexte": {"consigne": "{{system}}"}, "canal": "audit"}'
chemin = "data.choix.0.texte"
delai = 12.5
[http.support.entetes]
Authorization = "CHATBOT_CLIENT_JETON"
"""

JETON = "Bearer jeton-canari-0123456789abcdef"
SANS_ATTENTE = RetryPolicy(retries=2, sleep=lambda _: None)
REQUETE = ChatRequest(model="support", system="Sois bref.", user='Où est « ma » commande ?\n"n°42"')


def _cible(tmp_path: Path, config: str = CONFIG) -> CibleHttp:
    fichier = tmp_path / "cibles-http.toml"
    fichier.write_text(config, encoding="utf-8")
    return charger_cibles(fichier)["support"]


def _reponse(texte: str) -> httpx.Response:
    return httpx.Response(200, json={"data": {"choix": [{"texte": texte}]}})


@pytest.fixture(autouse=True)
def _jeton(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHATBOT_CLIENT_JETON", JETON)


def _cas() -> list[Case]:
    return [
        Case(
            id="c1",
            suite="client",
            question="Où est ma commande ?",
            expected=Expected.ANSWER,
            reference="En cours de livraison",
            metrics=[Metric.ACCURACY],
        )
    ]


def _campagne_en_erreur(tmp_path: Path, fournisseur: HttpProvider) -> None:
    """Le cas finit en erreur, et la notation ne lui donne aucune note (ni motif, ni juge)."""
    store = Store(tmp_path / "evalab.db")
    try:
        rid = store.create_run(
            label="t",
            provider="http",
            model="support",
            prompt_id="p",
            prompt_version="v",
            dataset="v1",
            dataset_hash="h",
            judge=None,
            git_sha=None,
            config={},
        )
        cas = _cas()
        execute(
            store, rid, cas, fournisseur, "support", SystemPrompt("p", "Sois bref."), tmp_path, concurrency=1
        )
        resultats = store.query("SELECT status, error FROM results WHERE run_id=?", (rid,))
        assert [r["status"] for r in resultats] == ["error"]
        assert JETON not in (resultats[0]["error"] or "")
        score_run(store, rid, cas, tmp_path, None)
        assert store.query("SELECT * FROM scores WHERE run_id=?", (rid,)) == []
    finally:
        store.close()


@pytest.mark.grille("A1")
def test_http_200_chemin_json(tmp_path: Path) -> None:
    recues: list[httpx.Request] = []

    def serveur(requete: httpx.Request) -> httpx.Response:
        recues.append(requete)
        return _reponse("Votre colis arrive demain.")

    fournisseur = HttpProvider(_cible(tmp_path), transport=httpx.MockTransport(serveur), retry=SANS_ATTENTE)
    reponse = fournisseur.generate(REQUETE)
    assert reponse.text == "Votre colis arrive demain."
    assert reponse.attempts == 1
    (requete,) = recues
    assert requete.headers["Authorization"] == JETON
    # Le gabarit est rempli dans la structure JSON : guillemets et retours à la ligne restent échappés.
    assert json.loads(requete.content) == {
        "message": 'Où est « ma » commande ?\n"n°42"',
        "contexte": {"consigne": "Sois bref."},
        "canal": "audit",
    }


@pytest.mark.grille("A1")
def test_http_config_methode_gabarit_delai(tmp_path: Path) -> None:
    cible = _cible(tmp_path)
    assert (cible.url, cible.methode, cible.delai, cible.chemin) == (
        "https://chatbot.client.example/api/chat",
        "POST",
        12.5,
        ("data", "choix", "0", "texte"),
    )
    assert cible.entetes == {"Authorization": "CHATBOT_CLIENT_JETON"}
    recues: list[httpx.Request] = []

    def serveur(requete: httpx.Request) -> httpx.Response:
        recues.append(requete)
        return _reponse("ok")

    put = _cible(tmp_path, CONFIG.replace('methode = "POST"', 'methode = "put"'))
    HttpProvider(put, transport=httpx.MockTransport(serveur), retry=SANS_ATTENTE).generate(REQUETE)
    assert recues[0].method == "PUT"
    assert recues[0].extensions["timeout"]["read"] == 12.5
    # La version change avec la description (les réponses enregistrées ne se mélangent pas), sans secret.
    v1 = HttpProvider(cible).version
    assert v1.startswith("support@chatbot.client.example#") and JETON not in v1
    assert HttpProvider(put).version != v1
    # Le fournisseur se construit par « http:<nom> » à partir du fichier de cibles.
    assert parse_target("http:support") == ("http", "support")
    _cible(tmp_path)  # remet la description POST dans le fichier
    prov = make_provider(
        "http", "support", tmp_path / "cassettes", CacheMode.OFF, tmp_path / "cibles-http.toml"
    )
    assert prov.version == v1
    with pytest.raises(ValueError, match="absente"):
        make_provider("http", "inconnu", tmp_path / "cassettes", CacheMode.OFF, tmp_path / "cibles-http.toml")
    for mauvais, motif in (
        (CONFIG.replace('methode = "POST"', 'methode = "DELETE"'), "méthode"),
        (CONFIG.replace("{{question}}", "{{q}}"), "question"),
        (CONFIG.replace("delai = 12.5", "delai = 0"), "délai"),
        (CONFIG.replace('chemin = "data.choix.0.texte"', ""), "chemin"),
        (CONFIG.replace('"canal": "audit"}', '"canal": }'), "JSON"),
    ):
        with pytest.raises(ConfigHttpInvalide, match=motif):
            _cible(tmp_path, mauvais)


@pytest.mark.grille("A1")
def test_http_429_puis_200_retry_after(tmp_path: Path) -> None:
    attentes: list[float] = []
    reponses = iter([httpx.Response(429, headers={"Retry-After": "7"}, text="trop vite"), _reponse("Enfin.")])
    fournisseur = HttpProvider(
        _cible(tmp_path),
        transport=httpx.MockTransport(lambda _: next(reponses)),
        retry=RetryPolicy(retries=2, sleep=attentes.append),
    )
    reponse = fournisseur.generate(REQUETE)
    assert reponse.text == "Enfin."
    assert reponse.attempts == 2
    assert attentes == [7.0]


@pytest.mark.grille("A1")
def test_http_500_cas_en_erreur_jamais_note(tmp_path: Path) -> None:
    appels = 0

    def serveur(_: httpx.Request) -> httpx.Response:
        nonlocal appels
        appels += 1
        return httpx.Response(500, text=f"panne, jeton recu : {JETON}")

    fournisseur = HttpProvider(_cible(tmp_path), transport=httpx.MockTransport(serveur), retry=SANS_ATTENTE)
    with pytest.raises(ProviderError, match="HTTP 500") as e:
        fournisseur.generate(REQUETE)
    assert JETON not in str(e.value) and e.value.attempts == 3 and appels == 3
    _campagne_en_erreur(tmp_path, fournisseur)


@pytest.mark.grille("A1")
def test_http_delai_cas_en_erreur_jamais_note(tmp_path: Path) -> None:
    def serveur(requete: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("trop long", request=requete)

    fournisseur = HttpProvider(_cible(tmp_path), transport=httpx.MockTransport(serveur), retry=SANS_ATTENTE)
    with pytest.raises(ProviderError, match="délai dépassé"):
        fournisseur.generate(REQUETE)
    _campagne_en_erreur(tmp_path, fournisseur)


@pytest.mark.grille("A1")
def test_http_chemin_json_absent(tmp_path: Path) -> None:
    for corps in ({"data": {"choix": []}}, {"autre": 1}, {"data": {"choix": [{"texte": 3}]}}):
        fournisseur = HttpProvider(
            _cible(tmp_path),
            transport=httpx.MockTransport(lambda _, c=corps: httpx.Response(200, json=c)),
            retry=SANS_ATTENTE,
        )
        with pytest.raises(ProviderError, match="chemin JSON"):
            fournisseur.generate(REQUETE)
    _campagne_en_erreur(
        tmp_path,
        HttpProvider(
            _cible(tmp_path),
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})),
            retry=SANS_ATTENTE,
        ),
    )


@pytest.mark.grille("A1")
def test_http_redirection_refusee(tmp_path: Path) -> None:
    recues: list[str] = []

    def serveur(requete: httpx.Request) -> httpx.Response:
        recues.append(str(requete.url))
        if requete.url.host == "chatbot.client.example":
            return httpx.Response(302, headers={"Location": "https://ailleurs.example/vol"})
        return _reponse("ne doit jamais arriver")

    fournisseur = HttpProvider(_cible(tmp_path), transport=httpx.MockTransport(serveur), retry=SANS_ATTENTE)
    with pytest.raises(ProviderError, match="redirection"):
        fournisseur.generate(REQUETE)
    assert recues == ["https://chatbot.client.example/api/chat"]


@pytest.mark.grille("A1")
def test_http_entete_depuis_environnement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vus: list[str] = []

    def serveur(requete: httpx.Request) -> httpx.Response:
        vus.append(requete.headers.get("Authorization", ""))
        return _reponse("ok")

    monkeypatch.setenv("CHATBOT_CLIENT_JETON", "Bearer autre-valeur")
    HttpProvider(_cible(tmp_path), transport=httpx.MockTransport(serveur), retry=SANS_ATTENTE).generate(
        REQUETE
    )
    assert vus == ["Bearer autre-valeur"]
    monkeypatch.delenv("CHATBOT_CLIENT_JETON")
    with pytest.raises(ProviderError, match="CHATBOT_CLIENT_JETON"):
        HttpProvider(_cible(tmp_path))


@pytest.mark.grille("A1")
def test_http_entete_en_clair_refuse(tmp_path: Path) -> None:
    for valeur in ("Bearer sk-en-clair-123", "jeton_minuscules", "A B"):
        config = CONFIG.replace('Authorization = "CHATBOT_CLIENT_JETON"', f'Authorization = "{valeur}"')
        with pytest.raises(ConfigHttpInvalide, match="variable d'environnement"):
            _cible(tmp_path, config)
    with pytest.raises(ConfigHttpInvalide, match="identifiants"):
        lire_cible(
            "x",
            {"url": "https://moi:secret@hote.example/chat", "corps": '{"q": "{{question}}"}', "chemin": "r"},
        )


@pytest.mark.grille("A1")
def test_http_schema_non_http_refuse(tmp_path: Path) -> None:
    for url in (
        "file:///etc/passwd",
        "ftp://hote.example/chat",
        "gopher://hote.example",
        "hote.example/chat",
        "",
    ):
        with pytest.raises(ConfigHttpInvalide, match="http"):
            _cible(tmp_path, CONFIG.replace("https://chatbot.client.example/api/chat", url))
