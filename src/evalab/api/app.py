"""API HTTP du tableau de bord. Lecture des campagnes, relecture humaine, étalonnage, observabilité."""

import hmac
import json
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from evalab.config import Config
from evalab.core.models import Case, Metric, ResultStatus
from evalab.core.regression import compare, decide
from evalab.dataset import store as dataset_store
from evalab.regression import (
    GateConfig,
    GateSetupError,
    baseline_path,
    baseline_scores,
    load_baseline,
    run_scores,
)
from evalab.reporting import case_detail, case_rows, comparison_payload, run_summary, traces_summary
from evalab.review import pick_for_review
from evalab.scorer import load_rows
from evalab.store.db import Store


class ReviewIn(BaseModel):
    case_id: str = Field(max_length=100)
    response: str = Field(max_length=20_000)
    metric: Metric
    value: float = Field(ge=0, le=1)
    reviewer: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)
    sampling: Literal["", "random", "priority"] = ""  # origine dans la file, voir review.ReviewItem


# Hôtes acceptés par défaut : l'API n'écoute qu'en local, un autre Host trahit un rebinding DNS.
HOTES_PAR_DEFAUT = ("localhost", "127.0.0.1")


def allowed_hosts(cfg: Config) -> list[str]:
    """Hôtes autorisés : `[api] allowed_hosts` dans evalab.toml, sinon HOTES_PAR_DEFAUT."""
    hotes = cfg.raw.get("api", {}).get("allowed_hosts", HOTES_PAR_DEFAUT)
    return [str(h) for h in hotes]


VARIABLE_JETON = "EVALAB_API_TOKEN"
METHODES_ECRITURE = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def jeton_valide(entete: str | None, jeton: str) -> bool:
    """Compare « Bearer <jeton> » en temps constant : la durée ne révèle pas le préfixe juste."""
    return hmac.compare_digest((entete or "").encode(), f"Bearer {jeton}".encode())


