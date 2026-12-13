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
from datetime import UTC, datetime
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


# Date d'enregistrement de chaque entrée : une cassette reçoit des entrées pendant des mois, la date du
# fichier ne dit donc rien de l'âge des réponses qu'elle contient (durée de conservation d'une mission).
CHAMP_DATE = "enregistre"


def _maintenant() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _lignes(cassette: Path) -> list[str]:
    return [ligne for ligne in cassette.read_text(encoding="utf-8").splitlines() if ligne.strip()]


def _reecrit(cassette: Path, lignes: list[str]) -> None:
    tmp = cassette.with_name(cassette.name + ".tmp")
    tmp.write_text("".join(ligne + "\n" for ligne in lignes), encoding="utf-8", newline="\n")
    tmp.replace(cassette)


def dater_cassette(cassette: Path) -> None:
    """Aucune entrée n'est plus récente que la dernière écriture du fichier : une entrée sans date (cassette
    antérieure) ou datée après elle prend la date du fichier. À faire avant d'ajouter une entrée, qui
    rafraîchit cette date."""
    if not cassette.is_file():
        return
    fichier = datetime.fromtimestamp(cassette.stat().st_mtime, UTC)
    lignes, change = [], False
    for ligne in _lignes(cassette):
        e = json.loads(ligne)
        if CHAMP_DATE not in e or datetime.fromisoformat(e[CHAMP_DATE]) > fichier:
            e[CHAMP_DATE] = fichier.isoformat(timespec="seconds")
            ligne, change = json.dumps(e, ensure_ascii=False), True
        lignes.append(ligne)
    if change:
        _reecrit(cassette, lignes)


def elaguer_cassette(cassette: Path, limite: datetime) -> bool:
    """Retire les entrées enregistrées avant `limite` ; efface la cassette si rien ne reste. Rend True si
    le fichier a changé."""
    dater_cassette(cassette)
    if limite.tzinfo is None:
        limite = limite.replace(tzinfo=UTC)
    gardees = [
        ligne
        for ligne in _lignes(cassette)
        if datetime.fromisoformat(json.loads(ligne)[CHAMP_DATE]) >= limite
    ]
    if len(gardees) == len(_lignes(cassette)):
        return False
    if gardees:
        _reecrit(cassette, gardees)
    else:
        cassette.unlink()
    return True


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
        self._datee = False  # entrées anciennes datées avant le premier ajout
        self._entries: dict[str, tuple[str, ChatResponse]] = {}  # clé -> (version du modèle, réponse)
        self._conversations: dict[str, tuple[str, list[ChatResponse]]] = {}  # une entrée par conversation
        if cassette.exists():
            for ligne in cassette.read_text(encoding="utf-8").splitlines():
                if ligne.strip():
                    e = json.loads(ligne)
                    key, version = e.pop("key"), e.pop("version", "")
                    e.pop(CHAMP_DATE, None)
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
        """Ajoute une entrée datée ; l'appelant tient le verrou."""
        entry[CHAMP_DATE] = _maintenant()
        self._cassette.parent.mkdir(parents=True, exist_ok=True)
        if not self._datee:
            dater_cassette(self._cassette)
            self._datee = True
        with self._cassette.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _usable(self, version: str) -> bool:
        """En rejeu, toute réponse enregistrée sert. En auto, seulement si le modèle n'a pas changé, ce qu'on
        ne sait pas d'un chatbot `http:` (sa réponse est alors toujours redemandée)."""
        if self._mode == CacheMode.REPLAY:
            return True
        return (
            self._mode == CacheMode.AUTO
            and self._inner is not None
            and getattr(self._inner, "version_connue", True)
            and version == self._inner.version
        )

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
            self._ecrit(entry)
