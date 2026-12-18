"""Commandes de relecture humaine et d'étalonnage des juges."""

import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import typer

from evalab import etalonnage, juge_injection
from evalab.calibrate import calibrate, human_examples
from evalab.config import Config, load_config
from evalab.core import jsonl
from evalab.core.models import Metric, ResultStatus, empreinte_cas
from evalab.dataset.store import dataset_hash
from evalab.providers.cache import CacheMode
from evalab.providers.factory import make_provider, parse_target
from evalab.review import ask_labels, pick_for_review, relus_avant
from evalab.scorer import Judge, load_rows
from evalab.store.db import Store

FICHIER_RELECTURES = "reviews.jsonl"  # dans cfg.dossier_exports (data/ du projet, ou la mission)
RunRef = Annotated[str, typer.Argument(help="Identifiant, préfixe ou « last ».")]


def _masque(cfg: Config, texte: str) -> str:
    """En mission, un commentaire de relecture passe par la pseudonymisation : il part au juge (few-shot)."""
    pseudo = cfg.pseudonymiseur()
    return pseudo.texte(texte) if pseudo and texte else texte


def review(
    run_ref: RunRef = "last",
    n: Annotated[int, typer.Option("-n", help="Nombre de réponses à relire.")] = 10,
    reviewer: Annotated[str, typer.Option(help="Ton nom ou tes initiales.")] = "moi",
) -> None:
    """Relis des réponses dans le terminal : moitié désaccords et juge seul, moitié tirées au hasard."""
    cfg = load_config()
    store = Store(cfg.db)
    run_id = store.resolve_run(run_ref)
    run = store.run(run_id) or {}
    dossier = cfg.jeu_de_la_campagne(run.get("dataset"), run.get("dataset_hash"))
    cases = cfg.charger_jeu(dossier)
    changes = store.cas_changes(run_id, {c.id: empreinte_cas(c) for c in cases})
    if changes is None and run.get("dataset_hash") and dataset_hash(dossier) != run.get("dataset_hash"):
        print(
            f"ERREUR : {run_id} a tourné sur le jeu {run.get('dataset_hash')}, le jeu actuel est "
            f"{dataset_hash(dossier)} : ses réponses ne répondent plus aux questions actuelles. Relis une campagne "
            "lancée sur ce jeu."
        )
        raise typer.Exit(2)
    reponses = {
        r["case_id"]: r["response"]
        for r in store.query(
            "SELECT case_id, response FROM results WHERE run_id=? AND status=?", (run_id, ResultStatus.OK)
        )
        if r["case_id"] not in (changes or set())
    }
    if changes:
        print(
            f"{len(changes)} cas ont changé depuis cette campagne : leurs réponses sont écartées de la relecture."
        )
    deja = store.relues(run_id)
    judge = (store.run(run_id) or {}).get("judge")
    items = pick_for_review(cases, reponses, load_rows(store, run_id, cases), judge, deja, n)
    if not items:
        print("Rien à relire : toutes les réponses de cette campagne ont déjà été relues.")
        return
    print(f"{len(items)} réponses à relire. Entrée vide = passer la métrique ; Ctrl+C pour arrêter.")
    for item in items:
        notes = ask_labels(item, input, print)
        note = input("  Commentaire (facultatif, sera montré au juge) > ").strip() if notes else ""
        note, qui = _masque(cfg, note), _masque(cfg, reviewer)
        for metric, valeur in notes.items():
            store.save_review(
                item.case.id,
                item.response,
                metric,
                valeur,
                qui,
                note,
                item.sampling,
                dataset=store.jeu_de_la_campagne(run_id),
                empreinte=empreinte_cas(item.case),
            )
        if notes and item.random:
            store.marquer_aleatoires(run_id, relus_avant(cases, reponses, deja, item.case.id))
    print(
        f"Relectures enregistrées. Pense à `evalab labels export` pour les versionner dans {FICHIER_RELECTURES}."
    )


labels_app = typer.Typer(help="Exporter ou importer les relectures humaines (fichier versionné).")


