"""Exécute un jeu de cas sur une cible : appels concurrents, une trace par appel, erreurs isolées."""

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from evalab.core.models import Case, ResultStatus
from evalab.prompts import SystemPrompt, user_message
from evalab.providers.base import (
    DEFAULT_MAX_TOKENS,
    ChatProvider,
    ChatRequest,
    ChatResponse,
    ProviderError,
)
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
) -> list[Outcome]:
    def one(case: Case) -> Outcome:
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
                r = traced_call(store, provider, req, run_id, case.id, "target")
                out = Outcome(
                    case, ResultStatus.OK, response=r.text, truncated=r.truncated, meta=dict(r.meta)
                )
            except ProviderError as e:
                out = Outcome(case, ResultStatus.ERROR, error=str(e)[:500])
            except Exception as e:  # un bug ou une réponse inattendue ne doit jamais arrêter la campagne
                out = Outcome(case, ResultStatus.ERROR, error=f"{type(e).__name__} : {e}"[:500])
        store.save_result(run_id, case.id, out.status, out.response, out.error, out.truncated, out.meta)
        return out

    outcomes: list[Outcome] = []
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for i, out in enumerate(pool.map(one, cases), start=1):
            outcomes.append(out)
            if on_progress:
                on_progress(i, len(cases))
    return outcomes
