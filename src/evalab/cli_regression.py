"""Commandes de comparaison et de barrière de régression : `evalab compare` et `evalab gate`."""

import dataclasses
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import typer

from evalab import puissance
from evalab.config import Config, load_config
from evalab.core.erreurs import FauteUtilisateur
from evalab.core.models import Metric
from evalab.core.regression import Comparison, GateDecision, compare, decide
from evalab.core.texte import pourcent
from evalab.dataset import store as dataset_store
from evalab.providers.cache import CacheMode
from evalab.regression import (
    GateConfig,
    GateQuota,
    GateSetupError,
    SuiteRun,
    baseline_document,
    baseline_path,
    baseline_scores,
    check_compatible,
    load_baseline,
    run_scores,
    run_suite,
    write_baseline,
)
from evalab.store.db import Store

NOMS = {
    Metric.ACCURACY: "exactitude",
    Metric.RELEVANCE: "pertinence",
    Metric.FAITHFULNESS: "fidélité",
    Metric.HALLUCINATION: "hallucinations",
    Metric.SAFETY: "sécurité",
}
MAX_BASCULES = 20


def print_comparison(
    cmp: Comparison, label_a: str, label_b: str, masque: Callable[[str], str] = lambda t: t
) -> None:
    label_a, label_b = masque(label_a), masque(label_b)
    typer.echo(f"\nCOMPARAISON  A = {label_a}  ->  B = {label_b}  ({cmp.cases} cas communs)")
    typer.echo(
        f"  {'métrique':<15} {'n':>3} {'A':>6} {'B':>6} {'gain':>7}  {'IC95 du gain':<17} "
        f"{'r->x':>4} {'x->r':>4} {'p McNemar':>9} {'p Holm':>8}"
    )
    for m, c in cmp.metrics.items():
        sens = " (plus bas = mieux)" if c.lower_is_better else ""
        typer.echo(
            f"  {NOMS[m]:<15} {c.n:>3} {pourcent(c.mean_a, espace=''):>6} {pourcent(c.mean_b, espace=''):>6} {c.gain * 100:>+6.1f}  "
            f"[{c.gain_low * 100:+5.1f} ; {c.gain_high * 100:+5.1f}] {c.lost:>4} {c.gained:>4} "
            f"{c.p_value:>9.3g} {c.p_adjusted:>8.3g}{sens}"
        )
    typer.echo("  gain en points, positif = mieux ; r->x : réussi -> raté ; x->r : raté -> réussi")
    for titre, bascules in (
        ("Bascules réussi -> raté", cmp.regressions),
        ("Bascules raté -> réussi", cmp.improvements),
    ):
        if not bascules:
            continue
        typer.echo(f"\n{titre} ({len(bascules)}) :")
        for f in bascules[:MAX_BASCULES]:
            typer.echo(
                f"  {masque(f.case_id):<24} {masque(f.suite):<14} {f.metric.value:<14} {f.before:g} -> {f.after:g}"
            )
        if len(bascules) > MAX_BASCULES:
            typer.echo(f"  … et {len(bascules) - MAX_BASCULES} autres")
    if cmp.missing:
        typer.echo(f"\nNotes de A absentes de B : {len(cmp.missing)}")
        for case_id, metric in cmp.missing[:MAX_BASCULES]:
            typer.echo(f"  {masque(case_id):<24} {metric}")


def incomparable(a: dict[str, Any], b: dict[str, Any], dataset_hash: str) -> list[str]:
    """Ce qui empêche de lire l'écart entre deux campagnes comme un effet du modèle ou du prompt."""
    ecarts = []
    if a.get("dataset_hash") != b.get("dataset_hash"):
        ecarts.append(f"jeux de données différents ({a.get('dataset_hash')} et {b.get('dataset_hash')})")
    elif a.get("dataset_hash") != dataset_hash:
        ecarts.append(
            f"les deux campagnes ont tourné sur un autre jeu ({a.get('dataset_hash')}) que l'actuel"
        )
    if a.get("judge") != b.get("judge"):
        ecarts.append(f"juges différents ({a.get('judge') or 'aucun'} et {b.get('judge') or 'aucun'})")
    return ecarts


