"""Vague 2, V1 : troncature, réessais communs, tentatives, jetons de réflexion, fournisseur OpenAI."""

import json
import subprocess
from pathlib import Path

import httpx
import pytest

from evalab.providers import remote
from evalab.providers import retry as retry_module
from evalab.providers.base import ChatRequest, ChatResponse, ProviderError
from evalab.providers.cache import CachedProvider, CacheMode
from evalab.providers.remote import ClaudeCliProvider, GeminiProvider, OllamaProvider
from evalab.providers.retry import RetryPolicy
from evalab.providers.testing import MockProvider
from evalab.runner import traced_call
from evalab.store.db import Store

REQ = ChatRequest(model="m", system="s", user="Capitale de la France ?")


def test_ollama_signale_une_reponse_tronquee() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": "début"}, "done_reason": "length"})

    assert OllamaProvider("qwen2.5:3b", transport=httpx.MockTransport(handler)).generate(REQ).truncated
    complet = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"message": {"content": "fin"}, "done_reason": "stop"})
    )
    assert not OllamaProvider("qwen2.5:3b", transport=complet).generate(REQ).truncated


def test_gemini_signale_une_reponse_tronquee(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    corps = {"candidates": [{"content": {"parts": [{"text": "début"}]}, "finishReason": "MAX_TOKENS"}]}
    t = httpx.MockTransport(lambda r: httpx.Response(200, json=corps))
    assert GeminiProvider("x", transport=t).generate(REQ).truncated


class _Tronque(MockProvider):
    def generate(self, request: ChatRequest) -> ChatResponse:
        r = super().generate(request)
        r.truncated = True
        return r


def test_cassette_garde_la_troncature(tmp_path: Path) -> None:
    cassette = tmp_path / "c.jsonl"
    CachedProvider(_Tronque(lambda r: "début"), cassette, CacheMode.AUTO, "mock").generate(REQ)
    assert json.loads(cassette.read_text(encoding="utf-8"))["truncated"] is True
    assert CachedProvider(None, cassette, CacheMode.REPLAY, "mock").generate(REQ).truncated


def test_cassette_ancienne_sans_troncature_se_relit(tmp_path: Path) -> None:
    cassette = tmp_path / "c.jsonl"
    ancienne = {"key": REQ.cache_key("mock"), "version": "v", "text": "Paris", "input_tokens": 1}
    cassette.write_text(json.dumps(ancienne) + "\n", encoding="utf-8")
    r = CachedProvider(None, cassette, CacheMode.REPLAY, "mock").generate(REQ)
    assert r.text == "Paris" and r.truncated is False


def _sans_attente(_: float) -> None:
    pass


def _ollama_ok() -> httpx.Response:
    return httpx.Response(200, json={"message": {"content": "Paris"}, "eval_count": 1})


def _sequence(reponses: list[httpx.Response | Exception]) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    appels: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        appels.append(request)
        r = reponses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    return httpx.MockTransport(handler), appels


@pytest.mark.parametrize(
    "echec",
    [
        httpx.Response(429, text="quota"),
        httpx.Response(503, text="surcharge"),
        httpx.ConnectError("connexion refusée"),
        httpx.ReadTimeout("délai dépassé"),
    ],
)
def test_ollama_reessaie_les_erreurs_passageres(echec: httpx.Response | Exception) -> None:
    attentes: list[float] = []
    t, appels = _sequence([echec, _ollama_ok()])
    r = OllamaProvider("qwen2.5:3b", transport=t, retry=RetryPolicy(sleep=attentes.append)).generate(REQ)
    assert r.text == "Paris" and r.attempts == 2 and len(appels) == 2
    assert attentes == [1.0]


def test_ollama_ne_reessaie_pas_une_400() -> None:
    t, appels = _sequence([httpx.Response(400, text="mauvaise requête"), _ollama_ok()])
    with pytest.raises(ProviderError, match="400") as e:
        OllamaProvider("qwen2.5:3b", transport=t, retry=RetryPolicy(sleep=_sans_attente)).generate(REQ)
    assert len(appels) == 1 and e.value.attempts == 1


def test_ollama_abandonne_apres_deux_reessais() -> None:
    attentes: list[float] = []
    t, appels = _sequence([httpx.Response(500, text="panne")] * 4)
    with pytest.raises(ProviderError, match="500") as e:
        OllamaProvider("qwen2.5:3b", transport=t, retry=RetryPolicy(sleep=attentes.append)).generate(REQ)
    assert len(appels) == 3 and e.value.attempts == 3
    assert attentes == [1.0, 2.0]


def test_attente_exponentielle_bornee() -> None:
    p = RetryPolicy(retries=5, base_delay=1.0, max_delay=8.0)
    assert [p.delay(i, None) for i in range(5)] == [1.0, 2.0, 4.0, 8.0, 8.0]
    assert p.delay(0, 30.0) == 30.0


def test_latence_de_la_derniere_tentative_seule(monkeypatch: pytest.MonkeyPatch) -> None:
    horloge = iter([0.0, 100.0, 100.05])  # 1re tentative (échoue), puis début et fin de la 2e
    monkeypatch.setattr(retry_module, "perf_counter", lambda: next(horloge))
    t, _ = _sequence([httpx.Response(503, text="surcharge"), _ollama_ok()])
    r = OllamaProvider("qwen2.5:3b", transport=t, retry=RetryPolicy(sleep=_sans_attente)).generate(REQ)
    assert r.latency_ms == pytest.approx(50.0)


def _claude(monkeypatch: pytest.MonkeyPatch, resultats: list[object]) -> list[list[str]]:
    lancements: list[list[str]] = []

    def run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        lancements.append(cmd)
        r = resultats.pop(0)
        if isinstance(r, Exception):
            raise r
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(r), stderr="")

    monkeypatch.setattr(remote.shutil, "which", lambda _: "claude")
    monkeypatch.setattr(remote.subprocess, "run", run)
    return lancements


