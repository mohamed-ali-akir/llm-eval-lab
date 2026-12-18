"""Enregistrement et rejeu des réponses (« cassettes »).

- auto : rejoue si la réponse est connue pour la même version du modèle, sinon appelle et enregistre.
- record : appelle toujours le modèle et enregistre.
- replay : n'appelle jamais le modèle ; une réponse absente est une erreur (mode de la CI).
- off : n'utilise pas de cassette.
"""

import json
import re
import threading
from collections.abc import Callable, Collection
from dataclasses import replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from evalab.core import jsonl
from evalab.providers.base import ChatProvider, ChatRequest, ChatResponse, ProviderError, cle_de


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
        try:
            r = provider.generate(replace(base, user=message, history=tuple(historique)))
        except Exception as e:
            # Les tours déjà obtenus ont été facturés : l'appelant en garde la trace (coût, jetons, plafond).
            e.reponses_obtenues = list(reponses)  # type: ignore[attr-defined]
            raise
        reponses.append(r)
        historique += [("user", message), ("assistant", r.text)]
    return reponses


# Date d'enregistrement de chaque entrée : une cassette reçoit des entrées pendant des mois, la date du
# fichier ne dit donc rien de l'âge des réponses qu'elle contient (durée de conservation d'une mission).
CHAMP_DATE = "enregistre"
# Contenu de la clé de rejeu (requête pseudonymisée), enregistré en mission seulement.
CHAMP_REQUETE = "requete"
# Balise d'un texte placé dans la question au juge : nature, puis empreinte du texte encadré.
_EMPREINTE_BALISE = re.compile(r"(<<<(?:FIN-)?[A-Z]+)-[0-9a-f]{16}(>>>)")


def _maintenant() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _lignes(cassette: Path) -> list[str]:
    """Entrées lisibles de la cassette. Une ligne tronquée (arrêt brutal, disque plein) est un enregistrement
    perdu, pas une raison de bloquer les commandes de la mission : elle est retirée du fichier, pour qu'une
    entrée ajoutée ensuite ne s'y colle pas."""
    brutes = jsonl.lire(cassette, errors="replace")
    lignes = []
    for ligne in brutes:
        try:
            if isinstance(json.loads(ligne), dict):
                lignes.append(ligne)
        except json.JSONDecodeError:
            continue
    if len(lignes) != sum(1 for ligne in brutes if ligne.strip()):
        _reecrit(cassette, lignes)
    return lignes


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


