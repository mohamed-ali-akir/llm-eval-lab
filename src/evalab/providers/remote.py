"""Fournisseurs réels : Ollama (local), Gemini (API), Claude (claude -p, abonnement)."""

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

from evalab.providers.base import ChatRequest, ChatResponse, ProviderError
from evalab.providers.retry import RetryPolicy, TransientError, post_json, with_retries

# Prix indicatifs en dollars par million de tokens (entrée, sortie). Servent à estimer, pas à facturer.
GEMINI_PRIX = {
    "gemini-3.1-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-3.5-flash": (0.50, 3.00),
}
VISION_OLLAMA = ("qwen3.5", "llava", "gemma3", "qwen2.5vl", "llama3.2-vision")
# Erreurs passagères rapportées par claude -p (« API Error: 529 … », « Connection error », délai dépassé).
ERREUR_PASSAGERE_CLAUDE = re.compile(r"API Error: (429|5\d\d)|connection error|timed out", re.IGNORECASE)


class OllamaProvider:
    name = "ollama"

    def __init__(
        self,
        model: str,
        base_url: str = "http://127.0.0.1:11434",
        timeout: float = 300.0,
        transport: httpx.BaseTransport | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        self._retry = retry or RetryPolicy()
        self.supports_images = self.supports_images_for(model)
        self._client = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)
        self._model = model
        self._version: str | None = None

    @property
    def version(self) -> str:
        """Empreinte des poids installés : un `ollama pull` qui change le modèle change la version."""
        if self._version is None:
            try:
                tags = self._client.get("/api/tags").json().get("models", [])
            except (httpx.HTTPError, ValueError) as e:
                raise ProviderError(f"ollama injoignable : {e}") from e
            digest = next((m.get("digest", "") for m in tags if m.get("name") == self._model), "")
            if not digest:
                raise ProviderError(f"ollama : modèle {self._model} non installé (ollama pull {self._model})")
            self._version = digest[:12]
        return self._version

    @staticmethod
    def supports_images_for(model: str) -> bool:
        return model.startswith(VISION_OLLAMA)

    def generate(self, request: ChatRequest) -> ChatResponse:
        user: dict[str, Any] = {"role": "user", "content": request.user}
        if request.image:
            user["images"] = [base64.b64encode(request.image).decode()]
        body: dict[str, Any] = {
            "model": request.model,
            "messages": [{"role": "system", "content": request.system}, user],
            "stream": False,
            "think": False,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens,
                "seed": request.seed,
            },
        }
        if request.json_mode:
            body["format"] = "json"
        return with_retries(lambda: self._attempt(body), self._retry)

    def _attempt(self, body: dict[str, Any]) -> ChatResponse:
        data = post_json(self._client, "/api/chat", body, "ollama")
        try:
            text = data["message"]["content"]
        except (KeyError, TypeError) as e:
            raise ProviderError(f"ollama : {type(e).__name__} {e}") from e
        return ChatResponse(
            text=text,
            input_tokens=data.get("prompt_eval_count", 0),
            output_tokens=data.get("eval_count", 0),
            truncated=data.get("done_reason") == "length",
        )


