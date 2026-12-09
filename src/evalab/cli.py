"""Point d'entrée en ligne de commande : `evalab --help`."""

import subprocess
from typing import Annotated

import typer

from evalab import __version__
from evalab.config import Config, load_config
from evalab.core.models import ResultStatus
from evalab.core.selection import select_cases
from evalab.core.stats import percentile
from evalab.dataset import store as dataset_store
from evalab.prompts import load_prompt
from evalab.providers.cache import CacheMode
from evalab.providers.factory import make_provider, parse_target
from evalab.runner import execute
from evalab.store.db import Store

app = typer.Typer(help="Évaluer des chatbots : jeux de questions, LLM juge, régressions, observabilité.")
dataset_app = typer.Typer(help="Construire et inspecter le jeu de données.")
app.add_typer(dataset_app, name="dataset")


def _cfg() -> Config:
    return load_config()


def _git_sha(cfg: Config) -> str | None:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=cfg.root, capture_output=True, text=True, check=False
        )
    except OSError:
        return None
    return res.stdout.strip() or None


@app.callback()
def principal() -> None:
    """Évaluer des chatbots : jeux de questions, LLM juge, régressions, observabilité."""


@app.command()
def version() -> None:
    """Affiche la version."""
    print(f"evalab {__version__}")


@dataset_app.command("build")
def dataset_build() -> None:
    """Génère le jeu de données (déterministe) dans le dossier configuré."""
    cfg = _cfg()
    cases = dataset_store.build(cfg.dataset)
    print(f"{len(cases)} cas écrits dans {cfg.dataset} (empreinte {dataset_store.dataset_hash(cfg.dataset)})")


@dataset_app.command("stats")
def dataset_stats() -> None:
    """Compte les cas par suite."""
    cfg = _cfg()
    for suite, n in dataset_store.stats(dataset_store.load(cfg.dataset)).items():
        print(f"{suite:<15} {n:>5}")


Suites = Annotated[list[str] | None, typer.Option("--suite", "-s", help="Suite(s) à garder.")]


@app.command()
def run(
    target: Annotated[
        str, typer.Argument(help="fournisseur:modèle, ex. ollama:qwen2.5:3b, gemini:gemini-3.5-flash")
    ],
    prompt: Annotated[
        str, typer.Option("--prompt", "-p", help="Identifiant du prompt système.")
    ] = "assistant-v1",
    suite: Suites = None,
    per_suite: Annotated[int | None, typer.Option(help="Au plus N cas par suite (tirage fixe).")] = None,
    concurrency: Annotated[int, typer.Option("--concurrency", "-c")] = 2,
    cache: Annotated[CacheMode, typer.Option(help="auto, record, replay ou off.")] = CacheMode.AUTO,
    label: Annotated[str | None, typer.Option(help="Nom lisible de la campagne.")] = None,
) -> None:
    """Pose les questions à une cible et enregistre réponses et traces."""
    cfg = _cfg()
    provider_name, model = parse_target(target)
    system = load_prompt(cfg.prompts, prompt)
    cases = select_cases(dataset_store.load(cfg.dataset), suite, per_suite)
    provider = make_provider(provider_name, model, cfg.cassettes, cache)
    store = Store(cfg.db)
    run_id = store.create_run(
        label=label or f"{target}+{prompt}",
        provider=provider_name,
        model=model,
        prompt_id=prompt,
        prompt_version=system.version,
        dataset=cfg.dataset.name,
        dataset_hash=dataset_store.dataset_hash(cfg.dataset),
        judge=None,
        git_sha=_git_sha(cfg),
        config={"suites": suite, "per_suite": per_suite, "cache": cache},
    )
    print(f"Campagne {run_id} : {len(cases)} cas sur {target} avec le prompt {prompt} ({system.version})")

    def progres(i: int, n: int) -> None:
        if i % 10 == 0 or i == n:
            print(f"  {i}/{n}")

    outcomes = execute(store, run_id, cases, provider, model, system, cfg.dataset, concurrency, progres)
    store.finish_run(run_id)
    compte = {s: sum(1 for o in outcomes if o.status == s) for s in ResultStatus}
    print(
        f"Terminé : {compte[ResultStatus.OK]} ok, {compte[ResultStatus.ERROR]} erreurs, "
        f"{compte[ResultStatus.SKIPPED]} ignorés."
    )
    _print_traces(store, run_id)


@app.command()
def runs(limit: Annotated[int, typer.Option("--limit", "-n")] = 20) -> None:
    """Liste les dernières campagnes."""
    store = Store(_cfg().db)
    for r in store.query("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)):
        print(f"{r['id']}  {r['status']:<8} {r['label']:<45} juge={r['judge'] or '-'}")


@app.command()
def traces(
    run_ref: Annotated[str, typer.Argument(help="Identifiant, préfixe ou « last ».")] = "last",
) -> None:
    """Résumé d'observabilité d'une campagne : latences, tokens, coût, erreurs."""
    store = Store(_cfg().db)
    _print_traces(store, store.resolve_run(run_ref))


def _print_traces(store: Store, run_id: str) -> None:
    for kind in ("target", "judge"):
        spans = store.query("SELECT * FROM spans WHERE run_id=? AND kind=?", (run_id, kind))
        if not spans:
            continue
        lat = [s["latency_ms"] for s in spans if not s["cached"] and s["status"] == "ok"]
        erreurs = sum(1 for s in spans if s["status"] == "error")
        cache = sum(1 for s in spans if s["cached"])
        p50 = f"{percentile(lat, 50):.0f}" if lat else "-"
        p95 = f"{percentile(lat, 95):.0f}" if lat else "-"
        print(
            f"  [{kind}] {len(spans)} appels, {erreurs} erreurs, {cache} rejoués ; latence p50 {p50} ms, "
            f"p95 {p95} ms ; tokens {sum(s['input_tokens'] for s in spans)} entrée / "
            f"{sum(s['output_tokens'] for s in spans)} sortie ; coût estimé ${sum(s['cost_usd'] for s in spans):.4f}"
        )


@app.command()
def show(
    run_ref: Annotated[str, typer.Argument(help="Identifiant, préfixe ou « last ».")] = "last",
    limit: Annotated[int, typer.Option("--limit", "-n")] = 10,
) -> None:
    """Affiche quelques réponses d'une campagne."""
    store = Store(_cfg().db)
    run_id = store.resolve_run(run_ref)
    rows = store.query("SELECT * FROM results WHERE run_id=? ORDER BY case_id LIMIT ?", (run_id, limit))
    for r in rows:
        texte = (r["response"] or r["error"] or "").replace("\n", " ")[:120]
        print(f"{r['case_id']:<22} {r['status']:<8} {texte}")


if __name__ == "__main__":
    app()
