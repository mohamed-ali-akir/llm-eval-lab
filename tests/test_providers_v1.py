"""Vague 2, V1 : troncature, réessais communs, tentatives, jetons de réflexion, fournisseur OpenAI."""

import json
from pathlib import Path

import httpx
import pytest

from evalab.providers.base import ChatRequest, ChatResponse
from evalab.providers.cache import CachedProvider, CacheMode
from evalab.providers.remote import GeminiProvider, OllamaProvider
from evalab.providers.testing import MockProvider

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