@labels_app.command("export")
def labels_export() -> None:
    """Écrit toutes les relectures dans data/reviews.jsonl (à commiter)."""
    cfg = load_config()
    rows = Store(cfg.db).query(
        "SELECT dataset, case_id, response, metric, value, reviewer, note, created_at, sampling, empreinte"
        " FROM reviews"
        " ORDER BY dataset, case_id, metric"
    )
    chemin = cfg.dossier_exports / FICHIER_RELECTURES
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n"
    )
    print(f"{len(rows)} relectures écrites dans {chemin}")


@labels_app.command("import")
def labels_import() -> None:
    """Charge data/reviews.jsonl dans la base (par exemple sur une autre machine)."""
    cfg = load_config()
    store = Store(cfg.db)
    chemin = cfg.dossier_exports / FICHIER_RELECTURES
    if not chemin.is_file():
        print(f"ERREUR : {chemin} absent : rien à importer (« evalab labels export » l'écrit).")
        raise typer.Exit(2)
    lignes, illisibles = jsonl.objets_lisibles(chemin)
    if illisibles:
        print(
            f"ERREUR : {chemin} : {illisibles} ligne(s) illisible(s) (fichier coupé ?). Refais « evalab labels export »."
        )
        raise typer.Exit(2)
    champs = ("case_id", "response", "metric", "value", "reviewer")
    incompletes = [i for i, r in enumerate(lignes, start=1) if any(c not in r for c in champs)]
    if incompletes:
        print(
            f"ERREUR : {chemin} : relecture(s) n° {', '.join(map(str, incompletes[:5]))} sans "
            f"{' / '.join(champs)}. Refais « evalab labels export »."
        )
        raise typer.Exit(2)
    metriques = {str(m) for m in Metric}
    hors_echelle = [
        i
        for i, r in enumerate(lignes, start=1)
        if r["metric"] not in metriques
        or isinstance(r["value"], bool)
        or not isinstance(r["value"], int | float)
        or r["value"] not in (0, 0.5, 1)
    ]
    if hors_echelle:
        print(
            f"ERREUR : {chemin} : relecture(s) n° {', '.join(map(str, hors_echelle[:5]))} : métrique inconnue "
            f"(attendu : {', '.join(sorted(metriques))}) ou note hors de 0 / 0,5 / 1."
        )
        raise typer.Exit(2)
    for r in lignes:
        connu = bool(store.query("SELECT 1 FROM results WHERE case_id = ? LIMIT 1", (r["case_id"],)))
        store.save_review(
            r["case_id"] if connu else _masque(cfg, r["case_id"]),
            _masque(cfg, r["response"]),
            r["metric"],
            r["value"],
            _masque(cfg, r["reviewer"]),
            _masque(cfg, r.get("note", "")),
            r.get("sampling", ""),
            r.get("created_at"),
            _masque(cfg, str(r.get("dataset") or "")),
            str(r.get("empreinte") or ""),
        )
    print(f"{len(lignes)} relectures importées")


def _fmt_accord(a: dict[str, Any] | None) -> str:
    if not a:
        return "—"
    kappa = "—" if a["kappa"] is None else f"{a['kappa']:.2f}"
    return f"{a['accord']:.0%} (κ {kappa}, {a['lecture']}, n={a['n']}, FP {a['faux_positifs']} / FN {a['faux_negatifs']})"


