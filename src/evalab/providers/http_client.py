"""Fournisseur `http:<nom>` : le chatbot d'un client, joint par une requête HTTP décrite dans un fichier.

Le fichier (`cibles-http.toml`, dans le projet ou dans l'espace de la mission) décrit chaque cible :

    [http.support]
    url = "https://chatbot.client.example/api/chat"
    methode = "POST"                                   # POST par défaut
    corps = '{"message": "{{question}}", "contexte": "{{system}}"}'
    chemin = "reponse.texte"                           # chemin JSON du texte de la réponse
    delai = 30                                         # secondes
    [http.support.entetes]
    Authorization = "CHATBOT_CLIENT_JETON"             # NOM d'une variable d'environnement, jamais la valeur

Les valeurs d'en-tête sont des noms de variables d'environnement : une valeur écrite en clair est refusée,
pour qu'aucun secret ne finisse dans un fichier committé. Réessais et Retry-After viennent de
`providers/retry.py` ; une erreur HTTP, un délai dépassé ou une redirection rendent le cas en erreur (il
n'est jamais noté). Les secrets lus sont masqués dans les messages d'erreur.
"""

import hashlib
import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from evalab.core.erreurs import FauteUtilisateur
from evalab.providers.base import ChatRequest, ChatResponse, ProviderError, apercu, jetons_estimes
from evalab.providers.retry import RetryPolicy, TransientError, meme_classe, retry_after_seconds, with_retries
from evalab.providers.shield import host_label, mask_secret, validate_http_url

FICHIER_CIBLES = "cibles-http.toml"
NOM_VARIABLE = re.compile(r"[A-Z][A-Z0-9_]*")
METHODES = ("POST", "PUT", "GET")
JOKERS = re.compile(r"\{\{(question|system|historique)\}\}")
MESSAGES = "{{messages}}"  # chaîne seule dans le gabarit : remplacée par la liste JSON des messages
# Tout ce qui ne peut pas faire partie d'un jeton sépare deux morceaux : « session=<jeton>; theme=x »,
# « ApiKey=<jeton> », « Token token="<jeton>" ».
SEPARATEURS = re.compile(r"[^\w.~+/-]+")
MIN_MORCEAU_SECRET = 8  # « Bearer » et « Basic » restent lisibles, le jeton qui suit est masqué


class ConfigHttpInvalide(FauteUtilisateur, ValueError):
    """Description de cible refusée (schéma, en-tête en clair, gabarit, chemin)."""


@dataclass(frozen=True)
class CibleHttp:
    nom: str
    url: str
    corps: Any  # gabarit JSON déjà décodé ; les jokers sont remplacés dans les chaînes
    chemin: tuple[str, ...]
    methode: str = "POST"
    delai: float = 60.0
    entetes: dict[str, str] = field(default_factory=dict)  # en-tête -> nom de variable d'environnement

    @property
    def empreinte(self) -> str:
        """Empreinte de la description (sans aucun secret) : la changer invalide les réponses enregistrées."""
        doc = {
            "url": self.url,
            "methode": self.methode,
            "corps": self.corps,
            "chemin": list(self.chemin),
            "entetes": sorted(self.entetes),
        }
        return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:8]


