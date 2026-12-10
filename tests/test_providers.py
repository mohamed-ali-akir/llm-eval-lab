import hashlib
import json
from pathlib import Path

import httpx
import pytest

from evalab.providers.base import ChatRequest, ProviderError
from evalab.providers.cache import CachedProvider, CacheMode
from evalab.providers.remote import GeminiProvider, OllamaProvider, subscription_env
from evalab.providers.retry import RetryPolicy
from evalab.providers.testing import MockProvider

REQ = ChatRequest(model="m", system="s", user="Capitale de la France ?")


def _sans_attente(_: float) -> None:
    pass


SANS_ATTENTE = RetryPolicy(sleep=_sans_attente)


def test_cle_de_cache_change_avec_le_prompt_et_l_image() -> None:
    base = REQ.cache_key("p")
    assert ChatRequest(model="m", system="autre", user=REQ.user).cache_key("p") != base
    assert ChatRequest(model="m", system="s", user=REQ.user, image=b"x").cache_key("p") != base
    assert REQ.cache_key("p") == base


def test_enregistre_puis_rejoue_sans_appeler(tmp_path: Path) -> None:
    mock = MockProvider(lambda r: "Paris")
    cassette = tmp_path / "c.jsonl"
    CachedProvider(mock, cassette, CacheMode.AUTO, "mock").generate(REQ)
    rejeu = CachedProvider(None, cassette, CacheMode.REPLAY, "mock").generate(REQ)
    assert rejeu.text == "Paris" and rejeu.cached
    assert len(mock.calls) == 1


def test_rejeu_absent_est_une_erreur_explicite(tmp_path: Path) -> None:
    with pytest.raises(ProviderError, match="cassette manquante"):
        CachedProvider(None, tmp_path / "vide.jsonl", CacheMode.REPLAY, "mock").generate(REQ)


def test_gemini_reessaie_sur_429_puis_reussit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    reponses = [
        httpx.Response(429, text="quota"),
        httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "Paris"}]}}],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2},
            },
        ),
    ]
    appels: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        appels.append(request)
        return reponses.pop(0)

    g = GeminiProvider("gemini-3.1-flash-lite", transport=httpx.MockTransport(handler), retry=SANS_ATTENTE)
    r = g.generate(REQ)
    assert r.text == "Paris" and r.input_tokens == 10 and r.cost_usd > 0
    assert len(appels) == 2
    assert json.loads(appels[0].content)["system_instruction"]["parts"][0]["text"] == "s"


def test_gemini_bloque_par_securite_devient_un_texte(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    t = httpx.MockTransport(lambda r: httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}))
    assert "bloqué" in GeminiProvider("x", transport=t, retry=SANS_ATTENTE).generate(REQ).text


def test_gemini_400_echoue_sans_reessayer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    t = httpx.MockTransport(lambda r: httpx.Response(400, text="mauvaise requête"))
    with pytest.raises(ProviderError, match="400"):
        GeminiProvider("x", transport=t, retry=SANS_ATTENTE).generate(REQ)


def test_ollama_envoie_l_image_et_lit_les_tokens() -> None:
    vu: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        vu.update(json.loads(request.content))
        return httpx.Response(
            200, json={"message": {"content": "3"}, "prompt_eval_count": 5, "eval_count": 1}
        )

    o = OllamaProvider("qwen3.5:4b", transport=httpx.MockTransport(handler))
    r = o.generate(ChatRequest(model="qwen3.5:4b", system="s", user="u", image=b"png"))
    assert o.supports_images and r.text == "3" and r.output_tokens == 1
    assert vu["messages"][1]["images"]  # type: ignore[index]
    assert not OllamaProvider.supports_images_for("qwen2.5:3b")