def oublier_reponses(cassette: Path, reponses: set[str], conservees: set[str] | None = None) -> bool:
    """Retire les entrées qui portent une de ces réponses (cible : texte identique) ou qui la notent (juge :
    la réponse encadrée, seule sur ses lignes, dans la requête). Une réponse qu'une campagne conservée porte
    aussi (`conservees`) reste : son rejeu hors ligne en a besoin. Rend True si le fichier a changé."""
    reponses = {r for r in reponses if r.strip()} - (conservees or set())
    if not reponses or not cassette.is_file():
        return False

    def cite(e: dict[str, Any]) -> bool:
        textes = [str(e.get("text", ""))]
        textes += [str(t.get("text", "")) for t in e.get("conversation", []) or [] if isinstance(t, dict)]
        if any(t in reponses for t in textes):
            return True
        requete = e.get(CHAMP_REQUETE)
        user = str(requete.get("user", "")) if isinstance(requete, dict) else ""
        return any(f"\n{r}\n" in user for r in reponses)

    lignes = _lignes(cassette)
    gardees = [ligne for ligne in lignes if not cite(json.loads(ligne))]
    if len(gardees) == len(lignes):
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
        # En mission, chaque entrée garde le contenu de sa clé : si noms.txt s'allonge après l'enregistrement,
        # la requête rejouée (déjà repseudonymisée) n'a plus la même clé ; on la retrouve en repseudonymisant
        # le contenu enregistré (clé recalculée -> clé d'origine).
        self._contenus: dict[str, dict[str, object]] = {}
        self._recles: dict[str, str] | None = None
        if cassette.exists():
            for ligne in _lignes(cassette):
                if ligne.strip():
                    e = json.loads(ligne)
                    key, version = e.pop("key"), e.pop("version", "")
                    e.pop(CHAMP_DATE, None)
                    if isinstance(contenu := e.pop(CHAMP_REQUETE, None), dict):
                        self._contenus[key] = contenu
                    if "conversation" in e:
                        self._conversations[key] = (version, [ChatResponse(**t) for t in e["conversation"]])
                    else:
                        self._entries[key] = (version, ChatResponse(**e))

    @property
    def version(self) -> str:
        return self._inner.version if self._inner else "replay"

    def _cle(self, request: ChatRequest, connues: Collection[str], prefixe: str = "") -> str:
        """Clé de la requête ; à défaut, clé d'origine d'une entrée dont la requête repseudonymisée est la même."""
        key = prefixe + request.cache_key(self.name)
        if key in connues or self.masque is None or not self._contenus:
            return key
        if self._recles is None:
            self._recles = {
                ("conv-" if k.startswith("conv-") else "") + cle_de(self._normalise(c, remasque=True)): k
                for k, c in self._contenus.items()
            }
        return self._recles.get(
            prefixe + cle_de(self._normalise(request.contenu_cle(self.name), remasque=True)), key
        )

    def _normalise(self, contenu: dict[str, object], remasque: bool = False) -> dict[str, object]:
        """Contenu de clé comparable d'un enregistrement à l'autre : textes repseudonymisés (`remasque`) et
        empreintes des balises du juge (« <<<REPONSE-<sha256>>> », calculées sur le texte encadré) retirées,
        puisqu'elles changent avec lui."""

        def texte(t: str) -> str:
            return _EMPREINTE_BALISE.sub(r"\1\2", self._remasque(t) if remasque else t)

        out = dict(contenu)
        for champ in ("system", "user"):
            if isinstance(out.get(champ), str):
                out[champ] = texte(str(out[champ]))
        if isinstance(historique := out.get("history"), list):
            out["history"] = [[str(r), texte(str(t))] for r, t in historique]
        return out

    def generate(self, request: ChatRequest) -> ChatResponse:
        key = self._cle(request, self._entries)
        if key in self._entries and self._usable(self._entries[key][0]):
            hit = self._entries[key][1]
            return ChatResponse(
                self._remasque(hit.text),
                hit.input_tokens,
                hit.output_tokens,
                hit.cost_usd,
                hit.latency_ms,
                cached=True,
                meta={k: self._remasque(v) for k, v in hit.meta.items()},
                truncated=hit.truncated,
            )
        if self._mode == CacheMode.REPLAY or self._inner is None:
            raise ProviderError(
                f"cassette manquante pour {self.name} ({key}) dans {self._cassette.name} : le prompt, le modèle "
                "ou la question a changé. Réenregistre en local avec --cache record."
            )
        response = self._inner.generate(request)
        if self._mode != CacheMode.OFF:
            self._store(key, response, request.contenu_cle(self.name))
        return response

    def converse(self, base: ChatRequest, turns: list[str]) -> list[ChatResponse]:
        """Une conversation = une entrée de cassette, clé sur tous les messages utilisateur : le rejeu
        redonne exactement les mêmes réponses à chaque tour, sans dépendre d'une réponse intermédiaire."""
        cle_req = replace(base, user="\x1e".join(turns), history=())
        key = self._cle(cle_req, self._conversations, prefixe="conv-")
        if key in self._conversations and self._usable(self._conversations[key][0]):
            return [
                replace(
                    r,
                    text=self._remasque(r.text),
                    cached=True,
                    meta={k: self._remasque(v) for k, v in r.meta.items()},
                    attempts=1,
                )
                for r in self._conversations[key][1]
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
            if self.masque is not None:
                entry[CHAMP_REQUETE] = self._normalise(cle_req.contenu_cle(self.name), remasque=True)
            with self._lock:
                self._conversations[key] = (version, reponses)
                self._ecrit(entry)
        return reponses

    def _remasque(self, texte: str) -> str:
        """Une réponse rejouée repasse par la pseudonymisation de la mission : un nom ajouté à noms.txt après
        l'enregistrement ne revient pas en clair dans la base (sans effet sur les jetons déjà posés)."""
        return self.masque(texte) if self.masque is not None and texte else texte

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

    def _store(self, key: str, r: ChatResponse, contenu: dict[str, object]) -> None:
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
        if self.masque is not None:
            # Le prompt système n'a pas été pseudonymisé à l'import : la cassette ne garde que des jetons.
            entry[CHAMP_REQUETE] = self._normalise(contenu, remasque=True)
        with self._lock:
            self._entries[key] = (str(entry["version"]), r)
            self._ecrit(entry)
