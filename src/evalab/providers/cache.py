"""Enregistrement et rejeu des réponses (« cassettes »).

- auto : rejoue si la réponse est connue pour la même version du modèle, sinon appelle et enregistre.
- record : appelle toujours le modèle et enregistre.
- replay : n'appelle jamais le modèle ; une réponse absente est une erreur (mode de la CI).
- off : n'utilise pas de cassette.
"""

import json
import threading
from enum import StrEnum
from pathlib import Path

from evalab.providers.base import ChatProvider, ChatRequest, ChatResponse, ProviderError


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
        self._entries: dict[str, tuple[str, ChatResponse]] = {}  # clé -> (version du modèle, réponse)
        if cassette.exists():
            for ligne in cassette.read_text(encoding="utf-8").splitlines():
                if ligne.strip():
                    e = json.loads(ligne)
                    key, version = e.pop("key"), e.pop("version", "")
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
