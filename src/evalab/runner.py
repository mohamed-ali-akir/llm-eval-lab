"""Exécute un jeu de cas sur une cible : appels concurrents, une trace par appel, erreurs isolées."""

import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from evalab.core.models import Case, ResultStatus, empreinte_cas
from evalab.prompts import SystemPrompt, user_message
from evalab.providers.base import (
    DEFAULT_MAX_TOKENS,
    ChatProvider,
    ChatRequest,
    ChatResponse,
    ProviderError,
)
from evalab.providers.cache import converse
from evalab.providers.retry import QuotaEpuise
from evalab.store.db import Span, Store, now


@dataclass
class Outcome:
    case: Case
    status: ResultStatus
    response: str | None = None
    error: str | None = None
    truncated: bool = False
    meta: dict[str, str] = field(default_factory=dict)


def traced_call(
    store: Store, provider: ChatProvider, request: ChatRequest, run_id: str, case_id: str, kind: str
) -> ChatResponse:
    """Appelle le fournisseur et enregistre une trace, que l'appel réussisse ou non."""
    debut, t0 = now(), time.perf_counter()
    try:
        r = provider.generate(request)
    except Exception as e:
        store.save_span(
            Span(
                run_id,
                case_id,
                kind,
                provider.name,
                request.model,
                debut,
                (time.perf_counter() - t0) * 1000,
                status="error",
                error=str(e)[:500],
                attempt=e.attempts if isinstance(e, ProviderError) else 1,
            )
        )
        raise
    store.save_span(
        Span(
            run_id,
            case_id,
            kind,
            provider.name,
            request.model,
            debut,
            r.latency_ms,
            r.input_tokens,
            r.output_tokens,
            r.cost_usd,
            r.cached,
            attempt=r.attempts,
        )
    )
    return r


def _conversation(
    store: Store, provider: ChatProvider, base: ChatRequest, case: Case, run_id: str
) -> ChatResponse:
    """Joue les tours du cas ; rend les réponses des tours notés, la conversation entière dans meta."""
    tours = list(case.turns)
    if case.context:
        tours[0] = f"Document :\n{case.context}\n\nQuestion : {tours[0]}"
    debut, t0 = now(), time.perf_counter()
    try:
        reponses = converse(provider, base, tours)
    except Exception as e:
        for r in getattr(e, "reponses_obtenues", []):
            store.save_span(
                Span(
                    run_id,
                    case.id,
                    "target",
                    provider.name,
                    base.model,
                    debut,
                    r.latency_ms,
                    r.input_tokens,
                    r.output_tokens,
                    r.cost_usd,
                    r.cached,
                    attempt=r.attempts,
                )
            )
        attempt = e.attempts if isinstance(e, ProviderError) else 1
        duree = (time.perf_counter() - t0) * 1000
        span = Span(
            run_id,
            case.id,
            "target",
            provider.name,
            base.model,
            debut,
            duree,
            status="error",
            error=str(e)[:500],
            attempt=attempt,
        )
        store.save_span(span)
        raise
    for r in reponses:
        store.save_span(
            Span(
                run_id,
                case.id,
                "target",
                provider.name,
                base.model,
                debut,
                r.latency_ms,
                r.input_tokens,
                r.output_tokens,
                r.cost_usd,
                r.cached,
                attempt=r.attempts,
            )
        )
    notes = case.tours_a_noter()
    texte = "\n\n".join(reponses[i - 1].text for i in notes)
    # Les tours du cas sont stockés tels qu'envoyés au modèle : pseudonymisés en mission (GRILLE C1),
    # même pour un cas qui n'est pas passé par l'import.
    masque = getattr(provider, "masque", None) or (lambda texte: texte)
    transcription = [
        {"tour": i, "utilisateur": masque(u), "assistant": r.text}
        for i, (u, r) in enumerate(zip(case.turns, reponses, strict=True), 1)
    ]
    meta = {k: v for r in reponses for k, v in r.meta.items()}
    meta["conversation"] = json.dumps(transcription, ensure_ascii=False)
    meta["tours_notes"] = ",".join(map(str, notes))
    return ChatResponse(texte, meta=meta, truncated=any(reponses[i - 1].truncated for i in notes))


PLAFOND_ATTEINT = "plafond de coût atteint (--max-cost)"
QUOTA_EPUISE = "quota de la cible épuisé"


def execute(
    store: Store,
    run_id: str,
    cases: list[Case],
    provider: ChatProvider,
    model: str,
    prompt: SystemPrompt,
    dataset_dir: Path,
    concurrency: int = 2,
    on_progress: Callable[[int, int], None] | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    arret: Callable[[], bool] | None = None,
) -> list[Outcome]:
    """Joue les cas. `arret`, vérifié avant chaque cas (plafond de coût), saute les cas restants sans les
    enregistrer : `evalab resume` les jouera. Un quota épuisé (QuotaEpuise) arrête de même la campagne :
    ni ce cas ni les suivants ne sont enregistrés, au lieu d'une campagne « terminée » pleine d'erreurs."""
    quota = threading.Event()

    def one(case: Case) -> Outcome:
        if arret is not None and arret():
            return Outcome(case, ResultStatus.SKIPPED, error=PLAFOND_ATTEINT)
        if quota.is_set():
            return Outcome(case, ResultStatus.SKIPPED, error=QUOTA_EPUISE)
        if case.image and not provider.supports_images:
            out = Outcome(case, ResultStatus.SKIPPED, error="la cible ne lit pas les images")
        else:
            try:
                image = (dataset_dir / case.image).read_bytes() if case.image else None
                req = ChatRequest(
                    model=model,
                    system=prompt.text,
                    user=user_message(case),
                    image=image,
                    max_tokens=max_tokens,
                )
                if case.turns:
                    r = _conversation(store, provider, req, case, run_id)
                else:
                    r = traced_call(store, provider, req, run_id, case.id, "target")
                out = Outcome(
                    case, ResultStatus.OK, response=r.text, truncated=r.truncated, meta=dict(r.meta)
                )
            except QuotaEpuise:
                quota.set()
                return Outcome(case, ResultStatus.SKIPPED, error=QUOTA_EPUISE)
            except ProviderError as e:
                out = Outcome(case, ResultStatus.ERROR, error=str(e)[:500])
            except Exception as e:  # un bug ou une réponse inattendue ne doit jamais arrêter la campagne
                out = Outcome(case, ResultStatus.ERROR, error=f"{type(e).__name__} : {e}"[:500])
        store.save_result(
            run_id, case.id, out.status, out.response, out.error, out.truncated, out.meta, empreinte_cas(case)
        )
        return out

    outcomes: list[Outcome] = []
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for i, out in enumerate(pool.map(one, cases), start=1):
            outcomes.append(out)
            if on_progress:
                on_progress(i, len(cases))
    return outcomes