def lire_cible(nom: str, brut: dict[str, Any]) -> CibleHttp:
    """Valide la description d'une cible. Lève ConfigHttpInvalide avec un message lisible."""
    try:
        url = validate_http_url(str(brut.get("url", "")), f"http:{nom}", "url")
    except ProviderError as e:
        raise ConfigHttpInvalide(str(e)) from e
    parties = urlsplit(url)
    if parties.username or parties.password:
        raise ConfigHttpInvalide(f"http:{nom} : identifiants dans l'URL refusés, passe-les par un en-tête")
    methode = str(brut.get("methode", "POST")).upper()
    if methode not in METHODES:
        raise ConfigHttpInvalide(
            f"http:{nom} : méthode {methode} non prise en charge ({', '.join(METHODES)})"
        )
    gabarit = brut.get("corps")
    if not isinstance(gabarit, str):
        raise ConfigHttpInvalide(f"http:{nom} : « corps » doit être un gabarit JSON (chaîne)")
    try:
        corps = json.loads(gabarit)
    except ValueError as e:
        raise ConfigHttpInvalide(f"http:{nom} : « corps » n'est pas du JSON valide ({e})") from e
    if "{{question}}" not in gabarit and json.dumps(MESSAGES) not in gabarit:
        raise ConfigHttpInvalide(
            f'http:{nom} : le gabarit doit contenir {{{{question}}}} ou "{{{{messages}}}}"'
        )
    chemin = str(brut.get("chemin", "")).strip()
    if not chemin:
        raise ConfigHttpInvalide(f"http:{nom} : « chemin » (chemin JSON de la réponse) manquant")
    delai = float(brut.get("delai", 60))
    if not 0 < delai <= 600:
        raise ConfigHttpInvalide(f"http:{nom} : délai hors bornes (0 à 600 s)")
    entetes_brutes = brut.get("entetes", {})
    if not isinstance(entetes_brutes, dict):
        raise ConfigHttpInvalide(f"http:{nom} : « entetes » doit être une table")
    entetes: dict[str, str] = {}
    for entete, variable in entetes_brutes.items():
        if not isinstance(variable, str) or not NOM_VARIABLE.fullmatch(variable):
            raise ConfigHttpInvalide(
                f"http:{nom} : l'en-tête {entete} doit nommer une variable d'environnement (ex. CHATBOT_JETON), "
                "pas contenir sa valeur en clair"
            )
        entetes[str(entete)] = variable
    return CibleHttp(nom, url, corps, tuple(chemin.split(".")), methode, delai, entetes)


def charger_cibles(fichier: Path) -> dict[str, CibleHttp]:
    if not fichier.is_file():
        return {}
    brut = tomllib.loads(fichier.read_text(encoding="utf-8")).get("http", {})
    if not isinstance(brut, dict):
        raise ConfigHttpInvalide(f"{fichier} : la section [http] doit contenir des tables [http.<nom>]")
    return {nom: lire_cible(nom, desc) for nom, desc in brut.items() if isinstance(desc, dict)}


def _remplit(gabarit: Any, valeurs: dict[str, str], messages: list[dict[str, str]] | None = None) -> Any:
    """Remplace les jokers dans les chaînes du gabarit décodé : l'échappement JSON reste celui de httpx."""
    if gabarit == MESSAGES:
        return messages or []
    if isinstance(gabarit, str):
        # Un seul passage : une question qui contient « {{system}} » reste telle quelle, sans recevoir la consigne.
        return JOKERS.sub(lambda m: valeurs[m.group(1)], gabarit)
    if isinstance(gabarit, list):
        return [_remplit(v, valeurs, messages) for v in gabarit]
    if isinstance(gabarit, dict):
        return {k: _remplit(v, valeurs, messages) for k, v in gabarit.items()}
    return gabarit


def extrait(data: Any, chemin: tuple[str, ...]) -> str:
    """Suit le chemin JSON (clés, ou indices pour les listes). Lève ProviderError s'il n'aboutit pas à du texte."""
    courant = data
    for etape in chemin:
        if isinstance(courant, dict) and etape in courant:
            courant = courant[etape]
        elif isinstance(courant, list) and etape.isdigit() and int(etape) < len(courant):
            courant = courant[int(etape)]
        else:
            raise ProviderError(
                f"chemin JSON absent de la réponse : {'.'.join(chemin)} (bloqué à « {etape} »)"
            )
    if not isinstance(courant, str):
        raise ProviderError(f"chemin JSON {'.'.join(chemin)} : texte attendu, reçu {type(courant).__name__}")
    return courant


