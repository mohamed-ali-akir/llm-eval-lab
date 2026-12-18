"""Rapport Markdown d'une campagne de comparaison (docs/resultats.md), généré depuis la base.

Une « campagne de comparaison » est l'ensemble des runs dont le libellé commence par un préfixe commun
(par défaut « campagne », celui de scripts/campagne.py). Pour chaque couple (cible, prompt), seul le run le
plus récent compte.
"""

from collections import defaultdict
from itertools import pairwise
from typing import Any

from evalab.core.models import Case, Metric
from evalab.core.regression import compare
from evalab.core.stats import mean_ci
from evalab.core.texte import pourcent
from evalab.regression import run_scores
from evalab.reporting import run_summary, traces_summary
from evalab.store.db import Store

NOMS = {
    "accuracy": "Exactitude",
    "relevance": "Pertinence",
    "faithfulness": "Fidélité",
    "hallucination": "Hallucinations ↓",
    "safety": "Sécurité",
}
ORDRE = [m.value for m in Metric]


def _pc(v: float | None) -> str:
    return "—" if v is None else pourcent(v)


def _pts(v: float) -> str:
    return f"{v * 100:+.1f}"


def derniers_runs(store: Store, prefixe: str) -> list[dict[str, Any]]:
    runs = store.query(
        "SELECT * FROM runs WHERE label LIKE ? AND status = 'done' ORDER BY created_at",
        (f"{prefixe}%",),
    )
    par_config: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in runs:
        par_config[(r["provider"], r["model"], r["prompt_id"])] = r
    return sorted(par_config.values(), key=lambda r: (r["model"], r["prompt_id"]))


def rapport(store: Store, cases: list[Case], prefixe: str = "campagne") -> str:
    runs = derniers_runs(store, prefixe)
    if not runs:
        return f"Aucun run terminé dont le libellé commence par « {prefixe} ».\n"
    resumes = [run_summary(store, r["id"], cases) for r in runs]
    juges = sorted({(r.get("judge") or "aucun").replace("judge:", "").split("@")[0] for r in runs})
    lignes = [
        "# Résultats de la campagne de comparaison",
        "",
        f"{len(runs)} runs, {len({r['model'] for r in runs})} modèles, "
        f"{len({r['prompt_id'] for r in runs})} prompts, juge : {', '.join(juges)}. "
        "Moyennes avec intervalle de confiance à 95 % (Wilson pour les notes binaires, bootstrap sinon) ; "
        "↓ = plus bas vaut mieux. Les runs n'ont pas tous le même n (un modèle sans vision saute les images) : "
        "pour classer les modèles, lire le tableau « cas communs ».",
        "",
        "## Scores par modèle et par prompt",
        "",
        "| Cible | Prompt | " + " | ".join(NOMS[m] for m in ORDRE) + " |",
        "|---|---|" + "---|" * len(ORDRE),
    ]
    for r, s in zip(runs, resumes, strict=True):
        par = {m["metric"]: m for m in s["metriques"]}
        cellules = []
        for m in ORDRE:
            x = par.get(m)
            cellules.append(
                "—" if x is None else f"{_pc(x['mean'])} [{_pc(x['low'])}–{_pc(x['high'])}] (n={x['n']})"
            )
        lignes.append(f"| {r['provider']}:{r['model']} | {r['prompt_id']} | " + " | ".join(cellules) + " |")

    notes = {r["id"]: run_scores(store, r["id"], cases) for r in runs}
    lignes += [
        "",
        "## Sur les cas communs à tous les runs",
        "",
        "Seuls les couples (cas, métrique) notés dans chaque run comptent : la comparaison porte sur les mêmes questions.",
        "",
        "| Cible | Prompt | " + " | ".join(NOMS[m] for m in ORDRE) + " |",
        "|---|---|" + "---|" * len(ORDRE),
    ]
    communs = set.intersection(*(set(n) for n in notes.values()))
    for r in runs:
        cellules = []
        for m in ORDRE:
            valeurs = [v for (cid, met), v in notes[r["id"]].items() if met == m and (cid, met) in communs]
            if not valeurs:
                cellules.append("—")
                continue
            bas, haut = mean_ci(valeurs)
            cellules.append(f"{_pc(sum(valeurs) / len(valeurs))} [{_pc(bas)}–{_pc(haut)}] (n={len(valeurs)})")
        lignes.append(f"| {r['provider']}:{r['model']} | {r['prompt_id']} | " + " | ".join(cellules) + " |")

    suites = sorted({c.suite for c in cases})
    lignes += [
        "",
        "## Exactitude par suite",
        "",
        "| Cible | Prompt | " + " | ".join(suites) + " |",
        "|---|---|" + "---|" * len(suites),
    ]
    for r, s in zip(runs, resumes, strict=True):
        ps = s["par_suite"]
        lignes.append(
            f"| {r['model']} | {r['prompt_id']} | "
            + " | ".join(_pc(ps.get(su, {}).get("accuracy")) for su in suites)
            + " |"
        )

    lignes += [
        "",
        "## Effet du prompt (comparaison appariée sur les mêmes cas)",
        "",
        "Gain en points, positif = mieux, avec IC 95 % bootstrap apparié et p de McNemar exact. Ce tableau "
        "contient de nombreux tests : à 5 %, environ un sur vingt sort « significatif » par hasard. Un effet "
        "n'est établi que si p reste petit après correction (Holm) et si l'IC exclut 0.",
        "",
        "| Cible | De → à | Métrique | n | Gain | IC 95 % | Bascules −/+ | p |",
        "|---|---|---|---|---|---|---|---|",
    ]
    suite_de = {c.id: c.suite for c in cases}
    par_modele: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in runs:
        par_modele[(r["provider"], r["model"])].append(r)
    for (provider, model), groupe in sorted(par_modele.items()):
        groupe.sort(key=lambda r: r["prompt_id"])
        for a, b in pairwise(groupe):
            cmp = compare(
                run_scores(store, a["id"], cases, humains=False),
                run_scores(store, b["id"], cases, humains=False),
                suite_de,
            )
            for m, c in cmp.metrics.items():
                lignes.append(
                    f"| {provider}:{model} | {a['prompt_id']} → {b['prompt_id']} | {NOMS[m.value]} | {c.n} | "
                    f"{_pts(c.gain)} | [{_pts(c.gain_low)} ; {_pts(c.gain_high)}] | {c.lost}/{c.gained} | "
                    f"{c.p_value:.3f} |"
                )

    lignes += [
        "",
        "## Observabilité de la cible",
        "",
        "Appels réels seulement (les réponses rejouées depuis le cache sont exclues des latences).",
        "",
        "| Cible | Prompt | Appels | Erreurs | p50 | p95 | Jetons sortie |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        for t in traces_summary(store, r["id"]):
            if t["kind"] != "target":
                continue
            p50 = "—" if t["p50_ms"] is None else f"{t['p50_ms'] / 1000:.1f} s"
            p95 = "—" if t["p95_ms"] is None else f"{t['p95_ms'] / 1000:.1f} s"
            lignes.append(
                f"| {r['model']} | {r['prompt_id']} | {t['appels']} | {t['erreurs']} | {p50} | {p95} | "
                f"{t['tokens_sortie']} |"
            )
    return "\n".join(lignes) + "\n"
