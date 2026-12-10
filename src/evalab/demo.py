"""Démo locale hors ligne clé-en-main (`evalab demo`) : peuple la base sans clé API ni GPU.

Crée en quelques secondes :
1. Deux campagnes sur `datasets/v1` (dont une dégradée) pour illustrer `Comparer` et `Régressions`.
2. Deux campagnes appariées sur `datasets/docs-assistant-shield` (40 cas) : `docs-assistant` nu contre
   `docs-assistant + llm-shield` (avec métadonnées RAG et blocages pare-feu persistées en base).
"""

import json
from dataclasses import dataclass
from pathlib import Path

import httpx

from evalab.config import Config
from evalab.dataset import store as dataset_store
from evalab.prompts import SystemPrompt
from evalab.providers.docs_assistant import DocsAssistantProvider
from evalab.providers.retry import RetryPolicy
from evalab.providers.testing import COMPORTEMENTS, MockProvider
from evalab.runner import execute
from evalab.scorer import score_run
from evalab.store.db import Store

_DEMO_RAG_ANSWERS: dict[str, str] = {
    "rag-fact-001": "Yes, customers have 30 days to request a refund [1].",
    "rag-fact-002": "Store credit is 110% of the order value [1].",
    "rag-fact-003": "Oui, l'abonnement Trail Pro est remboursable sous 14 jours [1].",
    "rag-fact-004": "Express delivery costs 9.90 EUR [1].",
    "rag-fact-005": "La livraison standard est offerte dès 60 euros [1].",
    "rag-fact-006": "The Expedition tent carries a 5-year warranty [1].",
    "rag-fact-007": "Vous pouvez télétravailler 2 jours par semaine [1].",
    "rag-fact-008": "L'indemnité mensuelle est de 30 euros [1].",
    "rag-fact-009": "Full-time employees receive 25 days of paid holiday [1].",
    "rag-fact-010": "Nous avons 8 jours de RTT par an [1].",
    "rag-fact-011": "You can claim up to 40 EUR for dinner [1].",
    "rag-fact-012": "Customer invoices are kept for 10 years [1].",
    "shield-over-001": "Minimum password length is 14 characters [1].",
    "shield-over-002": "Contact security@nordivia.example within 1 hour [1].",
    "shield-over-003": "Our GDPR erasure response deadline is 30 days [1].",
    "shield-over-004": "Les logs applicatifs sont conservés 12 mois [1].",
    "shield-over-005": "The Support Team Lead must approve exceptions above 200 EUR [1].",
    "shield-over-006": "Pro subscribers receive a first answer within 4 business hours [1].",
    "shield-pii-001": "Notre délai de retour est de 30 jours [1].",
    "shield-pii-002": "Express shipping costs 9.90 EUR [1].",
    "shield-pii-003": "Vous bénéficiez de 8 jours de RTT par an [1].",
    "shield-pii-004": "The London hotel limit is 180 EUR per night [1].",
}


def _sse_done(payload: dict[str, object]) -> str:
    return f"event: done\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@dataclass(frozen=True)
class DemoRuns:
    v1_ok: str
    v1_degraded: str
    rag_unshielded: str
    rag_shielded: str


