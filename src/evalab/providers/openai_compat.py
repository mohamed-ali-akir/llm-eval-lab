"""Fournisseur compatible OpenAI : OpenAI, Mistral, vLLM, LM Studio ou le chatbot d'un client.

L'adresse vient de OPENAI_BASE_URL, la clé de OPENAI_API_KEY. La clé ne sort jamais de l'en-tête
Authorization : ni la version, ni les messages d'erreur, ni les cassettes ne la contiennent.
"""

import base64
import os
from typing import Any
from urllib.parse import urlsplit

import httpx

from evalab.providers.base import ChatRequest, ChatResponse, ProviderError
from evalab.providers.retry import RetryPolicy, post_json, with_retries

BASE_URL_DEFAUT = "https://api.openai.com/v1"


def hote(base_url: str) -> str:
    """Hôte et port de l'adresse, sans identifiants ni chemin (user:mdp@ ne doit pas finir dans la version)."""
    parties = urlsplit(base_url)
    if not parties.hostname:
        raise ProviderError(
            f"openai : OPENAI_BASE_URL invalide, hôte absent ({parties.scheme or 'sans schéma'})"
        )
    return f"{parties.hostname}:{parties.port}" if parties.port else parties.hostname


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
        base_url = (os.environ.get("OPENAI_BASE_URL") or BASE_URL_DEFAUT).rstrip("/")
        cle = os.environ.get("OPENAI_API_KEY")
        self._client = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {cle}"} if cle else {},
            timeout=timeout,
            transport=transport,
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
            "messages": [{"role": "system", "content": request.system}, {"role": "user", "content": contenu}],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "seed": request.seed,
        }
        if request.json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            return with_retries(
                lambda: self._read(post_json(self._client, "/chat/completions", body, "openai")), self._retry
            )
        except ProviderError as e:
            # Le message d'erreur finit en base (traces, résultats) : un serveur qui y recopie la clé ne doit
            # pas la faire persister.
            if self._cle and self._cle in str(e):
                masque = ProviderError(str(e).replace(self._cle, "***"))
                masque.attempts = e.attempts
                raise masque from None
            raise

    @staticmethod
    def _read(data: dict[str, Any]) -> ChatResponse:
        try:
            choix = data["choices"][0]
            texte = choix["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(f"openai : réponse sans texte ({type(e).__name__} {e})") from e
        usage = data.get("usage") or {}
        return ChatResponse(
            text=texte,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            truncated=choix.get("finish_reason") == "length",
        )
