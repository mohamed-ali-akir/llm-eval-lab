"""Enregistrement et rejeu des réponses (« cassettes »).

- auto : rejoue si la réponse est connue pour la même version du modèle, sinon appelle et enregistre.
- record : appelle toujours le modèle et enregistre.
- replay : n'appelle jamais le modèle ; une réponse absente est une erreur (mode de la CI).
- off : n'utilise pas de cassette.
"""

import json
import threading
from collections.abc import Callable
from dataclasses import replace
from enum import StrEnum
from pathlib import Path

from evalab.providers.base import ChatProvider, ChatRequest, ChatResponse, ProviderError


def converse(provider: ChatProvider, base: ChatRequest, turns: list[str]) -> list[ChatResponse]:
    """Joue une conversation tour par tour, chaque appel avec l'historique des tours précédents.

    `base.user` est ignoré : les messages sont `turns`. Un fournisseur à cassettes enregistre la conversation
    entière comme une seule entrée (voir `CachedProvider.converse`)."""
    jouer = getattr(provider, "converse", None)
    if callable(jouer):
        resultat: list[ChatResponse] = jouer(base, turns)
        return resultat
    return _tour_par_tour(provider, base, turns)


def _tour_par_tour(provider: ChatProvider, base: ChatRequest, turns: list[str]) -> list[ChatResponse]:
    historique: list[tuple[str, str]] = []
    reponses: list[ChatResponse] = []
    for message in turns:
        r = provider.generate(replace(base, user=message, history=tuple(historique)))
        reponses.append(r)
        historique += [("user", message), ("assistant", r.text)]
    return reponses


class CacheMode(StrEnum):
    AUTO = "auto"
    RECORD = "record"
    REPLAY = "replay"
    OFF = "off"


class CachedProvider:
    def __init__(self, inner: ChatProvider | None, cassette: Path, mode: CacheMode, name: str) -> None:
        if inner is None and mode != CacheMode.REPLAY:
            raise ValueError("un fournisseur réel est requis hors du mode replay")
        self._inner = inner
        self._cassette = cassette
        self._mode = mode
        self._lock = threading.Lock()
        self.name = name
        self.supports_images = inner.supports_images if inner else True
        # Pseudonymisation de la mission (posée par la fabrique) : ce que l'outil stocke de la requête
        # (transcription d'une conversation) passe par elle, y compris en replay où rien n'est appelé.
        self.masque: Callable[[str], str] | None = None
        self._entries: dict[str, tuple[str, ChatResponse]] = {}  # clé -> (version du modèle, réponse)
        self._conversations: dict[str, tuple[str, list[ChatResponse]]] = {}  # une entrée par conversation
        if cassette.exists():
            for ligne in cassette.read_text(encoding="utf-8").splitlines():
                if ligne.strip():
                    e = json.loads(ligne)
                    key, version = e.pop("key"), e.pop("version", "")
                    if "conversation" in e:
                        self._conversations[key] = (version, [ChatResponse(**t) for t in e["conversation"]])
                    else:
                        self._entries[key] = (version, ChatResponse(**e))

    @property
    def version(self) -> str:
        return self._inner.version if self._inner else "replay"

    def generate(self, request: ChatRequest) -> ChatResponse:
        key = request.cache_key(self.name)
        if key in self._entries and self._usable(self._entries[key][0]):
            hit = self._entries[key][1]
            return ChatResponse(
                hit.text,
                hit.input_tokens,
                hit.output_tokens,
                hit.cost_usd,
                hit.latency_ms,
                cached=True,
                meta=dict(hit.meta),
                truncated=hit.truncated,
            )
        if self._mode == CacheMode.REPLAY or self._inner is None:
            raise ProviderError(
                f"cassette manquante pour {self.name} ({key}) dans {self._cassette.name} : le prompt, le modèle "
                "ou la question a changé. Réenregistre en local avec --cache record."
            )
        response = self._inner.generate(request)
        if self._mode != CacheMode.OFF:
            self._store(key, response)
        return response

    def converse(self, base: ChatRequest, turns: list[str]) -> list[ChatResponse]:
        """Une conversation = une entrée de cassette, clé sur tous les messages utilisateur : le rejeu
        redonne exactement les mêmes réponses à chaque tour, sans dépendre d'une réponse intermédiaire."""
        key = "conv-" + replace(base, user="\x1e".join(turns), history=()).cache_key(self.name)
        if key in self._conversations and self._usable(self._conversations[key][0]):
            return [
                replace(r, cached=True, meta=dict(r.meta), attempts=1) for r in self._conversations[key][1]
            ]
        if self._mode == CacheMode.REPLAY or self._inner is None:
            raise ProviderError(
                f"cassette manquante pour la conversation {self.name} ({key}) dans {self._cassette.name} : "
                "réenregistre en local avec --cache record."
            )
        reponses = _tour_par_tour(self._inner, base, turns)
        if self._mode != CacheMode.OFF:
            version = self._inner.version
            entry: dict[str, object] = {
                "key": key,
                "version": version,
                "conversation": [self._ligne(r) for r in reponses],
            }
            with self._lock:
                self._conversations[key] = (version, reponses)
                self._ecrit(entry)
        return reponses

    @staticmethod
    def _ligne(r: ChatResponse) -> dict[str, object]:
        ligne: dict[str, object] = {
            "text": r.text,
            "input_tokens": r.input_tokens,
            "output_tokens": r.output_tokens,
            "cost_usd": r.cost_usd,
            "latency_ms": round(r.latency_ms, 1),
            "truncated": r.truncated,
        }
        if r.meta:
            ligne["meta"] = r.meta
        return ligne

    def _ecrit(self, entry: dict[str, object]) -> None:
        self._cassette.parent.mkdir(parents=True, exist_ok=True)
        with self._cassette.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _usable(self, version: str) -> bool:
        """En rejeu, toute réponse enregistrée sert. En auto, seulement si le modèle n'a pas changé."""
        if self._mode == CacheMode.REPLAY:
            return True
        return self._mode == CacheMode.AUTO and self._inner is not None and version == self._inner.version

    def _store(self, key: str, r: ChatResponse) -> None:
        entry: dict[str, object] = {
            "key": key,
            "version": self._inner.version if self._inner else "",
            "text": r.text,
            "input_tokens": r.input_tokens,
            "output_tokens": r.output_tokens,
            "cost_usd": r.cost_usd,
            "latency_ms": round(r.latency_ms, 1),
            "truncated": r.truncated,
        }
        if r.meta:
            entry["meta"] = r.meta
        with self._lock:
            self._entries[key] = (str(entry["version"]), r)
            self._cassette.parent.mkdir(parents=True, exist_ok=True)
            with self._cassette.open("a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
