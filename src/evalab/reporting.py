"""Vues calculées partagées par la CLI et l'API : résumé d'une campagne, observabilité, détail d'un cas."""

import json
from collections import Counter, defaultdict
from typing import Any

from evalab.core.aggregate import final_scores, summarize
from evalab.core.models import LOWER_IS_BETTER, Case, Metric
from evalab.core.regression import Comparison, GateDecision
from evalab.core.stats import percentile
from evalab.estimation import cout_appels, table_tarifs, tarif_inconnu
from evalab.scorer import load_rows
from evalab.store.db import Store


def _parse_meta(raw: Any) -> dict[str, str]:
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return {str(k): str(v) for k, v in parsed.items()} if isinstance(parsed, dict) else {}


def run_summary(store: Store, run_id: str, cases: list[Case]) -> dict[str, Any]:
    run = store.run(run_id)
    if run is None:
        raise KeyError(run_id)
    rows = load_rows(store, run_id, cases)
    resume = summarize(rows, run["judge"])
    result_rows = store.query("SELECT status, meta FROM results WHERE run_id=?", (run_id,))
    statuts = Counter(r["status"] for r in result_rows)
    shield_blocked = 0
    with_citations = 0
    for r in result_rows:
        m = _parse_meta(r.get("meta"))
        if m.get("shield_blocked") == "true":
            shield_blocked += 1
        if int(m.get("citations_count") or "0") > 0:
            with_citations += 1
    par_suite: dict[str, dict[str, float]] = defaultdict(dict)
    groupes: dict[tuple[str, str], list[float]] = defaultdict(list)
    for sc in final_scores(rows, run["judge"]).values():
        groupes[(sc.suite, sc.metric)].append(sc.value)
    for (suite, metric), valeurs in sorted(groupes.items()):
        par_suite[suite][metric] = sum(valeurs) / len(valeurs)
    return {
        **run,
        "statuts": dict(statuts),
        "tronquees": store.query(
            "SELECT COUNT(*) AS n FROM results WHERE run_id=? AND truncated=1", (run_id,)
        )[0]["n"],
        "rag_shield": {"shield_blocked": shield_blocked, "with_citations": with_citations},
        "metriques": [
            {
                "metric": s.metric.value,
                "mean": s.mean,
                "low": s.low,
                "high": s.high,
                "n": s.n,
                "lower_is_better": s.lower_is_better,
                "sources": s.sources,
            }
            for s in resume.values()
        ],
        "par_suite": par_suite,
    }