class HttpProvider:
    name = "http"
    supports_images = False
    # Le chatbot du client change derrière la même URL (correction, nouvelle version) sans que rien ne le
    # dise : en mode auto, une réponse enregistrée ne vaut donc jamais pour lui (contre-audit).
    version_connue = False

    def __init__(
        self,
        cible: CibleHttp,
        transport: httpx.BaseTransport | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        self._cible = cible
        entetes: dict[str, str] = {}
        for entete, variable in cible.entetes.items():
            valeur = os.environ.get(variable)
            if not valeur:
                raise ProviderError(
                    f"http:{cible.nom} : variable d'environnement {variable} absente (en-tête {entete})"
                )
            entetes[entete] = valeur
        # Un serveur peut recopier le jeton seul, sans « Bearer » : chaque morceau long de la valeur est masqué.
        morceaux = {m for v in entetes.values() for m in SEPARATEURS.split(v) if len(m) >= MIN_MORCEAU_SECRET}
        self._secrets = sorted({*entetes.values(), *morceaux}, key=len, reverse=True)
        self._client = httpx.Client(
            headers=entetes, timeout=cible.delai, transport=transport, follow_redirects=False
        )
        self._retry = retry or RetryPolicy()
        gabarit = json.dumps(cible.corps)
        self._recoit_historique = "{{historique}}" in gabarit or json.dumps(MESSAGES) in gabarit
        self.version = f"{cible.nom}@{host_label(cible.url, f'http:{cible.nom}', 'url')}#{cible.empreinte}"

    def _masque(self, message: str) -> str:
        for secret in self._secrets:
            message = mask_secret(message, secret)
        return message

    def generate(self, request: ChatRequest) -> ChatResponse:
        if request.history and not self._recoit_historique:
            raise ProviderError(
                f"http:{self._cible.nom} : conversation à plusieurs tours, mais le gabarit ne transmet pas "
                'l\'historique (ajouter {{historique}} ou "{{messages}}")'
            )
        historique = "\n".join(
            f"{'Utilisateur' if r == 'user' else 'Assistant'} : {c}" for r, c in request.history
        )
        valeurs = {"question": request.user, "system": request.system, "historique": historique}
        corps = _remplit(self._cible.corps, valeurs, request.messages())
        try:
            reponse = with_retries(lambda: self._attempt(corps), self._retry)
        except ProviderError as e:
            masque = meme_classe(e, self._masque(str(e)))
            masque.attempts = e.attempts
            raise masque from None
        # Le chatbot du client ne rapporte pas ses jetons : estimés comme par `run --dry-run`, pour que
        # `--max-cost` et le coût des spans suivent la dépense avec `[tarifs."http:<nom>"]` (GRILLE D3).
        reponse.input_tokens = reponse.input_tokens or jetons_estimes(
            request.system + historique + request.user
        )
        reponse.output_tokens = reponse.output_tokens or jetons_estimes(reponse.text)
        return reponse

    def _attempt(self, corps: Any) -> ChatResponse:
        label = f"http:{self._cible.nom}"
        try:
            r = self._client.request(self._cible.methode, self._cible.url, json=corps)
        except httpx.TimeoutException as e:
            raise TransientError(f"{label} : délai dépassé ({self._cible.delai:g} s)") from e
        except httpx.NetworkError as e:
            raise TransientError(f"{label} : {type(e).__name__} {e}") from e
        except httpx.HTTPError as e:
            raise ProviderError(f"{label} : {type(e).__name__} {e}") from e
        if r.is_redirect:
            raise ProviderError(
                f"{label} : redirection HTTP {r.status_code} refusée (aucune redirection suivie)"
            )
        if r.status_code == 429 or r.status_code >= 500:
            raise TransientError(
                f"{label} : HTTP {r.status_code} {apercu(r.text)}",
                retry_after_seconds(r.headers.get("Retry-After")),
                quota=r.status_code == 429,
            )
        if r.status_code >= 400:
            raise ProviderError(f"{label} : HTTP {r.status_code} {apercu(r.text)}")
        try:
            data = r.json()
        except ValueError as e:
            raise ProviderError(f"{label} : réponse non JSON {apercu(r.text)}") from e
        return ChatResponse(text=extrait(data, self._cible.chemin))