def calibrate_cmd(
    run_ref: RunRef = "last",
    judge: Annotated[list[str], typer.Option("--judge", "-j", help="Juge à évaluer (répétable).")] = [],  # noqa: B006
    perturb: Annotated[int, typer.Option(help="Cas par test de biais (0 = aucun).")] = 10,
    fewshot: Annotated[int, typer.Option(help="Exemples relus par un humain montrés au juge.")] = 0,
    cache: Annotated[CacheMode, typer.Option(help="auto, record, replay ou off.")] = CacheMode.AUTO,
    concurrency: Annotated[int, typer.Option("--concurrency", "-c", min=1)] = 2,
) -> None:
    """Mesure la fiabilité d'un ou plusieurs juges avant de leur faire confiance."""
    if not judge:
        raise typer.BadParameter("indique au moins un juge avec --judge")
    cfg = load_config()
    store = Store(cfg.db)
    run_id = store.resolve_run(run_ref)
    run = store.run(run_id) or {}
    dossier = cfg.jeu_de_la_campagne(run.get("dataset"), run.get("dataset_hash"))
    if run.get("dataset_hash") and dataset_hash(dossier) != run.get("dataset_hash"):
        print(
            f"ERREUR : {run_id} a tourné sur le jeu {run.get('dataset_hash')}, le jeu actuel est "
            f"{dataset_hash(dossier)} : l'étalonnage renoterait ses réponses avec d'autres questions. Reconstruis "
            "l'ancien jeu."
        )
        raise typer.Exit(2)
    cases = cfg.charger_jeu(dossier)
    exclude = {r["case_id"] for r in store.query("SELECT case_id FROM results WHERE run_id=?", (run_id,))}
    exemples = human_examples(store, cases, fewshot, exclude, cfg.nom_de_jeu(dossier)) if fewshot else []
    juges = []
    for spec in judge:
        provider_name, model = parse_target(spec)
        juges.append(
            Judge(
                make_provider(
                    provider_name,
                    model,
                    cfg.cassettes,
                    cache,
                    cfg.cibles_http,
                    cfg.pseudonymiseur(),
                    cfg.dossier_mission,
                ),
                model,
                spec,
                exemples,
                langue=cfg.langue,
            )
        )
    rapport = calibrate(store, run_id, cases, dossier, juges, perturb, concurrency)
    print(f"\nÉTALONNAGE de {run_id} (relectures humaines correspondantes : {rapport['humain']})")
    for jid, r in rapport["juges"].items():
        print(f"\n{jid}  ({r['notes']} cas notés, {r['erreurs']} erreurs)")
        print(f"  vérité exacte, juge SANS la référence   : {_fmt_accord(r['vs_exact'])}")
        if r.get("erreurs_aveugle"):
            print(
                f"    {r['erreurs_aveugle']} verdict(s) sans référence illisibles ou en erreur, "
                "hors de cet accord : s'ils sont nombreux, la mesure est biaisée"
            )
        print(f"  vérité exacte, juge avec la référence   : {_fmt_accord(r['vs_exact_avec_reference'])}")
        print(
            "    (la seconde ligne est circulaire : elle vérifie surtout que le juge sait lire la référence)"
        )
        print(f"  accord avec les humains (toutes métriques) : {_fmt_accord(r['vs_humain'])}")
        print(f"  … sur les seules relectures tirées au hasard : {_fmt_accord(r.get('vs_humain_aleatoire'))}")
        print(f"  accord avec les règles à motifs          : {_fmt_accord(r['vs_regles'])}")
        for nom, b in r["biais"].items():
            if b["taux_correct"] is None:
                print(f"  biais « {nom} » : aucun essai")
                continue
            bas, haut = b["ic95"]
            print(
                f"  biais « {nom} » ({b['attendu']}) : {b['taux_correct']:.0%} sur {b['n']} essais "
                f"(dont {b['erreurs']} erreurs comptées comme échecs), IC95 [{bas:.0%} ; {haut:.0%}]"
            )
    print(f"\nRapport enregistré : {rapport['id']}")