def test_claude_reessaie_un_delai_depasse(monkeypatch: pytest.MonkeyPatch) -> None:
    ok = {"result": "Paris", "usage": {"output_tokens": 1}}
    lancements = _claude(monkeypatch, [subprocess.TimeoutExpired("claude", 1), ok])
    r = ClaudeCliProvider("haiku", retry=RetryPolicy(sleep=_sans_attente)).generate(REQ)
    assert r.text == "Paris" and r.attempts == 2 and len(lancements) == 2


def test_claude_reessaie_une_surcharge_mais_pas_une_erreur_definitive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    surcharge = {"is_error": True, "result": "API Error: 529 overloaded"}
    ok = {"result": "Paris"}
    lancements = _claude(monkeypatch, [surcharge, ok])
    assert ClaudeCliProvider("haiku", retry=RetryPolicy(sleep=_sans_attente)).generate(REQ).text == "Paris"
    assert len(lancements) == 2

    lancements = _claude(monkeypatch, [{"is_error": True, "result": "modèle inconnu"}, ok])
    with pytest.raises(ProviderError, match="modèle inconnu"):
        ClaudeCliProvider("haiku", retry=RetryPolicy(sleep=_sans_attente)).generate(REQ)
    assert len(lancements) == 1


class _Fixe:
    name = "fixe"
    supports_images = True
    version = "v"

    def __init__(self, reponse: ChatResponse | ProviderError) -> None:
        self._reponse = reponse

    def generate(self, request: ChatRequest) -> ChatResponse:
        if isinstance(self._reponse, ProviderError):
            raise self._reponse
        return self._reponse


def test_la_trace_enregistre_le_nombre_de_tentatives(store: Store) -> None:
    r = store.create_run(
        label="t",
        provider="fixe",
        model="m",
        prompt_id="p",
        prompt_version="v",
        dataset="d",
        dataset_hash="h",
        judge=None,
        git_sha=None,
        config={},
    )
    traced_call(store, _Fixe(ChatResponse("Paris", attempts=2)), REQ, r, "c1", "target")
    echec = ProviderError("panne")
    echec.attempts = 3
    with pytest.raises(ProviderError):
        traced_call(store, _Fixe(echec), REQ, r, "c2", "target")
    spans = store.query("SELECT case_id, attempt FROM spans WHERE run_id=? ORDER BY case_id", (r,))
    assert [(s["case_id"], s["attempt"]) for s in spans] == [("c1", 2), ("c2", 3)]


def test_gemini_compte_les_jetons_de_reflexion(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    corps = {
        "candidates": [{"content": {"parts": [{"text": "Paris"}]}}],
        "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 10, "thoughtsTokenCount": 90},
    }
    t = httpx.MockTransport(lambda r: httpx.Response(200, json=corps))
    r = GeminiProvider("gemini-3.5-flash", transport=t).generate(REQ)
    assert r.output_tokens == 100
    assert r.cost_usd == pytest.approx((1000 * 0.50 + 100 * 3.00) / 1_000_000)