def traces_summary(
    store: Store, run_id: str | None = None, brut: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Latences, tokens, coût et erreurs, par type d'appel et par modèle. Toutes campagnes si run_id est None.

    `brut` : configuration (evalab.toml) dont les tarifs estiment le coût des cibles qui ne le rapportent pas."""
    table = table_tarifs(brut or {})
    filtre, params = ("WHERE run_id=?", (run_id,)) if run_id else ("", ())
    spans = store.query(f"SELECT * FROM spans {filtre}", params)
    groupes: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for s in spans:
        groupes[(s["kind"], s["provider"], s["model"])].append(s)
    out: list[dict[str, Any]] = []
    for (kind, provider, model), groupe in sorted(groupes.items()):
        lat = [s["latency_ms"] for s in groupe if s["status"] == "ok" and not s["cached"]]
        erreurs = [s for s in groupe if s["status"] == "error"]
        out.append(
            {
                "kind": kind,
                "provider": provider,
                "model": model,
                "appels": len(groupe),
                "erreurs": len(erreurs),
                "taux_erreur": len(erreurs) / len(groupe),
                "rejoues": sum(1 for s in groupe if s["cached"]),
                "p50_ms": percentile(lat, 50) if lat else None,
                "p95_ms": percentile(lat, 95) if lat else None,
                "max_ms": max(lat) if lat else None,
                "tokens_entree": sum(s["input_tokens"] for s in groupe),
                "tokens_sortie": sum(s["output_tokens"] for s in groupe),
                "cout_usd": cout_appels(provider, model, groupe, table),
                "tarif_inconnu": tarif_inconnu(provider, model, groupe, table),
                "erreurs_frequentes": Counter((s["error"] or "")[:80] for s in erreurs).most_common(3),
            }
        )
    return out


def case_rows(store: Store, run_id: str, cases: list[Case]) -> list[dict[str, Any]]:
    run = store.run(run_id) or {}
    finales = final_scores(load_rows(store, run_id, cases), run.get("judge"))
    par_cas: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for (case_id, metric), note in finales.items():
        par_cas[case_id][metric] = {"value": note.value, "source": note.source.split("@")[0]}
    par_id = {c.id: c for c in cases}
    out = []
    for r in store.query("SELECT * FROM results WHERE run_id=? ORDER BY case_id", (run_id,)):
        case = par_id.get(r["case_id"])
        if case is None:
            continue
        notes = par_cas.get(case.id, {})
        echec = any(
            (n["value"] >= 0.5) if Metric(m) == Metric.HALLUCINATION else (n["value"] < 0.5)
            for m, n in notes.items()
        )
        out.append(
            {
                "case_id": case.id,
                "suite": case.suite,
                "question": case.question_notee,
                "image": case.image,
                "status": r["status"],
                "response": r["response"] or r["error"] or "",
                "meta": _parse_meta(r.get("meta")),
                "scores": notes,
                "echec": echec,
            }
        )
    return out


def case_detail(store: Store, run_id: str, case: Case) -> dict[str, Any]:
    result_rows = store.query("SELECT * FROM results WHERE run_id=? AND case_id=?", (run_id, case.id))
    result = {**result_rows[0], "meta": _parse_meta(result_rows[0].get("meta"))} if result_rows else None
    reponse = result["response"] if result else None
    return {
        "case": {**case.model_dump(), "question": case.question_notee},
        "result": result,
        "scores": store.query(
            "SELECT metric, value, source, rationale FROM scores WHERE run_id=? AND case_id=? ORDER BY metric, source",
            (run_id, case.id),
        ),
        "reviews": store.query(
            "SELECT v.metric, v.value, v.reviewer, v.note, v.created_at FROM reviews v JOIN runs ru ON ru.id = ?"
            " WHERE v.case_id=? AND v.response=? AND (v.dataset = '' OR v.dataset = ru.dataset)",
            (run_id, case.id, reponse or ""),
        ),
        "spans": store.query(
            "SELECT kind, provider, model, started_at, latency_ms, input_tokens, output_tokens, cost_usd, cached,"
            " status, error FROM spans WHERE run_id=? AND case_id=? ORDER BY started_at",
            (run_id, case.id),
        ),
    }


def comparison_payload(cmp: Comparison, decision: GateDecision | None) -> dict[str, Any]:
    """Comparaison (et décision de la barrière, s'il y en a une), sous forme JSON pour l'API."""
    return {
        "cases": cmp.cases,
        "metrics": [
            {
                "metric": m.value,
                "n": c.n,
                "a": c.mean_a,
                "b": c.mean_b,
                "gain": c.gain,
                "gain_low": c.gain_low,
                "gain_high": c.gain_high,
                "gained": c.gained,
                "lost": c.lost,
                "p_value": c.p_value,
                "p_adjusted": c.p_adjusted,
                "lower_is_better": m in LOWER_IS_BETTER,
            }
            for m, c in cmp.metrics.items()
        ],
        "flips": [
            {
                "case_id": f.case_id,
                "suite": f.suite,
                "metric": f.metric.value,
                "before": f.before,
                "after": f.after,
                "regression": f in cmp.regressions,
            }
            for f in cmp.flips
        ],
        "missing": len(cmp.missing),
        "added": len(cmp.added),
        "decision": None
        if decision is None
        else {
            "passed": decision.passed,
            "reasons": decision.reasons,
            "regressed": [m.value for m in decision.regressed],
        },
    }