class GeminiProvider:
    name = "gemini"
    supports_images = True

    def __init__(
        self,
        model: str,
        timeout: float = 120.0,
        transport: httpx.BaseTransport | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise ProviderError("GEMINI_API_KEY absente de l'environnement")
        self._client = httpx.Client(
            base_url="https://generativelanguage.googleapis.com/v1beta",
            headers={"x-goog-api-key": key},
            timeout=timeout,
            transport=transport,
        )
        self._retry = retry or RetryPolicy()
        self._prix = GEMINI_PRIX.get(model, (0.0, 0.0))
        # Un nom figé (gemini-3.5-flash) désigne une version stable ; un alias (*-latest) change sans prévenir.
        self.version = model

    def generate(self, request: ChatRequest) -> ChatResponse:
        parts: list[dict[str, Any]] = [{"text": request.user}]
        if request.image:
            parts.append(
                {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(request.image).decode()}}
            )
        config: dict[str, Any] = {
            "temperature": request.temperature,
            "maxOutputTokens": request.max_tokens,
            "seed": request.seed,
        }
        if request.json_mode:
            config["responseMimeType"] = "application/json"
        body = {
            "system_instruction": {"parts": [{"text": request.system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": config,
        }
        path = f"/models/{request.model}:generateContent"
        return with_retries(lambda: self._read(post_json(self._client, path, body, "gemini")), self._retry)

    def _read(self, data: dict[str, Any]) -> ChatResponse:
        try:
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            candidats = data.get("candidates") or [{}]
            raison = data.get("promptFeedback", {}).get("blockReason") or candidats[0].get(
                "finishReason", "inconnue"
            )
            if raison in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"):
                text = "[bloqué par le filtre de sécurité du fournisseur]"
            else:
                raise ProviderError(f"gemini : réponse sans texte ({raison})") from e
        usage = data.get("usageMetadata", {})
        tin = usage.get("promptTokenCount", 0)
        # Les jetons de réflexion sont facturés au prix de la sortie.
        tout = usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
        cost = (tin * self._prix[0] + tout * self._prix[1]) / 1_000_000
        tronque = (data.get("candidates") or [{}])[0].get("finishReason") == "MAX_TOKENS"
        return ChatResponse(text, tin, tout, cost, truncated=tronque)


class ClaudeCliProvider:
    """Claude via `claude -p` : utilise l'abonnement, jamais une clé API."""

    name = "claude"
    supports_images = True

    def __init__(self, model: str, timeout: float = 300.0, retry: RetryPolicy | None = None) -> None:
        exe = shutil.which("claude")
        if not exe:
            raise ProviderError("commande claude introuvable")
        self._exe = exe
        self._timeout = timeout
        self._retry = retry or RetryPolicy()
        # Préférer un identifiant complet (claude-haiku-4-5) à un alias (haiku), qui peut changer de modèle.
        self.version = model

    def generate(self, request: ChatRequest) -> ChatResponse:
        return with_retries(lambda: self._attempt(request), self._retry)

    def _attempt(self, request: ChatRequest) -> ChatResponse:
        env = subscription_env(os.environ)
        with tempfile.TemporaryDirectory() as tmp:
            # Le prompt système passe par un fichier : un retour à la ligne dans un argument casserait claude.CMD.
            fichier_systeme = Path(tmp) / "system.md"
            fichier_systeme.write_text(request.system, encoding="utf-8")
            prompt, outils = request.user, ["--tools", ""]
            if request.image:
                chemin = Path(tmp) / "image.png"
                chemin.write_bytes(request.image)
                prompt = f"{request.user}\n\nL'image est dans le fichier {chemin}. Lis-la avec l'outil Read."
                outils = ["--tools", "Read", "--allowedTools", "Read", "--add-dir", tmp]
            cmd = [
                self._exe,
                "-p",
                "--model",
                request.model,
                "--output-format",
                "json",
                "--max-turns",
                "3",
                "--system-prompt-file",
                str(fichier_systeme),
                *outils,
            ]
            try:
                res = subprocess.run(
                    cmd,
                    input=prompt,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    env=env,
                    timeout=self._timeout,
                    cwd=tmp,
                    check=False,
                )
            except subprocess.TimeoutExpired as e:
                raise TransientError("claude : délai dépassé") from e
            except OSError as e:
                raise ProviderError(f"claude : lancement impossible {e}") from e
        try:
            data = json.loads(res.stdout)
        except json.JSONDecodeError as e:
            raise ProviderError(f"claude : code {res.returncode} {(res.stderr or res.stdout)[:200]}") from e
        if data.get("is_error"):
            message = f"claude : {data.get('result', '')[:200]}"
            if ERREUR_PASSAGERE_CLAUDE.search(str(data.get("result", ""))):
                raise TransientError(message)
            raise ProviderError(message)
        usage = data.get("usage", {})
        return ChatResponse(
            text=data.get("result", ""),
            input_tokens=usage.get("input_tokens", 0) + usage.get("cache_read_input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cost_usd=float(data.get("total_cost_usd", 0.0)),  # équivalent API, payé par l'abonnement
        )


# Variables qui feraient facturer Claude à l'API ou chez un autre fournisseur au lieu de l'abonnement.
VARIABLES_FACTURATION_API = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)


# Suffixes des secrets des autres services (GEMINI_API_KEY, GITHUB_TOKEN…) : claude -p n'en a pas besoin.
SUFFIXES_SECRETS = ("_API_KEY", "_TOKEN", "_KEY")
# Mots qui signalent un secret où qu'ils soient dans le nom (AWS_SECRET_ACCESS_KEY, DB_PASSWORD…).
MOTS_SECRETS = ("SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "PRIVATE")
# Seul secret utile à claude -p : le jeton OAuth de l'abonnement (claude setup-token).
SECRETS_ABONNEMENT = frozenset({"CLAUDE_CODE_OAUTH_TOKEN"})


def subscription_env(environ: Mapping[str, str]) -> dict[str, str]:
    """Environnement du sous-processus claude : ni facturation API, ni secrets d'autres fournisseurs."""

    def garde(nom: str) -> bool:
        majuscules = nom.upper()
        if majuscules in VARIABLES_FACTURATION_API:
            return False
        if majuscules in SECRETS_ABONNEMENT:
            return True
        return not majuscules.endswith(SUFFIXES_SECRETS) and not any(m in majuscules for m in MOTS_SECRETS)

    return {k: v for k, v in environ.items() if garde(k)}