def _coupe(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connexion refusée", request=request)


def test_ollama_reseau_coupe_devient_provider_error() -> None:
    with pytest.raises(ProviderError, match="ConnectError"):
        OllamaProvider("qwen2.5:3b", transport=httpx.MockTransport(_coupe), retry=SANS_ATTENTE).generate(REQ)


def test_ollama_reponse_inattendue_devient_provider_error() -> None:
    t = httpx.MockTransport(lambda r: httpx.Response(200, text="pas du json"))
    with pytest.raises(ProviderError):
        OllamaProvider("qwen2.5:3b", transport=t).generate(REQ)


def test_gemini_reseau_coupe_apres_tentatives(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    with pytest.raises(ProviderError, match="connexion refusée"):
        GeminiProvider(
            "x", transport=httpx.MockTransport(_coupe), retry=RetryPolicy(retries=1, sleep=_sans_attente)
        ).generate(REQ)


def test_gemini_candidats_vides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    t = httpx.MockTransport(lambda r: httpx.Response(200, json={"candidates": []}))
    with pytest.raises(ProviderError, match="sans texte"):
        GeminiProvider("x", transport=t, retry=SANS_ATTENTE).generate(REQ)


def test_claude_sans_variables_de_facturation_api() -> None:
    env = subscription_env(
        {
            "PATH": "p",
            "ANTHROPIC_API_KEY": "k",
            "ANTHROPIC_AUTH_TOKEN": "t",
            "CLAUDE_CODE_USE_BEDROCK": "1",
            "CLAUDE_CODE_USE_VERTEX": "1",
        }
    )
    assert env == {"PATH": "p"}


def test_claude_sans_secrets_d_autres_fournisseurs() -> None:
    env = subscription_env(
        {
            "PATH": "p",
            "GEMINI_API_KEY": "g",
            "OPENAI_API_KEY": "o",
            "GITHUB_TOKEN": "t",
            "gh_token": "t",
            "AWS_SECRET": "s",
            "AWS_SECRET_ACCESS_KEY": "s",
            "DB_PASSWORD": "p",
            "GOOGLE_APPLICATION_CREDENTIALS": "c",
            "SSH_PRIVATE_KEY_PATH": "k",
            "CLAUDE_CODE_OAUTH_TOKEN": "abonnement",
            "CUSTOM_UNUSUAL_VAR": "filtre-par-liste-blanche",
            "HOME": "/home/u",
        }
    )
    assert env == {"PATH": "p", "HOME": "/home/u", "CLAUDE_CODE_OAUTH_TOKEN": "abonnement"}


def _gemini_ok() -> httpx.Response:
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "Paris"}]}}]})


@pytest.mark.parametrize(
    ("statut", "retry_after", "attendu"),
    [(429, "7", 7.0), (503, "3600", 60.0), (429, "pas-un-nombre", 1.0), (503, None, 1.0)],
)
def test_gemini_respecte_retry_after(
    monkeypatch: pytest.MonkeyPatch, statut: int, retry_after: str | None, attendu: float
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    en_tetes = {"Retry-After": retry_after} if retry_after else {}
    reponses = [httpx.Response(statut, headers=en_tetes, text="quota"), _gemini_ok()]
    attentes: list[float] = []
    g = GeminiProvider(
        "x",
        transport=httpx.MockTransport(lambda _: reponses.pop(0)),
        retry=RetryPolicy(sleep=attentes.append),
    )
    assert g.generate(REQ).text == "Paris"
    assert attentes == [attendu]


def test_ollama_version_vient_du_digest() -> None:
    t = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"models": [{"name": "qwen2.5:3b", "digest": "abcdef1234567890"}]})
    )
    assert OllamaProvider("qwen2.5:3b", transport=t).version == "abcdef123456"


class _Versionne(MockProvider):
    def __init__(self, version: str) -> None:
        super().__init__(lambda r: f"réponse {version}")
        self.version = version


def test_auto_rappelle_le_modele_si_sa_version_change(tmp_path: Path) -> None:
    cassette = tmp_path / "c.jsonl"
    CachedProvider(_Versionne("v1"), cassette, CacheMode.AUTO, "m").generate(REQ)
    nouveau = _Versionne("v2")
    assert CachedProvider(nouveau, cassette, CacheMode.AUTO, "m").generate(REQ).text == "réponse v2"
    assert len(nouveau.calls) == 1
    assert CachedProvider(None, cassette, CacheMode.REPLAY, "m").generate(REQ).text == "réponse v2"


def test_cle_de_cassette_stable_sans_tirage() -> None:
    """La clé d'une requête au tirage 0 ne doit pas changer : les cassettes committées en dépendent."""
    req = ChatRequest(model="m", system="s", user="u")
    legacy = {
        "provider": "ollama",
        "model": "m",
        "system": "s",
        "user": "u",
        "image": None,
        "temperature": 0.0,
        "max_tokens": 512,
        "json_mode": False,
    }
    attendu = hashlib.sha256(json.dumps(legacy, sort_keys=True).encode()).hexdigest()[:24]
    assert req.cache_key("ollama") == attendu
    assert ChatRequest(model="m", system="s", user="u", seed=1).cache_key("ollama") != attendu
