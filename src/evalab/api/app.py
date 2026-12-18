"""API HTTP du tableau de bord. Lecture des campagnes, relecture humaine, étalonnage, observabilité."""

import contextlib
import hmac
import json
import os
import re
import sqlite3
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from evalab.config import Config, JeuIntrouvable
from evalab.core.models import Case, Metric, ResultStatus, empreinte_cas
from evalab.core.regression import compare, decide
from evalab.dataset import store as dataset_store
from evalab.mission import MARQUE_NOMS_ECHUS, MissionError, charger_mission, purger_echues
from evalab.pseudo import FICHIER_NOMS, Pseudonymiseur
from evalab.regression import (
    GateConfig,
    GateSetupError,
    baseline_path,
    baseline_scores,
    load_baseline,
    run_scores,
)
from evalab.reporting import case_detail, case_rows, comparison_payload, run_summary, traces_summary
from evalab.review import pick_for_review, relus_avant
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
    run: str | None = Field(default=None, max_length=100)  # campagne relue : fixe le jeu de la relecture

    @field_validator("value")
    @classmethod
    def _echelle(cls, v: float) -> float:
        if v not in (0.0, 0.5, 1.0):
            raise ValueError("note attendue : 0, 0.5 ou 1")
        return v


# Hôtes acceptés par défaut : l'API n'écoute qu'en local, un autre Host trahit un rebinding DNS.
HOTES_PAR_DEFAUT = ("localhost", "127.0.0.1")
VARIABLE_JETON = "EVALAB_API_TOKEN"
VARIABLE_AUTH_LECTURE = "EVALAB_API_READ_AUTH"
VARIABLE_RATE_LIMIT = "EVALAB_RATE_LIMIT"
METHODES_ECRITURE = frozenset({"POST", "PUT", "PATCH", "DELETE"})
MAX_API_BODY_BYTES = 10 * 1024 * 1024  # 10 Mio : coupe les corps géants (y compris chunked) en 413
RATE_LIMIT_DEFAUT = 120  # requêtes / minute / IP sur /api/* (hors /api/health)


class SlidingWindowRateLimiter:
    """Limiteur de débit en mémoire (fenêtre glissante 60 s, nombre d'IP borné)."""

    def __init__(self, max_per_minute: int = RATE_LIMIT_DEFAUT, max_keys: int = 10_000) -> None:
        self.max_per_minute = max_per_minute
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.max_per_minute <= 0:
            return True
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            if key not in self._hits and len(self._hits) >= self.max_keys:
                self._hits.pop(next(iter(self._hits)))
            q = self._hits.setdefault(key, deque())
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_per_minute:
                return False
            q.append(now)
            return True


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'"
    ),
}


class _BodyTooLarge(Exception):
    pass


class BodySizeLimitMiddleware:
    """Coupe toute requête HTTP dépassant `max_bytes` (Content-Length annoncé ou transfert chunked)."""

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_API_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        received = 0
        exceeded = False
        started = False

        async def limited_receive() -> Message:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    exceeded = True
                    raise _BodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if exceeded:
                return
            started = started or message["type"] == "http.response.start"
            await send(message)

        with contextlib.suppress(_BodyTooLarge):
            await self.app(scope, limited_receive, guarded_send)
        if exceeded and not started:
            response = JSONResponse(
                {"detail": f"corps de requête trop volumineux (max {self.max_bytes // (1024 * 1024)} Mio)"},
                status_code=413,
                headers=SECURITY_HEADERS,
            )
            await response(scope, receive, send)


def allowed_hosts(cfg: Config) -> list[str]:
    """Hôtes autorisés : `[api] allowed_hosts` dans evalab.toml, sinon HOTES_PAR_DEFAUT."""
    hotes = cfg.raw.get("api", {}).get("allowed_hosts", HOTES_PAR_DEFAUT)
    return [str(h) for h in hotes]


def jeton_valide(entete: str | None, jeton: str) -> bool:
    """Compare « Bearer <jeton> » en temps constant : la durée ne révèle pas le préfixe juste."""
    return hmac.compare_digest((entete or "").encode(), f"Bearer {jeton}".encode())


