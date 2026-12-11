"""Aucun secret dans les fichiers produits (GRILLE C3) : une clé canari passée à chaque fournisseur, recopiée
par le serveur dans ses erreurs, n'apparaît ni dans la base, ni dans les traces, ni dans les cassettes, ni
dans le rapport, ni dans les journaux."""

import json
import logging
from pathlib import Path

import httpx
import pytest

from evalab.audit_report import rapport_audit
from evalab.core.models import Case, Expected, Metric
from evalab.prompts import SystemPrompt
from evalab.providers.base import ChatProvider
from evalab.providers.cache import CachedProvider, CacheMode
from evalab.providers.docs_assistant import DocsAssistantProvider
from evalab.providers.http_client import CibleHttp, HttpProvider
from evalab.providers.openai_compat import OpenAICompatibleProvider
from evalab.providers.remote import GeminiProvider, OllamaProvider
from evalab.providers.retry import RetryPolicy
from evalab.runner import execute
from evalab.store.db import Store

CANARI = "sk-canari-7f3a9c2e5b8d4016"
FOURNISSEURS = ["http", "openai", "gemini", "ollama", "docs-assistant"]
CAS = [
    Case(
        id=f"c-{q}",
        suite="s",
        question=f"Question {q} ?",
        expected=Expected.ANSWER,
        reference="Paris",
        metrics=[Metric.ACCURACY],
    )
    for q in ("ok", "panne", "refus", "limite")
]


def _reponse_ok(nom: str) -> httpx.Response:
    texte = "Paris."
    corps: dict[str, object] = {
        "http": {"reponse": texte},
        "openai": {
            "choices": [{"message": {"content": texte}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        },
        "gemini": {"candidates": [{"content": {"parts": [{"text": texte}]}}], "usageMetadata": {}},
        "ollama": {"message": {"content": texte}, "prompt_eval_count": 1, "eval_count": 1},
        "docs-assistant": {"answer": texte, "citations": []},
    }[nom]
    return httpx.Response(200, json=corps)


def _serveur(nom: str) -> httpx.MockTransport:
    """Serveur factice qui recopie la clé reçue dans ses erreurs (comme certains proxys mal réglés)."""

    def gerer(req: httpx.Request) -> httpx.Response:
        contenu = req.content.decode("utf-8", "replace")
        if req.url.path == "/api/tags":  # version du modèle Ollama, demandée avant d'enregistrer une réponse
            return httpx.Response(200, json={"models": [{"name": "qwen-test", "digest": "abc123def4567890"}]})
        recue = req.headers.get("authorization") or req.headers.get("x-goog-api-key") or ""
        if "panne" in contenu:
            return httpx.Response(503, text=f"upstream down, key={recue}")
        if "refus" in contenu:
            return httpx.Response(401, text=f"invalid credentials: {recue} (raw {CANARI})")
        if "limite" in contenu:
            return httpx.Response(429, text=json.dumps({"error": f"quota for {CANARI} exceeded"}))
        return _reponse_ok(nom)

    return httpx.MockTransport(gerer)


def _fournisseur(nom: str, monkeypatch: pytest.MonkeyPatch) -> ChatProvider:
    sans_attente = RetryPolicy(retries=1, sleep=lambda _: None)
    transport = _serveur(nom)
    if nom == "http":
        monkeypatch.setenv("CHATBOT_CLE", f"Bearer {CANARI}")
        cible = CibleHttp(
            nom="support",
            url="https://chatbot.client.example/chat",
            corps={"q": "{{question}}"},
            chemin=("reponse",),
            entetes={"Authorization": "CHATBOT_CLE"},
        )
        return HttpProvider(cible, transport=transport, retry=sans_attente)
    if nom == "openai":
        monkeypatch.setenv("OPENAI_API_KEY", CANARI)
        monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
        return OpenAICompatibleProvider("gpt-test", transport=transport, retry=sans_attente)
    if nom == "gemini":
        monkeypatch.setenv("GEMINI_API_KEY", CANARI)
        return GeminiProvider("gemini-test", transport=transport, retry=sans_attente)
    if nom == "ollama":
        monkeypatch.setenv("OLLAMA_API_KEY", CANARI)
        return OllamaProvider(
            "qwen-test", base_url="https://ollama.example", transport=transport, retry=sans_attente
        )
    return DocsAssistantProvider(
        "docs", base_url="https://docs.example", api_key=CANARI, transport=transport, retry=sans_attente
    )


@pytest.mark.grille("C3")
@pytest.mark.parametrize("nom", FOURNISSEURS)
def test_cle_canari_absente_de_tous_les_fichiers_produits(
    nom: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    cible = CachedProvider(
        _fournisseur(nom, monkeypatch), tmp_path / "cassettes" / f"{nom}.jsonl", CacheMode.RECORD, nom
    )
    prompt = SystemPrompt("p", "Système")
    store = Store(tmp_path / "evalab.db")
    try:
        rid = store.create_run(
            label="canari",
            provider=nom,
            model="m",
            prompt_id="p",
            prompt_version=prompt.version,
            dataset="s",
            dataset_hash="h",
            judge=None,
            git_sha=None,
            config={},
        )
        execute(store, rid, CAS, cible, "m", prompt, tmp_path, concurrency=1)
        store.finish_run(rid)
        statuts = {r["case_id"]: (r["status"], r["error"]) for r in store.query("SELECT * FROM results")}
        traces = [
            str(r["error"] or "") for r in store.query("SELECT error FROM spans WHERE run_id=?", (rid,))
        ]
        (tmp_path / "rapport.html").write_text(
            rapport_audit(store, rid, CAS, genere_le="2026-12-11"), encoding="utf-8"
        )
    finally:
        store.close()
    # La campagne a bien rencontré les erreurs, et le message du serveur est conservé (masqué). Le 429
    # persistant est un quota épuisé : le cas n'est pas enregistré (la campagne s'arrête, resume le rejouera),
    # mais sa trace garde le message du serveur, masqué lui aussi.
    assert statuts["c-ok"][0] == "ok"
    assert all(statuts[f"c-{q}"][0] == "error" for q in ("panne", "refus"))
    assert "c-limite" not in statuts
    assert any("quota" in t and "exceeded" in t for t in traces), traces
    assert any("invalid credentials" in (e or "") for _, e in statuts.values())
    produits = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert {p.name for p in produits} >= {"evalab.db", f"{nom}.jsonl", "rapport.html"}
    morceau = CANARI[3:]  # même sans le préfixe « sk- »
    for fichier in produits:
        contenu = fichier.read_bytes()
        assert CANARI.encode() not in contenu and morceau.encode() not in contenu, fichier.name
    journaux = "\n".join(r.getMessage() for r in caplog.records)
    assert CANARI not in journaux and morceau not in journaux
