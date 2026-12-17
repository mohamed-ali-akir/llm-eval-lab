"""Construit un fournisseur à partir de « fournisseur:modèle »."""

from pathlib import Path

from evalab.core.erreurs import CibleInvalide
from evalab.licences import verifier_licence, verifier_transport
from evalab.providers.base import ChatProvider
from evalab.providers.cache import CachedProvider, CacheMode
from evalab.providers.docs_assistant import DocsAssistantProvider
from evalab.providers.http_client import HttpProvider, charger_cibles
from evalab.providers.openai_compat import OpenAICompatibleProvider
from evalab.providers.pseudo import PseudoProvider
from evalab.providers.remote import ClaudeCliProvider, GeminiProvider, OllamaProvider
from evalab.providers.testing import COMPORTEMENTS, SIMULES, MockProvider
from evalab.pseudo import Pseudonymiseur

FOURNISSEURS = ("ollama", "gemini", "claude", "openai", "docs-assistant", "http", "mock")


def parse_target(spec: str) -> tuple[str, str]:
    """« ollama:qwen2.5:7b » -> (« ollama », « qwen2.5:7b »)."""
    provider, _, model = spec.partition(":")
    if provider not in FOURNISSEURS or not model:
        raise CibleInvalide(f"cible invalide « {spec} » : attendu <{'|'.join(FOURNISSEURS)}>:<modèle>")
    return provider, model


def make_provider(
    provider: str,
    model: str,
    cassettes: Path,
    mode: CacheMode,
    cibles_http: Path | None = None,
    pseudo: Pseudonymiseur | None = None,
    mission: Path | None = None,
) -> CachedProvider:
    verifier_licence(mission, provider, model)
    inner: ChatProvider | None = None
    if mode != CacheMode.REPLAY:
        if provider == "ollama":
            inner = OllamaProvider(model)
        elif provider == "gemini":
            inner = GeminiProvider(model)
        elif provider == "claude":
            inner = ClaudeCliProvider(model)
        elif provider == "openai":
            inner = OpenAICompatibleProvider(model)
        elif provider == "docs-assistant":
            inner = DocsAssistantProvider(model)
        elif provider == "http":
            cibles = charger_cibles(cibles_http) if cibles_http else {}
            if model not in cibles:
                raise CibleInvalide(f"cible http:{model} absente de {cibles_http} (section [http.{model}])")
            verifier_transport(mission, f"http:{model}", cibles[model].url)
            inner = HttpProvider(cibles[model])
        elif provider == "mock":
            if model in SIMULES:
                inner = SIMULES[model]()
            elif model in COMPORTEMENTS:
                inner = MockProvider(COMPORTEMENTS[model])
            else:
                disponibles = sorted([*COMPORTEMENTS, *SIMULES])
                raise CibleInvalide(f"mock inconnu : {model} ; disponibles : {disponibles}")
        else:
            raise CibleInvalide(f"fournisseur inconnu : {provider}")
    if inner is not None and pseudo is not None:
        inner = PseudoProvider(inner, pseudo)  # avant la cassette : elle ne voit que des jetons
    fichier = cassettes / f"{provider}__{model.replace(':', '_').replace('/', '_')}.jsonl"
    cached = CachedProvider(inner, fichier, mode, name=provider)
    if pseudo is not None:
        cached.masque = pseudo.texte
    if mode == CacheMode.REPLAY and provider == "ollama":
        cached.supports_images = OllamaProvider.supports_images_for(model)
    elif mode == CacheMode.REPLAY and provider in ("docs-assistant", "http"):
        cached.supports_images = False
    return cached
