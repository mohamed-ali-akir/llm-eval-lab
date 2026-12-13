"""Politique de réessai commune à tous les fournisseurs.

Une tentative qui échoue pour une raison passagère (délai dépassé, connexion refusée, 429, 5xx) lève
TransientError et sera rejouée ; toute autre ProviderError est définitive. La latence rendue est celle de la
dernière tentative seule, sans les attentes.
"""

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter
from typing import Any

import httpx

from evalab.providers.base import ChatResponse, ProviderError, apercu

RETRY_AFTER_MAX = 60.0


class TransientError(ProviderError):
    """Échec passager : la tentative peut être rejouée. `retry_after` : attente demandée par le serveur ;
    `quota` : le serveur refuse pour dépassement de quota ou de débit (HTTP 429)."""

    def __init__(self, message: str, retry_after: float | None = None, quota: bool = False) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.quota = quota


class QuotaEpuise(ProviderError):
    """Le serveur refuse encore pour quota (429) après tous les réessais : continuer la campagne ne ferait
    qu'accumuler des cas en erreur. L'exécuteur arrête la campagne et la commande rend le code 3."""


@dataclass(frozen=True)
class RetryPolicy:
    retries: int = 2
    base_delay: float = 1.0
    max_delay: float = 8.0
    sleep: Callable[[float], None] = time.sleep

    def delay(self, index: int, retry_after: float | None) -> float:
        """Attente avant la tentative index + 2 : Retry-After s'il est donné, sinon exponentielle bornée."""
        if retry_after is not None:
            return retry_after
        return min(self.base_delay * 2.0**index, self.max_delay)


def with_retries(call: Callable[[], ChatResponse], policy: RetryPolicy) -> ChatResponse:
    """Lance `call` jusqu'à 1 + policy.retries fois. Renseigne `attempts` et la latence de la dernière tentative.

    En cas d'échec, l'exception porte `attempts` (nombre de tentatives faites)."""
    for index in range(policy.retries + 1):
        t0 = perf_counter()
        try:
            response = call()
        except TransientError as e:
            if index == policy.retries:
                if e.quota:
                    epuise = QuotaEpuise(f"quota épuisé après {index + 1} tentatives : {e}")
                    epuise.attempts = index + 1
                    raise epuise from e
                e.attempts = index + 1
                raise
            policy.sleep(policy.delay(index, e.retry_after))
            continue
        except ProviderError as e:
            e.attempts = index + 1
            raise
        response.latency_ms = (perf_counter() - t0) * 1000
        response.attempts = index + 1
        return response
    raise ProviderError("tentatives épuisées")  # pragma: no cover, la boucle rend ou lève toujours


def meme_classe(erreur: ProviderError, message: str) -> ProviderError:
    """Erreur de remplacement au message nettoyé (secret masqué, données pseudonymisées) : un quota épuisé
    reste un QuotaEpuise, sinon l'arrêt en code 3 disparaîtrait derrière un simple cas en erreur."""
    return QuotaEpuise(message) if isinstance(erreur, QuotaEpuise) else ProviderError(message)


def retry_after_seconds(valeur: str | None) -> float | None:
    """Attente demandée par l'en-tête Retry-After, en secondes, plafonnée à RETRY_AFTER_MAX.

    Rend None si l'en-tête manque ou n'est pas un nombre de secondes (la forme date HTTP n'est pas suivie).
    """
    if valeur is None:
        return None
    try:
        secondes = float(valeur)
    except ValueError:
        return None
    if math.isnan(secondes) or secondes < 0:
        return None
    return min(secondes, RETRY_AFTER_MAX)


def post_json(client: httpx.Client, path: str, body: dict[str, Any], label: str) -> dict[str, Any]:
    """Une tentative de POST JSON. Classe l'échec : passager (TransientError) ou définitif (ProviderError)."""
    try:
        r = client.post(path, json=body)
    except (httpx.TimeoutException, httpx.NetworkError) as e:
        raise TransientError(f"{label} : {type(e).__name__} {e}") from e
    except httpx.HTTPError as e:
        raise ProviderError(f"{label} : {type(e).__name__} {e}") from e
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
    if not isinstance(data, dict):
        raise ProviderError(f"{label} : réponse JSON inattendue {apercu(r.text)}")
    return data
