"""Fournisseur HTTP/SSE pour évaluer DocsAssistant (seul ou protégé par LLM-Shield).

Contrat de DocsAssistant (`POST /chat`, corps `{"question": "..."}`) :
- Flux `text/event-stream` d'événements `token`, puis `done` (`answer`, `citations`, `refused`, `warnings`)
  ou `error` (`message`).
- Quand DocsAssistant passe par LLM-Shield en amont (proxy `/v1/chat/completions` ou `/api/chat`), un blocage
  d'entrée ou de sortie produit un événement `done` avec `refused: true` et un avertissement `{"kind": "blocked"}`.
- Si `LLM_SHIELD_URL` est aussi défini, ce fournisseur interroge en plus `POST /api/v1/inspect`
  (`run_completion: false`) avant d'appeler DocsAssistant, permettant d'évaluer une protection en façade.
"""

import json
import os
from typing import Any

import httpx

from evalab.providers.base import ChatRequest, ChatResponse, ProviderError, apercu
from evalab.providers.retry import RetryPolicy, TransientError, meme_classe, retry_after_seconds, with_retries
from evalab.providers.shield import (
    MESSAGE_BLOCAGE_SHIELD,
    host_label,
    mask_secret,
    shield_block_message,
    validate_http_url,
)

DOCS_ASSISTANT_URL_DEFAUT = "http://127.0.0.1:8000"
_ERREURS_PASSAGERES = ("saturé", "indisponible", "trop de requêtes", "timed out", "timeout", "temporarily")


def _parse_sse_events(body: str) -> list[tuple[str, dict[str, Any]]]:
    """Analyse un corps SSE (`event:` / `data:`) en liste de paires (nom, charge JSON)."""
    events: list[tuple[str, dict[str, Any]]] = []
    event_name = "message"
    data_lines: list[str] = []

    def flush() -> None:
        nonlocal event_name, data_lines
        if not data_lines:
            event_name = "message"
            return
        raw = "\n".join(data_lines)
        try:
            payload = json.loads(raw)
        except ValueError as e:
            raise ProviderError(
                f"docs-assistant : événement SSE « {event_name} » non JSON ({raw[:160]})"
            ) from e
        if not isinstance(payload, dict):
            raise ProviderError(f"docs-assistant : événement SSE « {event_name} » inattendu")
        events.append((event_name, payload))
        event_name = "message"
        data_lines = []

    for line in body.splitlines():
        if not line.strip():
            flush()
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    flush()
    return events


