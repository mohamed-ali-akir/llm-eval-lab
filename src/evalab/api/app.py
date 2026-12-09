"""API HTTP du tableau de bord. Lecture des campagnes, relecture humaine, étalonnage, observabilité."""

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from evalab.config import Config
from evalab.core.models import Case, Metric, ResultStatus
from evalab.dataset import store as dataset_store
from evalab.reporting import case_detail, case_rows, run_summary, traces_summary
from evalab.review import pick_for_review
from evalab.scorer import load_rows
from evalab.store.db import Store


class ReviewIn(BaseModel):
    case_id: str
    response: str
    metric: Metric
    value: float = Field(ge=0, le=1)
    reviewer: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)


def create_app(cfg: Config) -> FastAPI:
    app = FastAPI(title="llm-eval-lab", version="0.1.0")
    store = Store(cfg.db)
    cases: list[Case] = dataset_store.load(cfg.dataset)
    par_id = {c.id: c for c in cases}

    def run_id(ref: str) -> str:
        try:
            return store.resolve_run(ref)
        except KeyError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/runs")
    def runs() -> list[dict[str, Any]]:
        return [
            run_summary(store, r["id"], cases)
            for r in store.query("SELECT id FROM runs ORDER BY created_at DESC")
        ]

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
            {"case": i.case.model_dump(), "response": i.response, "reason": i.reason, "priority": i.priority}
            for i in items
        ]

    @app.post("/api/reviews", status_code=201)
    def add_review(review: ReviewIn) -> dict[str, str]:
        if review.case_id not in par_id:
            raise HTTPException(404, f"cas inconnu : {review.case_id}")
        if review.metric not in par_id[review.case_id].metrics:
            raise HTTPException(422, f"la métrique {review.metric} ne s'applique pas à ce cas")
        store.save_review(
            review.case_id, review.response, review.metric, review.value, review.reviewer, review.note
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