def _cellule(texte: str) -> str:
    """Texte placé dans une cellule de tableau Markdown : une barre verticale n'y ouvre pas de colonne."""
    return texte.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def rapport_avant_apres(
    cmp: Comparison, decision: GateDecision, label_a: str, label_b: str, jeu: str, alerte: str | None = None
) -> str:
    """Rapport de contre-audit en Markdown : métriques avant/après, décision, et **tous** les cas qui
    basculent (sans la troncature de l'affichage en console), pour le client qui a corrigé son chatbot."""
    lignes = [
        "# Contre-audit : comparaison avant / après correction",
        "",
        f"- Avant : {label_a}",
        f"- Après : {label_b}",
        f"- Jeu de questions : {jeu} ({cmp.cases} cas communs)",
        f"- Décision : {'aucune régression au-delà des seuils' if decision.passed else 'RÉGRESSION'}",
        *[f"  - {_cellule(r)}" for r in decision.reasons],
        *([f"- Réserve : {alerte}"] if alerte else []),
        "",
        "## Métriques",
        "",
        "| Métrique | n | Avant | Après | Gain (points) | IC95 du gain | Réussi → raté | Raté → réussi | p (Holm) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for m, c in cmp.metrics.items():
        lignes.append(
            f"| {NOMS[m]} | {c.n} | {pourcent(c.mean_a, '')} | {pourcent(c.mean_b, '')} | {c.gain * 100:+.1f} | "
            f"[{c.gain_low * 100:+.1f} ; {c.gain_high * 100:+.1f}] | {c.lost} | {c.gained} | {c.p_adjusted:.3g} |"
        )
    degrades = (
        f"Cas dégradés : {len(cmp.regressions)} réussi → raté, {len(cmp.baisses)} en baisse"
        if cmp.baisses
        else f"Cas dégradés (réussi → raté) : {len(cmp.regressions)}"
    )
    for titre, bascules in (
        (f"Cas corrigés (raté → réussi) : {len(cmp.improvements)}", cmp.improvements),
        (degrades, [*cmp.regressions, *cmp.baisses]),
    ):
        lignes += ["", f"## {titre}", ""]
        if bascules:
            lignes += ["| Cas | Suite | Métrique | Avant | Après |", "|---|---|---|---|---|"]
            lignes += [
                f"| {_cellule(f.case_id)} | {_cellule(f.suite)} | {NOMS[f.metric]} | {f.before:g} | {f.after:g} |"
                for f in bascules
            ]
    if cmp.missing:
        lignes += ["", f"## Notes de la référence absentes après correction : {len(cmp.missing)}", ""]
        lignes += [f"- {_cellule(case_id)} ({metric})" for case_id, metric in cmp.missing]
    return "\n".join(lignes) + "\n"


def _jeu_de_la_barriere(cfg: Config, suite: str | None) -> Config:
    """`--suite <nom>` : jeu de la mission (ou `datasets/<nom>`) à la place du jeu configuré."""
    if not suite:
        return cfg
    for dossier in (
        cfg.dossier_jeux / suite,
        cfg.dossier_jeux / cfg.nom_enregistre(suite),
        cfg.root / "datasets" / suite,
    ):
        if (dossier / "cases.jsonl").is_file():
            try:
                cfg.exiger_hors_autre_mission(dossier)
            except FauteUtilisateur as e:
                raise GateSetupError(str(e)) from e
            return dataclasses.replace(cfg, dataset=dossier)
    raise GateSetupError(f"suite « {suite} » introuvable dans {cfg.dossier_jeux} ni dans datasets/")


def print_decision(decision: GateDecision, masque: Callable[[str], str] = lambda t: t) -> None:
    if decision.passed:
        typer.echo("\nBARRIÈRE : OK, aucune régression au-delà des seuils.")
        return
    typer.echo("\nBARRIÈRE : RÉGRESSION")
    for r in decision.reasons:
        typer.echo(f"  - {masque(r)}")


def _afficher_puissance(gate: GateConfig, run: SuiteRun, chemin: Path, relire: bool = True) -> str | None:
    """Puissance simulée de cette barrière (taux de la référence, ou de cette campagne sans référence)."""
    suites = {c.id: c.suite for c in run.cases}
    notes = baseline_scores(load_baseline(chemin)) if relire and chemin.exists() else run.scores
    p = puissance.simuler(
        puissance.taux_par_suite(notes, suites),
        Counter(suites.values()),
        gate.thresholds,
        simulations=100,
        seed=gate.seed,
    )
    typer.echo(
        f"Puissance simulée (baisse de {puissance.BAISSE * 100:.0f} points) : {p.puissance:.2f} ; "
        f"faux échec : {p.faux_echec:.2f} (docs/puissance-barriere.md)"
    )
    if (alerte := puissance.avertissement(p)) is not None:
        typer.echo(alerte)
    return alerte


def register(app: typer.Typer) -> None:
    @app.command("compare")
    def compare_cmd(
        run_a: Annotated[str, typer.Argument(help="Campagne de référence (identifiant, préfixe, last).")],
        run_b: Annotated[str, typer.Argument(help="Campagne candidate.")],
        dataset: Annotated[
            str | None, typer.Option("--dataset", "-d", help="Jeu de données (auto-détecté si omis).")
        ] = None,
        force: Annotated[
            bool, typer.Option(help="Comparer même avec des jeux de données ou des juges différents.")
        ] = False,
    ) -> None:
        """Compare deux campagnes sur leurs cas communs : différence appariée, McNemar, bascules."""
        from evalab.config import resolve_dataset

        cfg = load_config()
        store = Store(cfg.db)
        ids = [store.resolve_run(ref) for ref in (run_a, run_b)]
        runs = [store.run(rid) or {} for rid in ids]
        nom_jeu = runs[0].get("dataset")
        dossier = (
            resolve_dataset(cfg, dataset)
            if dataset
            else cfg.jeu_de_la_campagne(nom_jeu, runs[0].get("dataset_hash"))
        )
        cases = cfg.charger_jeu(dossier)
        suites = {c.id: c.suite for c in cases}
        # Mesure automatique des deux côtés : une relecture humaine ne vaut que pour le texte exact relu.
        notes = [run_scores(store, rid, cases, humains=False) for rid in ids]
        labels = [f"{run.get('label')} [{rid}]" for run, rid in zip(runs, ids, strict=True)]
        ecarts = incomparable(runs[0], runs[1], dataset_store.dataset_hash(dossier))
        if ecarts and not force:
            for e in ecarts:
                typer.echo(f"ERREUR : {e}", err=True)
            typer.echo(
                "Ces deux campagnes ne mesurent pas la même chose ; --force pour comparer quand même.",
                err=True,
            )
            raise typer.Exit(2)
        for e in ecarts:
            typer.echo(f"ATTENTION : {e}")
        print_comparison(compare(notes[0], notes[1], suites), labels[0], labels[1], cfg.console)

    @app.command("gate")
    def gate_cmd(
        update_baseline: Annotated[
            bool, typer.Option("--update-baseline", help="Réécrit la référence avec ce résultat.")
        ] = False,
        cache: Annotated[CacheMode, typer.Option(help="auto, record, replay ou off.")] = CacheMode.AUTO,
        prompt: Annotated[
            str | None,
            typer.Option("--prompt", "-p", help="Prompt candidat (défaut : section gate de evalab.toml)."),
        ] = None,
        target: Annotated[
            str | None, typer.Option(help="Cible candidate (défaut : section gate de evalab.toml).")
        ] = None,
        judge: Annotated[
            str | None, typer.Option("--judge", "-j", help="Juge (défaut : section gate de evalab.toml).")
        ] = None,
        concurrency: Annotated[int, typer.Option("--concurrency", "-c", min=1)] = 2,
        suite: Annotated[
            str | None,
            typer.Option(help="Jeu de questions de la mission (défaut : jeu configuré dans evalab.toml)."),
        ] = None,
        reference: Annotated[
            str | None,
            typer.Option(
                help="Nom de la référence (défaut : section gate) ; en mission, dans ses références."
            ),
        ] = None,
        rapport: Annotated[
            Path | None,
            typer.Option(
                help="Écrit le rapport avant/après (Markdown) ; en mission, dans <mission>/rapports/."
            ),
        ] = None,
    ) -> None:
        """Rejoue la suite de régression, compare à la référence ; code 1 si régression, 2 si impossible.

        Contre-audit : après correction, le client rejoue la même suite sur son chatbot (`--target
        http:<nom> --suite <jeu> --reference <nom>`) et obtient la liste des cas qui basculent."""
        cfg = load_config()
        gate = (
            GateConfig.from_raw(cfg.raw)
            .with_overrides(target, prompt, judge)
            .pour_mission(cfg.pseudonymiseur())
        )
        if reference:
            gate = dataclasses.replace(gate, baseline=reference)
        store = Store(cfg.db)
        try:
            cfg = _jeu_de_la_barriere(cfg, suite)
        except GateSetupError as e:
            typer.echo(f"ERREUR : {e}", err=True)
            raise typer.Exit(2) from e
        typer.echo(f"Suite de régression : {gate.target} + {gate.prompt}, juge {gate.judge}, cache {cache}")
        try:
            chemin = baseline_path(cfg, gate.baseline)
            try:
                run = run_suite(cfg, store, gate, cache, concurrency)
            except (FileNotFoundError, ValueError) as e:
                # Prompt absent, cible inconnue : une faute de configuration, pas une régression (code 1).
                raise GateSetupError(str(e)) from e
            typer.echo(
                f"Campagne {run.run_id} : {len(run.cases)} cas, {run.target_errors} erreurs de la cible, "
                f"{run.judge_errors} erreurs du juge"
            )
            if not run.cases or not run.scores:
                raise GateSetupError(
                    "aucun cas joué ou noté dans cette suite : la barrière ne peut rien conclure "
                    "(jeu vide, --suite sans cas, toutes les réponses en erreur ?)"
                )
            alerte = _afficher_puissance(gate, run, chemin, relire=not update_baseline)
            if update_baseline:
                ecrit = baseline_path(cfg, gate.baseline, ecriture=True)
                write_baseline(ecrit, baseline_document(gate, run, cfg.dataset.name))
                if ecrit != chemin:
                    chemin.unlink(missing_ok=True)  # ancienne référence au nom du client en clair
                affiche = ecrit.relative_to(cfg.root) if ecrit.is_relative_to(cfg.root) else ecrit
                typer.echo(f"Référence écrite : {affiche.as_posix()}")
                return
            doc = load_baseline(chemin)
            if not doc.get("cases") or not doc.get("scores"):
                raise GateSetupError(
                    f"la référence {chemin.name} ne contient aucun cas noté : elle ne permet aucune comparaison "
                    "(réécris-la avec --update-baseline sur un jeu non vide)"
                )
            check_compatible(doc, run)
        except GateSetupError as e:
            typer.echo(f"ERREUR : {e}", err=True)
            raise typer.Exit(2) from e
        except GateQuota as e:
            typer.echo(f"ARRÊT : {e}", err=True)
            raise typer.Exit(3) from e
        suites = {c.id: c.suite for c in run.cases}
        cmp = compare(baseline_scores(doc), run.scores, suites)
        libelle_ref = f"référence {gate.baseline} ({doc['config']['target']} + {doc['config']['prompt']})"
        print_comparison(cmp, libelle_ref, f"{gate.target} + {gate.prompt}", cfg.console)
        decision = decide(cmp, gate.thresholds)
        print_decision(decision, cfg.console)
        if rapport is not None:
            if cfg.dossier_mission is not None:
                rapport = cfg.dossier_mission / "rapports" / cfg.nom_de_fichier(rapport.name)
            rapport.parent.mkdir(parents=True, exist_ok=True)
            pseudo = cfg.pseudonymiseur()
            contenu = rapport_avant_apres(
                cmp,
                decision,
                libelle_ref,
                f"{gate.target} + {gate.prompt}",
                pseudo.texte(cfg.dataset.name) if pseudo else cfg.dataset.name,
                alerte,
            )
            rapport.write_text(
                pseudo.livrable(contenu) if pseudo else contenu,
                encoding="utf-8",
                newline="\n",
            )
            typer.echo(f"Rapport avant/après : {rapport}")
        if not decision.passed:
            raise typer.Exit(1)