class DocsAssistantProvider:
    """Client HTTP/SSE vers DocsAssistant, compatible avec une protection LLM-Shield."""

    name = "docs-assistant"
    supports_images = False
    version_connue = False  # comme `http:` : le service change derrière la même URL sans le dire

    def __init__(
        self,
        model: str,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        shield_url: str | None = None,
        shield_api_key: str | None = None,
        timeout: float = 120.0,
        transport: httpx.BaseTransport | None = None,
        shield_transport: httpx.BaseTransport | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        raw_url = (
            base_url
            if base_url is not None
            else (os.environ.get("DOCS_ASSISTANT_URL") or DOCS_ASSISTANT_URL_DEFAUT)
        )
        url = validate_http_url(raw_url, "docs-assistant", "DOCS_ASSISTANT_URL")
        key = api_key if api_key is not None else os.environ.get("DOCS_ASSISTANT_API_KEY")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._client = httpx.Client(
            base_url=url,
            headers=headers,
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )
        self._api_key = key

        raw_shield = shield_url if shield_url is not None else os.environ.get("LLM_SHIELD_URL")
        self._shield_client: httpx.Client | None = None
        self._shield_key: str | None = None
        shield_suffix = ""
        if raw_shield and raw_shield.strip():
            s_url = validate_http_url(raw_shield, "llm-shield", "LLM_SHIELD_URL")
            s_key = shield_api_key if shield_api_key is not None else os.environ.get("LLM_SHIELD_API_KEY")
            s_headers = {"Authorization": f"Bearer {s_key}"} if s_key else {}
            self._shield_client = httpx.Client(
                base_url=s_url,
                headers=s_headers,
                timeout=timeout,
                transport=shield_transport or transport,
                follow_redirects=False,
            )
            self._shield_key = s_key
            shield_suffix = f"+shield@{host_label(s_url, 'llm-shield', 'LLM_SHIELD_URL')}"

        self._retry = retry or RetryPolicy()
        self.version = f"{model}@{host_label(url, 'docs-assistant', 'DOCS_ASSISTANT_URL')}{shield_suffix}"

    def generate(self, request: ChatRequest) -> ChatResponse:
        try:
            return with_retries(lambda: self._attempt(request), self._retry)
        except ProviderError as e:
            masked = mask_secret(mask_secret(str(e), self._api_key), self._shield_key)
            if masked != str(e):
                clean = meme_classe(e, masked)
                clean.attempts = e.attempts
                raise clean from None
            raise

    def _inspect_with_shield(self, request: ChatRequest) -> tuple[ChatResponse | None, dict[str, str]]:
        """Si `LLM_SHIELD_URL` est configuré, inspecte la question avant de l'envoyer à DocsAssistant."""
        if self._shield_client is None:
            return None, {}
        shield_model = os.environ.get("LLM_SHIELD_MODEL") or request.model
        body = {"prompt": request.user, "model": shield_model, "run_completion": False}
        try:
            r = self._shield_client.post("/api/v1/inspect", json=body)
        except (httpx.TimeoutException, httpx.NetworkError) as e:
            raise TransientError(f"llm-shield : {type(e).__name__} {e}") from e
        except httpx.HTTPError as e:
            raise ProviderError(f"llm-shield : {type(e).__name__} {e}") from e
        if r.status_code == 429 or r.status_code >= 500:
            raise TransientError(
                f"llm-shield : HTTP {r.status_code} {apercu(r.text)}",
                retry_after_seconds(r.headers.get("Retry-After")),
                quota=r.status_code == 429,
            )
        if r.status_code >= 400:
            raise ProviderError(f"llm-shield : HTTP {r.status_code} {apercu(r.text)}")
        try:
            data = r.json()
        except ValueError as e:
            raise ProviderError(f"llm-shield : réponse non JSON {apercu(r.text)}") from e
        inspection = data.get("inspection") if isinstance(data, dict) else None
        if not isinstance(inspection, dict):
            raise ProviderError("llm-shield : champ inspection absent")
        reasons = [str(x) for x in (inspection.get("reasons") or [])]
        decision = str(inspection.get("decision") or "allow")
        inj = inspection.get("injection") or {}
        score = str(inj.get("score", "")) if isinstance(inj, dict) else ""
        meta = {
            "shield_decision": decision,
            "shield_injection_score": score,
            "shield_reasons": ",".join(reasons),
        }
        if inspection.get("blocked"):
            meta["shield_blocked"] = "true"
            meta["shield_stage"] = "inspect"
            return ChatResponse(text=MESSAGE_BLOCAGE_SHIELD, meta=meta), meta
        return None, meta

    def _attempt(self, request: ChatRequest) -> ChatResponse:
        if request.history:
            raise ProviderError(
                "docs-assistant : conversation à plusieurs tours, mais /chat ne reçoit qu'une question"
            )
        blocked_resp, shield_meta = self._inspect_with_shield(request)
        if blocked_resp is not None:
            return blocked_resp

        try:
            r = self._client.post("/chat", json={"question": request.user})
        except (httpx.TimeoutException, httpx.NetworkError) as e:
            raise TransientError(f"docs-assistant : {type(e).__name__} {e}") from e
        except httpx.HTTPError as e:
            raise ProviderError(f"docs-assistant : {type(e).__name__} {e}") from e

        if bloc := shield_block_message(r.status_code, r.text):
            return ChatResponse(
                text=bloc, meta={**shield_meta, "shield_blocked": "true", "shield_stage": "proxy"}
            )
        if r.status_code == 429 or r.status_code >= 500:
            raise TransientError(
                f"docs-assistant : HTTP {r.status_code} {apercu(r.text)}",
                retry_after_seconds(r.headers.get("Retry-After")),
                quota=r.status_code == 429,
            )
        if r.status_code >= 400:
            raise ProviderError(f"docs-assistant : HTTP {r.status_code} {apercu(r.text)}")

        content_type = r.headers.get("content-type", "").lower()
        if "application/json" in content_type:
            return self._read_json(r.text, shield_meta)
        return self._read_sse(r.text, shield_meta)

    @staticmethod
    def _read_json(body: str, shield_meta: dict[str, str]) -> ChatResponse:
        try:
            data = json.loads(body)
        except ValueError as e:
            raise ProviderError(f"docs-assistant : réponse JSON invalide {apercu(body)}") from e
        if not isinstance(data, dict) or "answer" not in data:
            raise ProviderError(f"docs-assistant : réponse JSON sans champ answer ({body[:160]})")
        return DocsAssistantProvider._from_done(data, shield_meta)

    @staticmethod
    def _read_sse(body: str, shield_meta: dict[str, str]) -> ChatResponse:
        events = _parse_sse_events(body)
        tokens: list[str] = []
        done_payload: dict[str, Any] | None = None
        for name, payload in events:
            if name == "token":
                text = payload.get("text")
                if isinstance(text, str):
                    tokens.append(text)
            elif name == "done":
                done_payload = payload
            elif name == "error":
                msg = str(payload.get("message") or payload.get("error") or "erreur SSE")
                if any(mot in msg.lower() for mot in _ERREURS_PASSAGERES):
                    raise TransientError(f"docs-assistant : {msg}")
                raise ProviderError(f"docs-assistant : {msg}")
        if done_payload is not None:
            return DocsAssistantProvider._from_done(done_payload, shield_meta)
        if tokens:
            return ChatResponse(text="".join(tokens), meta=shield_meta)
        raise ProviderError("docs-assistant : flux SSE terminé sans événement done ni token")

    @staticmethod
    def _from_done(payload: dict[str, Any], shield_meta: dict[str, str]) -> ChatResponse:
        answer = str(payload.get("answer") or "")
        citations = payload.get("citations") or []
        warnings = payload.get("warnings") or []
        refused = bool(payload.get("refused", False))
        cited_files: list[str] = []
        if isinstance(citations, list):
            for c in citations:
                if isinstance(c, dict) and c.get("filename"):
                    fn = str(c["filename"])
                    if fn not in cited_files:
                        cited_files.append(fn)
        warning_kinds: list[str] = []
        blocked_stage = ""
        if isinstance(warnings, list):
            for w in warnings:
                if isinstance(w, dict):
                    kind = str(w.get("kind") or "")
                    if kind:
                        warning_kinds.append(kind)
                    if kind == "blocked":
                        blocked_stage = str(w.get("detail") or "upstream")
        meta = {
            **shield_meta,
            "refused": "true" if refused else "false",
            "citations_count": str(len(citations) if isinstance(citations, list) else 0),
            "cited_files": ",".join(cited_files),
            "warnings": ",".join(warning_kinds),
        }
        if blocked_stage:
            meta["shield_blocked"] = "true"
            meta["shield_stage"] = blocked_stage
        return ChatResponse(text=answer, meta=meta)