def create_app(cfg: Config) -> FastAPI:
    app = FastAPI(title="llm-eval-lab", version="0.1.0")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts(cfg))
    jeton = os.environ.get(VARIABLE_JETON) or None

    if jeton:

        @app.middleware("http")
        async def exiger_jeton(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            """Sans `EVALAB_API_TOKEN`, rien ne change ; avec, toute écriture exige le jeton."""
            entete = request.headers.get("authorization")
            if request.method in METHODES_ECRITURE and not jeton_valide(entete, jeton):
                return JSONResponse(
                    {"detail": "jeton manquant ou invalide"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
            return await call_next(request)

    store = Store(cfg.db)
    cases: list[Case] = dataset_store.load(cfg.dataset)
    par_id = {c.id: c for c in cases}

    def run_id(ref: str) -> str:
        try:
            return store.resolve_run(ref)
        except KeyError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "schema": store.schema_version}

    @app.get("/api/runs")
    def runs(
        limit: Annotated[int, Query(ge=1, le=500)] = 50, offset: Annotated[int, Query(ge=0)] = 0
    ) -> list[dict[str, Any]]:
        lignes = store.query(
            "SELECT id FROM runs ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?", (limit, offset)
        )
        return [run_summary(store, r["id"], cases) for r in lignes]

    @app.get("/api/runs/{ref}")
    def run(ref: str) -> dict[str, Any]:
        return run_summary(store, run_id(ref), cases)

    @app.get("/api/runs/{ref}/cases")
    def run_cases(ref: str) -> list[dict[str, Any]]:
        return case_rows(store, run_id(ref), cases)

    @app.get("/api/runs/{ref}/cases/{case_id}")
    def run_case(ref: str, case_id: str) -> dict[str, Any]:
        if case_id not in par_id:
            raise HTTPException(404, f"cas inconnu : {case_id}")
        return case_detail(store, run_id(ref), par_id[case_id])

    @app.get("/api/runs/{ref}/traces")
    def run_traces(ref: str) -> list[dict[str, Any]]:
        return traces_summary(store, run_id(ref))

    @app.get("/api/observability")
    def observability() -> dict[str, Any]:
        recents = store.query(
            "SELECT s.started_at, s.kind, s.provider, s.model, s.latency_ms, s.status, s.cached, s.run_id, s.case_id"
            " FROM spans s ORDER BY s.started_at DESC LIMIT 200"
        )
        return {"groupes": traces_summary(store), "recents": recents}

    @app.get("/api/runs/{ref}/review-queue")
    def review_queue(ref: str, n: int = 10) -> list[dict[str, Any]]:
        rid = run_id(ref)
        reponses = {
            r["case_id"]: r["response"]
            for r in store.query(
                "SELECT case_id, response FROM results WHERE run_id=? AND status=?", (rid, ResultStatus.OK)
            )
        }
        deja = {(r["case_id"], r["response"]) for r in store.query("SELECT case_id, response FROM reviews")}
        judge = (store.run(rid) or {}).get("judge")
        items = pick_for_review(cases, reponses, load_rows(store, rid, cases), judge, deja, n)
        return [
            {
                "case": i.case.model_dump(),
                "response": i.response,
                "reason": i.reason,
                "priority": i.priority,
                "sampling": i.sampling,
            }
            for i in items
        ]

    @app.post("/api/reviews", status_code=201)
    def add_review(review: ReviewIn) -> dict[str, str]:
        if review.case_id not in par_id:
            raise HTTPException(404, f"cas inconnu : {review.case_id}")
        if review.metric not in par_id[review.case_id].metrics:
            raise HTTPException(422, f"la métrique {review.metric} ne s'applique pas à ce cas")
        if not store.query(
            "SELECT 1 FROM results WHERE case_id=? AND response=? LIMIT 1", (review.case_id, review.response)
        ):
            raise HTTPException(404, f"aucune réponse enregistrée avec ce texte pour le cas {review.case_id}")
        store.save_review(
            review.case_id,
            review.response,
            review.metric,
            review.value,
            review.reviewer,
            review.note,
            review.sampling,
        )
        return {"status": "ok"}

    @app.get("/api/reviews")
    def reviews() -> list[dict[str, Any]]:
        return store.query(
            "SELECT case_id, metric, value, reviewer, note, created_at FROM reviews ORDER BY created_at DESC"
        )

    @app.get("/api/calibrations")
    def calibrations() -> list[dict[str, Any]]:
        lignes = store.query(
            "SELECT id, run_id, created_at, report FROM calibrations ORDER BY created_at DESC"
        )
        return [{**ligne, "report": json.loads(ligne["report"])} for ligne in lignes]

    gate = GateConfig.from_raw(cfg.raw)

    def reference() -> dict[str, Any]:
        try:
            return load_baseline(baseline_path(cfg, gate.baseline))
        except GateSetupError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/gate")
    def gate_info() -> dict[str, Any]:
        doc = reference()
        t = gate.thresholds
        return {
            "baseline": gate.baseline,
            "config": doc["config"],
            "dataset": doc["dataset"],
            "cases": len(doc["cases"]),
            "summary": doc["summary"],
            "thresholds": {
                "max_drop": t.default_max_drop,
                "max_drop_by_metric": dict(t.max_drop),
                "max_p_value": t.max_p_value,
                "critical_suites": sorted(t.critical_suites),
            },
        }

    @app.get("/api/compare")
    def compare_runs(a: str, b: str) -> dict[str, Any]:
        """Compare la campagne b à a. Avec a = « reference », confronte b à la référence de la barrière et
        rend la décision de `evalab gate` ; entre deux campagnes ordinaires, pas de décision (comme
        `evalab compare`)."""
        notes = []
        etiquettes = []
        for ref in (a, b):
            if ref == "reference":
                doc = reference()
                empreinte = dataset_store.dataset_hash(cfg.dataset)
                if doc["dataset"]["hash"] != empreinte:
                    raise HTTPException(
                        409,
                        f"le jeu de données a changé (référence {doc['dataset']['hash']}, actuel {empreinte}) : "
                        "mets la référence à jour avec « evalab gate --update-baseline ».",
                    )
                notes.append(baseline_scores(doc))
                etiquettes.append(
                    f"référence {gate.baseline} ({doc['config']['target']} + {doc['config']['prompt']})"
                )
            else:
                rid = run_id(ref)
                notes.append(run_scores(store, rid, cases))
                etiquettes.append(f"{(store.run(rid) or {}).get('label') or rid} [{rid}]")
        cmp = compare(notes[0], notes[1], {c.id: c.suite for c in cases})
        decision = decide(cmp, gate.thresholds) if a == "reference" else None
        return {"a": etiquettes[0], "b": etiquettes[1], **comparison_payload(cmp, decision)}

    @app.get("/api/images/{name}")
    def image(name: str) -> FileResponse:
        chemin = (cfg.dataset / "images" / name).resolve()
        if chemin.parent != (cfg.dataset / "images").resolve() or not chemin.exists():
            raise HTTPException(404, "image inconnue")
        return FileResponse(chemin, media_type="image/png")

    dist = cfg.root / "web" / "dist"
    if dist.exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{chemin:path}", include_in_schema=False)
        def spa(chemin: str) -> FileResponse:
            if chemin.startswith("api/"):
                raise HTTPException(404, "route inconnue")
            return FileResponse(Path(dist / "index.html"))

    return app
