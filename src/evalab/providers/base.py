"""Contrat commun des fournisseurs de modèles."""

import hashlib
import json
from dataclasses import dataclass, field
from typing import Protocol

from evalab.core.texte import sans_demi_caractere


class ProviderError(Exception):
    """Échec d'un appel (réseau, quota, réponse invalide). L'exécuteur le transforme en résultat « erreur »."""

    attempts: int = 1  # tentatives faites avant d'abandonner (renseigné par la politique de réessai)


# Limite de jetons de sortie par défaut. La changer change la clé de toutes les cassettes.
DEFAULT_MAX_TOKENS = 512


@dataclass(frozen=True)
class ChatRequest:
    model: str
    system: str
    user: str
    image: bytes | None = None
    temperature: float = 0.0
    seed: int = 0  # varie pour obtenir des tirages distincts (et rejouables) à température > 0
    max_tokens: int = DEFAULT_MAX_TOKENS
    json_mode: bool = False
    # Tours précédents d'une conversation : (« user » ou « assistant », texte), dans l'ordre.
    history: tuple[tuple[str, str], ...] = ()

    def messages(self) -> list[dict[str, str]]:
        """Historique puis message courant, au format rôle/contenu (sans le système)."""
        return [{"role": r, "content": c} for r, c in self.history] + [{"role": "user", "content": self.user}]

    def cache_key(self, provider: str) -> str:
        """Clé de rejeu : tout ce qui change la réponse entre dans la clé."""
        return cle_de(self.contenu_cle(provider))

    def contenu_cle(self, provider: str) -> dict[str, object]:
        """Ce qui entre dans la clé de rejeu (JSON), gardé dans la cassette en mission pour la recalculer."""
        payload: dict[str, object] = {
            "provider": provider,
            "model": self.model,
            "system": self.system,
            "user": self.user,
            "image": hashlib.sha256(self.image).hexdigest() if self.image else None,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "json_mode": self.json_mode,
        }
        if self.history:  # absent hors conversation : les cassettes existantes restent valides
            payload["history"] = [list(m) for m in self.history]
        if self.seed:  # absent à 0 : les cassettes enregistrées avant l'ajout du tirage restent valides
            payload["seed"] = self.seed
        return payload


def cle_de(contenu: dict[str, object]) -> str:
    return hashlib.sha256(json.dumps(contenu, sort_keys=True).encode()).hexdigest()[:24]


# Estimation des jetons quand un fournisseur ne les rapporte pas (chatbot HTTP, `run --dry-run`).
CARACTERES_PAR_JETON = 4

# Longueur gardée d'un corps de réponse cité dans une erreur. Le message est pseudonymisé puis coupé à
# l'enregistrement (500 caractères) : couper ici bien plus loin évite qu'un IBAN ou une carte tronqué,
# dont la clé (mod 97, Luhn) ne se vérifie plus, échappe au masquage et apparaisse dans la partie gardée.
APERCU_ERREUR = 4000


def apercu(texte: str) -> str:
    return texte[:APERCU_ERREUR]


def jetons_estimes(texte: str) -> int:
    return -(-len(texte) // CARACTERES_PAR_JETON)


@dataclass
class ChatResponse:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    cached: bool = False
    meta: dict[str, str] = field(default_factory=dict)
    truncated: bool = False  # réponse coupée par la limite de jetons (max_tokens)
    attempts: int = 1  # tentatives faites, réessais compris (1 pour une réponse rejouée)

    def __post_init__(self) -> None:
        self.text = sans_demi_caractere(self.text)


class ChatProvider(Protocol):
    name: str
    supports_images: bool

    @property
    def version(self) -> str: ...

    def generate(self, request: ChatRequest) -> ChatResponse: ...