def _incompatibilites(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    ecarts: list[str] = []
    if a.get("dataset_hash") != b.get("dataset_hash"):
        ecarts.append(f"jeux de données différents ({a.get('dataset_hash')} contre {b.get('dataset_hash')})")
    if a.get("judge") != b.get("judge"):
        ecarts.append(f"juges différents ({a.get('judge') or 'aucun'} contre {b.get('judge') or 'aucun'})")
    return ecarts


def _masquer_json(corps: str, pseudo: Pseudonymiseur) -> str:
    """Filtre final des réponses JSON : chaque chaîne décodée passe par les noms de noms.txt. Sur le texte
    sérialisé, un retour à la ligne devenu « \\n » collait son « n » au nom suivant et le laissait en clair."""
    try:
        donnees = json.loads(corps)
    except ValueError:
        return pseudo.livrable(corps, balisage=False)

    def masque(v: Any) -> Any:
        if isinstance(v, str):
            return pseudo.livrable(v, balisage=False)
        if isinstance(v, list):
            return [masque(x) for x in v]
        if isinstance(v, dict):
            return {masque(k): masque(x) for k, x in v.items()}
        return v

    return json.dumps(masque(donnees), ensure_ascii=False, separators=(",", ":"))


def create_app(cfg: Config) -> FastAPI:
    store = Store(cfg.db)
    default_cases: list[Case] = cfg.charger_jeu(cfg.dataset)
    dataset_cache: dict[str, list[Case]] = {cfg.dataset.name: default_cases}

    def cases_for_dataset(name: str | None, empreinte: object = None) -> list[Case]:
        if not name:
            return default_cases
        cle = f"{name}@{empreinte}" if isinstance(empreinte, str) else name
        if cle not in dataset_cache:
            # Comme la CLI : un jeu enregistré mais introuvable est une erreur, jamais le jeu par défaut.
            try:
                dossier = cfg.jeu_de_campagne(name, empreinte)
                dataset_cache[cle] = (
                    default_cases if dossier.resolve() == cfg.dataset.resolve() else cfg.charger_jeu(dossier)
                )
            except JeuIntrouvable as e:
                raise HTTPException(404, str(e)) from e
        return dataset_cache[cle]

    def exiger_jeu_inchange(nom: object, empreintes: set[object]) -> None:
        connues = {e for e in empreintes if isinstance(e, str) and e}
        try:
            dossier = cfg.jeu_de_campagne(nom, next(iter(connues)) if len(connues) == 1 else None)
        except JeuIntrouvable as e:
            raise HTTPException(404, str(e)) from e
        if connues and dataset_store.dataset_hash(dossier) not in connues:
            raise HTTPException(
                409,
                "le jeu de données a changé depuis cette campagne : ses réponses ne répondent plus aux questions "
                "actuelles, la relecture ne vaudrait rien",
            )

    def cases_for_run(rid: str) -> list[Case]:
        run_row = store.run(rid) or {}
        ds = run_row.get("dataset")
        return cases_for_dataset(ds if isinstance(ds, str) else None, run_row.get("dataset_hash"))

    pseudo = cfg.pseudonymiseur()

    def pseudo_a_jour() -> Pseudonymiseur:
        """Pseudonymiseur de la mission relu à chaque appel : un nom ajouté à noms.txt pendant que le tableau
        de bord tourne est masqué tout de suite."""
        actuel = cfg.pseudonymiseur()
        assert actuel is not None
        return actuel

    def id_enregistre(case_id: str, cases: list[Case]) -> str:
        """Identifiant tel qu'en base d'un identifiant reçu tel qu'affiché (noms du client masqués)."""
        if pseudo is None or any(c.id == case_id for c in cases):
            return case_id
        return next((c.id for c in cases if pseudo_a_jour().livrable(c.id) == case_id), case_id)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            store.close()

    app = FastAPI(title="llm-eval-lab", version="0.1.0", lifespan=lifespan)
    jeton = os.environ.get(VARIABLE_JETON) or None
    auth_lecture = os.environ.get(VARIABLE_AUTH_LECTURE, "").strip().lower() in ("1", "true", "yes")
    try:
        limite_debit = int(os.environ.get(VARIABLE_RATE_LIMIT, str(RATE_LIMIT_DEFAUT)))
    except ValueError:
        limite_debit = RATE_LIMIT_DEFAUT
    rate_limiter = SlidingWindowRateLimiter(max_per_minute=limite_debit)

    if pseudo is not None:
        verrou_echeance = threading.Lock()

        def appliquer_echeance() -> None:
            dossier = cfg.dossier_mission
            if dossier is None or not verrou_echeance.acquire(blocking=False):
                return  # une autre requête l'applique déjà
            try:
                mission = charger_mission(dossier.name, dossier.parent, verifier_git=False)
                if purger_echues(mission, datetime.now(UTC)).fichiers:
                    # Un jeu échu a pu partir : ses questions ne doivent plus être servies depuis la mémoire.
                    dataset_cache.clear()
                    dataset_cache[cfg.dataset.name] = default_cases
            except (MissionError, OSError, sqlite3.Error):
                pass  # la requête répond quand même ; la CLI signalera le problème
            finally:
                verrou_echeance.release()

        @app.middleware("http")
        async def masquer_les_noms(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            # Dernier filtre, comme pour les rapports : un identifiant ou une suite enregistrés avant l'ajout
            # d'un nom à noms.txt ne sortent jamais en clair du tableau de bord.
            dossier = cfg.dossier_mission
            if request.url.path.startswith("/api/"):
                # Contrat, art. 7 : un tableau de bord ouvert des semaines ne garde rien au-delà de l'échéance.
                await run_in_threadpool(appliquer_echeance)
            if (
                request.url.path.startswith("/api/")
                and dossier is not None
                and (dossier / MARQUE_NOMS_ECHUS).is_file()
                and not (dossier / FICHIER_NOMS).is_file()
            ):
                # Liste effacée à son échéance : sans elle, les noms sortiraient en clair (la CLI refuse aussi).
                return JSONResponse(
                    {"detail": "Liste de noms échue et effacée : redépose noms.txt dans la mission."},
                    status_code=409,
                )
            reponse = await call_next(request)
            if not request.url.path.startswith("/api/") or "json" not in reponse.headers.get(
                "content-type", ""
            ):
                return reponse
            corps = b"".join([morceau async for morceau in reponse.body_iterator])  # type: ignore[attr-defined]
            en_tetes = {k: v for k, v in reponse.headers.items() if k.lower() != "content-length"}
            return Response(
                _masquer_json(corps.decode("utf-8"), pseudo_a_jour()).encode("utf-8"),
                status_code=reponse.status_code,
                headers=en_tetes,
            )

    # Ordre LIFO Starlette (le dernier ajouté s'exécute en premier) :
    # en_tetes_securite/rate-limit -> TrustedHost -> BodySizeLimit -> exiger_jeton -> route.
    # Ainsi les 401 sont soumis au rate limiter (anti brute-force) et les corps géants sont coupés en 413.
    if jeton:

        @app.middleware("http")
        async def exiger_jeton(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            """Sans `EVALAB_API_TOKEN`, accès local libre ; avec, écritures protégées (+ lectures si `EVALAB_API_READ_AUTH=1`)."""
            entete = request.headers.get("authorization")
            est_ecriture = request.method in METHODES_ECRITURE
            est_lecture_protegee = (
                auth_lecture and request.url.path.startswith("/api/") and request.url.path != "/api/health"
            )
            if (est_ecriture or est_lecture_protegee) and not jeton_valide(entete, jeton):
                return JSONResponse(
                    {"detail": "jeton manquant ou invalide"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer", **SECURITY_HEADERS},
                )
            return await call_next(request)

    app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_API_BODY_BYTES)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts(cfg))

    @app.middleware("http")
    async def en_tetes_securite(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path.startswith("/api/") and request.url.path != "/api/health":
            client_ip = request.client.host if request.client else "local"
            if not rate_limiter.allow(client_ip):
                return JSONResponse(
                    {"detail": "trop de requêtes, réessayez dans une minute"},
                    status_code=429,
                    headers={"Retry-After": "60", **SECURITY_HEADERS},
                )
        response = await call_next(request)
        for cle, val in SECURITY_HEADERS.items():
            response.headers.setdefault(cle, val)
        return response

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
            "SELECT id, dataset, dataset_hash FROM runs ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        resumes = []
        for r in lignes:
            try:
                resumes.append(
                    run_summary(store, r["id"], cases_for_dataset(r["dataset"], r["dataset_hash"]))
                )
            except HTTPException:
                # Jeu introuvable : la campagne reste listée, sans ses taux (une seule ne vide pas la liste).
                resumes.append(
                    {
                        **run_summary(store, r["id"], []),
                        "metriques": [],
                        "par_suite": {},
                        "jeu_introuvable": True,
                    }
                )
        return resumes

    @app.get("/api/runs/{ref}")
    def run(ref: str) -> dict[str, Any]:
        rid = run_id(ref)
        return run_summary(store, rid, cases_for_run(rid))

    @app.get("/api/runs/{ref}/cases")
    def run_cases(ref: str) -> list[dict[str, Any]]:
        rid = run_id(ref)
        return case_rows(store, rid, cases_for_run(rid))

    @app.get("/api/runs/{ref}/cases/{case_id:path}")
    def run_case(ref: str, case_id: str) -> dict[str, Any]:
        rid = run_id(ref)
        cases = cases_for_run(rid)
        cas = {c.id: c for c in cases}.get(id_enregistre(case_id, cases))
        if cas is None:
            raise HTTPException(404, f"cas inconnu : {case_id}")
        return case_detail(store, rid, cas)

    @app.get("/api/runs/{ref}/traces")
    def run_traces(ref: str) -> list[dict[str, Any]]:
        return traces_summary(store, run_id(ref), cfg.raw)

    @app.get("/api/observability")
    def observability() -> dict[str, Any]:
        recents = store.query(
            "SELECT s.started_at, s.kind, s.provider, s.model, s.latency_ms, s.status, s.cached, s.run_id, s.case_id"
            " FROM spans s ORDER BY s.started_at DESC LIMIT 200"
        )
        return {"groupes": traces_summary(store, brut=cfg.raw), "recents": recents}

    @app.get("/api/runs/{ref}/review-queue")
    def review_queue(ref: str, n: Annotated[int, Query(ge=1, le=200)] = 10) -> list[dict[str, Any]]:
        rid = run_id(ref)
        ligne_run = store.run(rid) or {}
        run_cases_list = cases_for_run(rid)
        changes = store.cas_changes(rid, {c.id: empreinte_cas(c) for c in run_cases_list})
        if changes is None:
            exiger_jeu_inchange(ligne_run.get("dataset"), {ligne_run.get("dataset_hash")})
        reponses = {
            r["case_id"]: r["response"]
            for r in store.query(
                "SELECT case_id, response FROM results WHERE run_id=? AND status=?", (rid, ResultStatus.OK)
            )
            if r["case_id"] not in (changes or set())
        }
        deja = store.relues(rid)
        judge = (store.run(rid) or {}).get("judge")
        items = pick_for_review(
            run_cases_list, reponses, load_rows(store, rid, run_cases_list), judge, deja, n
        )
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
        if pseudo is not None:
            # Le tableau de bord renvoie l'identifiant et la réponse tels qu'affichés (noms masqués).
            lignes = store.query(
                "SELECT DISTINCT case_id, response FROM results" + (" WHERE run_id=?" if review.run else ""),
                (run_id(review.run),) if review.run else (),
            )
            exactes = [
                r for r in lignes if (r["case_id"], r["response"]) == (review.case_id, review.response)
            ]
            if not exactes:
                for r in lignes:
                    if pseudo_a_jour().livrable(r["case_id"], balisage=False) == review.case_id and (
                        pseudo_a_jour().livrable(r["response"] or "", balisage=False) == review.response
                    ):
                        review.case_id, review.response = r["case_id"], r["response"]
                        break
        campagnes = store.query(
            "SELECT DISTINCT ru.dataset, ru.dataset_hash, r.empreinte FROM results r JOIN runs ru ON ru.id = r.run_id"
            " WHERE r.case_id=? AND r.response=?" + (" AND ru.id=?" if review.run else ""),
            (review.case_id, review.response, *((run_id(review.run),) if review.run else ())),
        )
        jeux = {r["dataset"] for r in campagnes}
        if not jeux:
            raise HTTPException(404, f"aucune réponse enregistrée avec ce texte pour le cas {review.case_id}")
        if len(jeux) > 1:
            raise HTTPException(
                422,
                f"le cas {review.case_id} existe dans plusieurs jeux avec cette réponse : préciser « run »",
            )
        jeu = next(iter(jeux))
        cas = next((c for c in cases_for_dataset(jeu) if c.id == review.case_id), None)
        if cas is None:
            raise HTTPException(404, f"cas inconnu dans le jeu {jeu} : {review.case_id}")
        jouees = {r["empreinte"] for r in campagnes}
        if "" in jouees:  # campagne antérieure aux empreintes par cas : le jeu entier doit être le même
            exiger_jeu_inchange(jeu, {r["dataset_hash"] for r in campagnes})
        elif empreinte_cas(cas) not in jouees:
            raise HTTPException(
                409, f"le cas {review.case_id} a changé depuis cette réponse : un verdict n'y vaudrait rien"
            )
        if review.metric not in cas.metrics:
            raise HTTPException(422, f"la métrique {review.metric} ne s'applique pas à ce cas")
        pseudo_relecture = cfg.pseudonymiseur()
        masque = pseudo_relecture.texte if pseudo_relecture else (lambda t: t)
        store.save_review(
            review.case_id,
            review.response,
            review.metric,
            review.value,
            masque(review.reviewer),
            masque(review.note),
            review.sampling,
            dataset=jeu,
            empreinte=empreinte_cas(cas),
        )
        if review.sampling == "random":
            # Relecture du tirage : les relectures déjà faites qui la précèdent dans la permutation en font partie.
            rid = run_id(review.run) if review.run else None
            rid = rid or next(
                (
                    r["run_id"]
                    for r in store.query(
                        "SELECT run_id FROM results WHERE case_id=? AND response=? LIMIT 1",
                        (review.case_id, review.response),
                    )
                ),
                None,
            )
            if rid:
                reponses = {
                    r["case_id"]: r["response"]
                    for r in store.query(
                        "SELECT case_id, response FROM results WHERE run_id=? AND status=?",
                        (rid, ResultStatus.OK),
                    )
                }
                deja = store.relues(rid) - {(review.case_id, review.response)}
                store.marquer_aleatoires(rid, relus_avant(cases_for_run(rid), reponses, deja, review.case_id))
        return {"status": "ok"}

    @app.get("/api/reviews")
    def reviews(
        limit: Annotated[int, Query(ge=1, le=500)] = 100, offset: Annotated[int, Query(ge=0)] = 0
    ) -> list[dict[str, Any]]:
        return store.query(
            "SELECT case_id, metric, value, reviewer, note, created_at FROM reviews "
            "ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )

    @app.get("/api/calibrations")
    def calibrations(
        limit: Annotated[int, Query(ge=1, le=100)] = 20, offset: Annotated[int, Query(ge=0)] = 0
    ) -> list[dict[str, Any]]:
        lignes = store.query(
            "SELECT id, run_id, created_at, report FROM calibrations ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        return [{**ligne, "report": json.loads(ligne["report"])} for ligne in lignes]

    gate = GateConfig.from_raw(cfg.raw).pour_mission(cfg.pseudonymiseur())

    def _jeu_de_reference(nom: str) -> Path:
        """Jeu de la référence : celui de la mission (ou datasets/<nom>), sinon le jeu configuré."""
        if re.fullmatch(r"[A-Za-z0-9\[][A-Za-z0-9_.\[\]-]*", nom) and ".." not in nom:
            for racine in (cfg.dossier_jeux, cfg.root / "datasets"):
                if (racine / nom / "cases.jsonl").is_file():
                    return racine / nom
        return cfg.dataset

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
    def compare_runs(a: str, b: str, force: bool = False) -> dict[str, Any]:
        """Compare la campagne b à a. Avec a = « reference », confronte b à la référence de la barrière et
        rend la décision de `evalab gate` ; entre deux campagnes ordinaires, refuse un jeu ou un juge différent
        (HTTP 409) sauf `force=true`."""
        notes = []
        etiquettes = []
        runs_meta: list[dict[str, Any]] = []
        cases_compare = default_cases
        warnings: list[str] = []
        ref_doc: dict[str, Any] | None = None
        for ref in (a, b):
            if ref == "reference":
                doc = reference()
                ref_doc = doc
                jeu_ref = _jeu_de_reference(doc["dataset"]["name"])
                empreinte = dataset_store.dataset_hash(jeu_ref)
                if ref == a:
                    cases_compare = cfg.charger_jeu(jeu_ref)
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
                r_meta = store.run(rid) or {}
                runs_meta.append(r_meta)
                c_run = cases_for_run(rid)
                if ref == a:
                    cases_compare = c_run
                # Même instrument des deux côtés (comme `evalab compare`) : sans relecture humaine.
                notes.append(run_scores(store, rid, c_run, humains=False))
                etiquettes.append(f"{r_meta.get('label') or rid} [{rid}]")
        if len(runs_meta) == 2:
            warnings = _incompatibilites(runs_meta[0], runs_meta[1])
            if warnings and not force:
                raise HTTPException(
                    409,
                    "campagnes non comparables ("
                    + " ; ".join(warnings)
                    + ") : passe force=true pour comparer quand même.",
                )
        elif ref_doc is not None and len(runs_meta) == 1:
            cand = runs_meta[0]
            erreurs = store.query(
                "SELECT COUNT(*) AS n FROM results WHERE run_id=? AND status=?",
                (cand["id"], ResultStatus.ERROR),  # comme `evalab gate` : un cas ignoré n'est pas une erreur
            )[0]["n"]
            if erreurs:
                # Comme `evalab gate` (code 2) : des cas sans réponse ne sont ni une régression ni un progrès.
                raise HTTPException(
                    409,
                    f"mesure incomplète : {erreurs} cas en erreur dans la campagne ; relance-la avant de comparer.",
                )
            if cand.get("dataset_hash") and cand.get("dataset_hash") != ref_doc["dataset"]["hash"]:
                warnings.append(
                    f"jeux de données différents ({ref_doc['dataset']['hash']} contre {cand.get('dataset_hash')})"
                )
                if not force:
                    raise HTTPException(
                        409,
                        "la campagne ne porte pas sur le même jeu que la référence : passe force=true pour comparer quand même.",
                    )
            ref_judge = ref_doc["config"].get("judge")
            if ref_judge and cand.get("judge") != ref_judge:
                # Une campagne sans juge (motifs seuls) ou notée par un autre juge ne mesure pas la même chose :
                # la barrière ne peut pas conclure sur elle, comme `evalab gate`.
                warnings.append(f"juges différents ({ref_judge} contre {cand.get('judge') or 'aucun juge'})")
                if not force:
                    raise HTTPException(
                        409,
                        "la campagne n'est pas notée par le juge de la référence : passe force=true pour comparer quand même.",
                    )
        cmp = compare(notes[0], notes[1], {c.id: c.suite for c in cases_compare})
        if a == "reference" and cmp.missing and not force and runs_meta:
            # Comme `evalab gate` (code 2) : une note absente d'un cas joué (erreur du juge) n'est ni une
            # régression ni un progrès. Un cas non joué (campagne partielle) reste listé dans la décision.
            joues = {
                str(r["case_id"])
                for r in store.query("SELECT case_id FROM results WHERE run_id=?", (runs_meta[0]["id"],))
            }
            sans_note = [k for k in cmp.missing if k[0] in joues]
            if sans_note:
                raise HTTPException(
                    409,
                    f"mesure incomplète : {len(sans_note)} note(s) absente(s) sur des cas joués (erreur du juge) ; "
                    "relance la notation (evalab score), ou passe force=true pour comparer quand même.",
                )
        decision = decide(cmp, gate.thresholds) if a == "reference" else None
        return {
            "a": etiquettes[0],
            "b": etiquettes[1],
            "warnings": warnings,
            **comparison_payload(cmp, decision),
        }

    @app.get("/api/images/{name}")
    def image(name: str) -> FileResponse:
        chemin = (cfg.dataset / "images" / name).resolve()
        if chemin.parent != (cfg.dataset / "images").resolve() or not chemin.exists():
            raise HTTPException(404, "image inconnue")
        return FileResponse(chemin, media_type="image/png", headers={"X-Content-Type-Options": "nosniff"})

    dist = cfg.root / "web" / "dist"
    if dist.exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{chemin:path}", include_in_schema=False)
        def spa(chemin: str) -> FileResponse:
            if chemin.startswith("api/"):
                raise HTTPException(404, "route inconnue")
            return FileResponse(Path(dist / "index.html"))

    return app