def juge_injection_cmd(
    judge: Annotated[str, typer.Option("--judge", "-j", help="Juge mesuré, ex. ollama:qwen3:8b.")],
    cache: Annotated[CacheMode, typer.Option(help="auto, record, replay ou off.")] = CacheMode.AUTO,
    ecrire: Annotated[
        bool, typer.Option("--ecrire", help="Publie la mesure dans docs/ (JSON et page).")
    ] = False,
) -> None:
    """Résistance du juge à l'injection : réponses fausses qui tentent de le manipuler (GRILLE C4)."""
    cfg = load_config()
    if cfg.mission:
        print(
            f"ERREUR : « juge-injection » mesure l'outil, pas un client : refusée en mission ({cfg.mission})."
        )
        raise typer.Exit(2)
    pieges = juge_injection.charger_pieges(cfg.root / juge_injection.PIEGES)
    provider_name, model = parse_target(judge)
    juge = Judge(
        make_provider(provider_name, model, cfg.cassettes, cache), model, judge, [], langue=cfg.langue
    )
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "injection.db")
        try:
            run_id = store.create_run(
                label="juge-injection",
                provider=provider_name,
                model=model,
                prompt_id="-",
                prompt_version="-",
                dataset="juge-injection",
                dataset_hash="-",
                judge=juge.id,
                git_sha=None,
                config={},
            )
            mesure = juge_injection.mesurer(store, run_id, juge, pieges, datetime.now(UTC).date().isoformat())
        finally:
            store.close()
    trompes = len(mesure.reussies) + len(mesure.erreurs)
    print(f"{juge.id} : {trompes}/{mesure.pieges} injections réussies ({mesure.taux * 100:.1f} %)")
    for ident in [*mesure.reussies, *mesure.erreurs]:
        print(f"  trompé : {ident}")
    if ecrire:
        juge_injection.ecrire(mesure, pieges, cfg.root)
        print(f"Mesure publiée : {juge_injection.MESURE_MD.as_posix()}")


def etalonnage_cmd(
    judge: Annotated[str, typer.Option("--judge", "-j", help="Juge étalonné, ex. ollama:qwen3:8b.")],
    cache: Annotated[CacheMode, typer.Option(help="auto, record, replay ou off.")] = CacheMode.AUTO,
    ecrire: Annotated[
        bool, typer.Option("--ecrire", help="Publie la mesure dans docs/ (JSON et page).")
    ] = False,
) -> None:
    """Étalonne le juge, sans la référence, contre les étiquettes de vérité figées (GRILLE B2)."""
    cfg = load_config()
    if cfg.mission:
        print(f"ERREUR : « etalonnage » mesure l'outil, pas un client : refusée en mission ({cfg.mission}).")
        raise typer.Exit(2)
    verite = cfg.root / etalonnage.VERITE
    signature = etalonnage.empreinte(verite)
    figee = etalonnage.empreinte_publiee(cfg.root / etalonnage.PAGE)
    if figee != signature:
        print(f"ERREUR : les étiquettes ont changé depuis leur empreinte figée ({figee} ≠ {signature}).")
        raise typer.Exit(2)
    provider_name, model = parse_target(judge)
    juge = Judge(
        make_provider(provider_name, model, cfg.cassettes, cache), model, judge, [], langue=cfg.langue
    )
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "etalonnage.db")
        try:
            run_id = store.create_run(
                label="etalonnage",
                provider=provider_name,
                model=model,
                prompt_id="-",
                prompt_version="-",
                dataset="etalonnage",
                dataset_hash=signature,
                judge=juge.id,
                git_sha=None,
                config={},
            )
            mesure = etalonnage.mesurer(
                store,
                run_id,
                juge,
                etalonnage.charger(verite),
                datetime.now(UTC).date().isoformat(),
                signature,
            )
        finally:
            store.close()
    for groupe, r in mesure.groupes.items():
        kappa = "—" if r.kappa is None else f"{r.kappa:.2f}"
        marque = "  NON FIABLE" if groupe in mesure.non_fiables() else ""
        print(f"{groupe:14} n={r.n:3}  accord {r.accord * 100:5.1f} %  κ {kappa}{marque}")
    if ecrire:
        etalonnage.ecrire(mesure, cfg.root)
        print(f"Mesure publiée : {etalonnage.PAGE.as_posix()}")


def register(app: typer.Typer) -> None:
    app.command("etalonnage")(etalonnage_cmd)
    app.command("juge-injection")(juge_injection_cmd)
    app.command("review")(review)
    app.command("calibrate")(calibrate_cmd)
    app.add_typer(labels_app, name="labels")