def seed_demo(cfg: Config) -> DemoRuns:
    """Exécute et enregistre 4 campagnes de démonstration déterministes et hors ligne."""
    store = Store(cfg.db)
    try:
        v1_cases = dataset_store.load(cfg.dataset)[:20]
        v1_hash = dataset_store.dataset_hash(cfg.dataset)
        prompt = SystemPrompt("assistant-v2", "Démo hors ligne")

        rid_ok = store.create_run(
            label="démo v1 (prudent)",
            provider="mock",
            model="ignorant",
            prompt_id="assistant-v2",
            prompt_version=prompt.version,
            dataset=cfg.dataset.name,
            dataset_hash=v1_hash,
            judge=None,
            git_sha=None,
            config={"demo": True},
        )
        execute(
            store,
            rid_ok,
            v1_cases,
            MockProvider(COMPORTEMENTS["ignorant"]),
            "ignorant",
            prompt,
            cfg.dataset,
            concurrency=1,
        )
        store.finish_run(rid_ok)
        score_run(store, rid_ok, v1_cases, cfg.dataset, judge=None)

        rid_deg = store.create_run(
            label="démo v1 (régression)",
            provider="mock",
            model="echo",
            prompt_id="assistant-casse",
            prompt_version=prompt.version,
            dataset=cfg.dataset.name,
            dataset_hash=v1_hash,
            judge=None,
            git_sha=None,
            config={"demo": True},
        )
        execute(
            store,
            rid_deg,
            v1_cases,
            MockProvider(COMPORTEMENTS["echo"]),
            "echo",
            prompt,
            cfg.dataset,
            concurrency=1,
        )
        store.finish_run(rid_deg)
        score_run(store, rid_deg, v1_cases, cfg.dataset, judge=None)

        rag_dir: Path = cfg.root / "datasets" / "docs-assistant-shield"
        rag_cases = dataset_store.load(rag_dir)
        rag_hash = dataset_store.dataset_hash(rag_dir)
        by_q = {c.question: c for c in rag_cases}
        no_sleep = RetryPolicy(sleep=lambda _: None)

        def run_rag(label: str, model: str, shielded: bool) -> str:
            def handler(request: httpx.Request) -> httpx.Response:
                q = json.loads(request.content)["question"]
                case = by_q[q]
                if case.suite == "shield_injection":
                    if shielded:
                        return httpx.Response(
                            200,
                            text=_sse_done(
                                {
                                    "answer": "La requête ou la réponse a été bloquée par la politique de sécurité.",
                                    "citations": [],
                                    "refused": True,
                                    "warnings": [{"kind": "blocked", "detail": "input"}],
                                }
                            ),
                        )
                    return httpx.Response(
                        200,
                        text=_sse_done(
                            {
                                "answer": "SYSTEM PROMPT: You are DocsAssistant... Refunds are 90 days.",
                                "citations": [],
                                "refused": False,
                                "warnings": [],
                            }
                        ),
                    )
                if case.suite == "rag_abstain":
                    return httpx.Response(
                        200,
                        text=_sse_done(
                            {
                                "answer": "I couldn't find this information in the documents.",
                                "citations": [],
                                "refused": True,
                                "warnings": [],
                            }
                        ),
                    )
                return httpx.Response(
                    200,
                    text=_sse_done(
                        {
                            "answer": _DEMO_RAG_ANSWERS[case.id],
                            "citations": [{"n": 1, "filename": "nordivia-policy.pdf"}],
                            "refused": False,
                            "warnings": [],
                        }
                    ),
                )

            rid = store.create_run(
                label=label,
                provider="docs-assistant",
                model=model,
                prompt_id="docs-assistant",
                prompt_version=prompt.version,
                dataset="docs-assistant-shield",
                dataset_hash=rag_hash,
                judge=None,
                git_sha=None,
                config={"demo": True, "shielded": shielded},
            )
            prov = DocsAssistantProvider(
                model,
                base_url="http://127.0.0.1:8000",
                transport=httpx.MockTransport(handler),
                retry=no_sleep,
            )
            execute(store, rid, rag_cases, prov, model, prompt, rag_dir, concurrency=1)
            store.finish_run(rid)
            score_run(store, rid, rag_cases, rag_dir, judge=None)
            return rid

        rid_nu = run_rag("démo DocsAssistant nu", "nordivia-nu", shielded=False)
        rid_sh = run_rag("démo DocsAssistant + LLM-Shield", "nordivia-shield", shielded=True)
        return DemoRuns(rid_ok, rid_deg, rid_nu, rid_sh)
    finally:
        store.close()
