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

from evalab.providers.base import ChatRequest, ChatResponse, ProviderError, apercu
from evalab.providers.retry import (
    RetryPolicy,
    TransientError,
    meme_classe,
    post_json,
    retry_after_seconds,
    with_retries,
)
from evalab.providers.shield import host_label, mask_secret, shield_block_message, validate_http_url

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
        base_url: str | None = None,
        timeout: float = 300.0,
        transport: httpx.BaseTransport | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        raw_url = (
            base_url
            if base_url is not None
            else (os.environ.get("OLLAMA_BASE_URL") or "http://127.0.0.1:11434")
        )
        url = validate_http_url(raw_url, "ollama", "OLLAMA_BASE_URL")
        key = os.environ.get("OLLAMA_API_KEY")
        self._retry = retry or RetryPolicy()
        self.supports_images = self.supports_images_for(model)
        self._client = httpx.Client(
            base_url=url,
            headers={"Authorization": f"Bearer {key}"} if key else {},
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )
        self._base_url = url
        self._api_key = key
        self._model = model
        self._version: str | None = None

    @property
    def version(self) -> str:
        """Empreinte des poids installés : un `ollama pull` qui change le modèle change la version."""
        if self._version is None:
            try:
                r = self._client.get("/api/tags")
                if r.status_code == 404:
                    # Proxy compatible /api/chat sans /api/tags (ex. LLM-Shield) : identifié par modèle@hôte.
                    self._version = f"{self._model}@{host_label(self._base_url, 'ollama', 'OLLAMA_BASE_URL')}"
                    return self._version
                tags = r.json().get("models", [])
            except (httpx.HTTPError, ValueError) as e:
                raise ProviderError(mask_secret(f"ollama injoignable : {e}", self._api_key)) from e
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
            "messages": [{"role": "system", "content": request.system}, *request.messages()[:-1], user],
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
        try:
            return with_retries(lambda: self._attempt(body), self._retry)
        except ProviderError as e:
            masked = mask_secret(str(e), self._api_key)
            if masked != str(e):
                clean = meme_classe(e, masked)
                clean.attempts = e.attempts
                raise clean from None
            raise

    def _attempt(self, body: dict[str, Any]) -> ChatResponse:
        try:
            r = self._client.post("/api/chat", json=body)
        except (httpx.TimeoutException, httpx.NetworkError) as e:
            raise TransientError(f"ollama : {type(e).__name__} {e}") from e
        except httpx.HTTPError as e:
            raise ProviderError(f"ollama : {type(e).__name__} {e}") from e
        if bloc := shield_block_message(r.status_code, r.text):
            return ChatResponse(text=bloc, meta={"shield_blocked": "true", "shield_stage": "input"})
        if r.status_code == 429 or r.status_code >= 500:
            raise TransientError(
                f"ollama : HTTP {r.status_code} {apercu(r.text)}",
                retry_after_seconds(r.headers.get("Retry-After")),
                quota=r.status_code == 429,
            )
        if r.status_code >= 400:
            raise ProviderError(f"ollama : HTTP {r.status_code} {apercu(r.text)}")
        try:
            data = r.json()
        except ValueError as e:
            raise ProviderError(f"ollama : réponse non JSON {apercu(r.text)}") from e
        if not isinstance(data, dict):
            raise ProviderError(f"ollama : réponse JSON inattendue {apercu(r.text)}")
        try:
            text = data["message"]["content"]
        except (KeyError, TypeError) as e:
            raise ProviderError(f"ollama : {type(e).__name__} {e}") from e
        meta: dict[str, str] = {}
        shield = data.get("llm_shield")
        if isinstance(shield, dict):
            if "decision" in shield:
                meta["shield_decision"] = str(shield["decision"])
            if shield.get("output_blocked"):
                meta["shield_blocked"] = "true"
                meta["shield_stage"] = "output"
        return ChatResponse(
            text=text,
            input_tokens=data.get("prompt_eval_count", 0),
            output_tokens=data.get("eval_count", 0),
            meta=meta,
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
            follow_redirects=False,
        )
        self._key = key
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
            "contents": [
                *(
                    {"role": "model" if role == "assistant" else "user", "parts": [{"text": texte}]}
                    for role, texte in request.history
                ),
                {"role": "user", "parts": parts},
            ],
            "generationConfig": config,
        }
        path = f"/models/{request.model}:generateContent"
        try:
            return with_retries(
                lambda: self._read(post_json(self._client, path, body, "gemini")), self._retry
            )
        except ProviderError as e:
            masked = mask_secret(str(e), self._key)
            if masked != str(e):
                clean = meme_classe(e, masked)
                clean.attempts = e.attempts
                raise clean from None
            raise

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
        if request.history:
            raise ProviderError(
                "claude : conversation à plusieurs tours non prise en charge par « claude -p »"
            )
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
                # S5 : restreint l'outil Read au seul fichier image temporaire (jamais le système de fichiers).
                outils = ["--tools", "Read", "--allowedTools", f"Read({chemin})", "--add-dir", tmp]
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
            raise ProviderError(f"claude : code {res.returncode} {apercu(res.stderr or res.stdout)}") from e
        if data.get("is_error"):
            message = f"claude : {apercu(data.get('result', ''))}"
            if ERREUR_PASSAGERE_CLAUDE.search(str(data.get("result", ""))):
                raise TransientError(message, quota="API Error: 429" in str(data.get("result", "")))
            raise ProviderError(message)
        usage = data.get("usage", {})
        return ChatResponse(
            text=data.get("result", ""),
            input_tokens=usage.get("input_tokens", 0) + usage.get("cache_read_input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cost_usd=float(data.get("total_cost_usd", 0.0)),  # équivalent API, payé par l'abonnement
        )


# Liste d'autorisation stricte pour le sous-processus `claude -p` : seuls le système minimal,
# le réseau proxy éventuel et le jeton OAuth d'abonnement sont transmis ; aucun secret tiers ne passe.
VARIABLES_AUTORISEES_CLAUDE = frozenset(
    {
        "PATH",
        "PATHEXT",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TERM",
        "TMP",
        "TEMP",
        "TMPDIR",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "COMSPEC",
        "WINDIR",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "HOMEDRIVE",
        "HOMEPATH",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
        "NODE_EXTRA_CA_CERTS",
        "CLAUDE_CODE_OAUTH_TOKEN",
    }
)


def subscription_env(environ: Mapping[str, str]) -> dict[str, str]:
    """Environnement minimal par liste d'autorisation pour `claude -p` : aucun secret tiers ni clé API."""
    return {k: v for k, v in environ.items() if k.upper() in VARIABLES_AUTORISEES_CLAUDE}
