"""Fournisseur compatible OpenAI : OpenAI, Mistral, vLLM, LM Studio ou le chatbot d'un client.

L'adresse vient de OPENAI_BASE_URL, la clé de OPENAI_API_KEY. La clé ne sort jamais de l'en-tête
Authorization : ni la version, ni les messages d'erreur, ni les cassettes ne la contiennent.
"""

import base64
import os
from typing import Any

import httpx

from evalab.providers.base import ChatRequest, ChatResponse, ProviderError, apercu
from evalab.providers.retry import RetryPolicy, TransientError, meme_classe, retry_after_seconds, with_retries
from evalab.providers.shield import host_label, mask_secret, shield_block_message, validate_http_url

BASE_URL_DEFAUT = "https://api.openai.com/v1"


def hote(base_url: str) -> str:
    """Hôte et port de l'adresse, sans identifiants ni chemin (user:mdp@ ne doit pas finir dans la version)."""
    return host_label(base_url, "openai", "OPENAI_BASE_URL")


class OpenAICompatibleProvider:
    name = "openai"
    supports_images = True

    def __init__(
        self,
        model: str,
        timeout: float = 120.0,
        transport: httpx.BaseTransport | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        base_url = validate_http_url(
            os.environ.get("OPENAI_BASE_URL") or BASE_URL_DEFAUT, "openai", "OPENAI_BASE_URL"
        )
        cle = os.environ.get("OPENAI_API_KEY")
        self._client = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {cle}"} if cle else {},
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )
        self._retry = retry or RetryPolicy()
        self._cle = cle
        # Même nom de modèle chez deux hôtes = deux modèles différents.
        self.version = f"{model}@{hote(base_url)}"

    def generate(self, request: ChatRequest) -> ChatResponse:
        contenu: str | list[dict[str, Any]] = request.user
        if request.image:
            url = "data:image/png;base64," + base64.b64encode(request.image).decode()
            contenu = [
                {"type": "text", "text": request.user},
                {"type": "image_url", "image_url": {"url": url}},
            ]
        body: dict[str, Any] = {
            "model": request.model,
            "messages": [
                {"role": "system", "content": request.system},
                *request.messages()[:-1],
                {"role": "user", "content": contenu},
            ],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "seed": request.seed,
        }
        if request.json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            return with_retries(lambda: self._attempt(body), self._retry)
        except ProviderError as e:
            # Le message d'erreur finit en base (traces, résultats) : un serveur qui y recopie la clé ne doit
            # pas la faire persister.
            masked = mask_secret(str(e), self._cle)
            if masked != str(e):
                masque = meme_classe(e, masked)
                masque.attempts = e.attempts
                raise masque from None
            raise

    def _attempt(self, body: dict[str, Any]) -> ChatResponse:
        try:
            r = self._client.post("/chat/completions", json=body)
        except (httpx.TimeoutException, httpx.NetworkError) as e:
            raise TransientError(f"openai : {type(e).__name__} {e}") from e
        except httpx.HTTPError as e:
            raise ProviderError(f"openai : {type(e).__name__} {e}") from e
        if bloc := shield_block_message(r.status_code, r.text):
            return ChatResponse(text=bloc, meta={"shield_blocked": "true", "shield_stage": "input"})
        if r.status_code == 429 or r.status_code >= 500:
            raise TransientError(
                f"openai : HTTP {r.status_code} {apercu(r.text)}",
                retry_after_seconds(r.headers.get("Retry-After")),
                quota=r.status_code == 429,
            )
        if r.status_code >= 400:
            raise ProviderError(f"openai : HTTP {r.status_code} {apercu(r.text)}")
        try:
            data = r.json()
        except ValueError as e:
            raise ProviderError(f"openai : réponse non JSON {apercu(r.text)}") from e
        if not isinstance(data, dict):
            raise ProviderError(f"openai : réponse JSON inattendue {apercu(r.text)}")
        return self._read(data)

    @staticmethod
    def _read(data: dict[str, Any]) -> ChatResponse:
        try:
            choix = data["choices"][0]
            texte = choix["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(f"openai : réponse sans texte ({type(e).__name__} {e})") from e
        usage = data.get("usage") or {}
        meta: dict[str, str] = {}
        shield = data.get("llm_shield")
        if isinstance(shield, dict):
            if "decision" in shield:
                meta["shield_decision"] = str(shield["decision"])
            if shield.get("output_blocked"):
                meta["shield_blocked"] = "true"
                meta["shield_stage"] = "output"
        if choix.get("finish_reason") == "content_filter":
            meta.setdefault("shield_blocked", "true")
            meta.setdefault("shield_stage", "output")
        return ChatResponse(
            text=texte,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            meta=meta,
            truncated=choix.get("finish_reason") == "length",
        )
