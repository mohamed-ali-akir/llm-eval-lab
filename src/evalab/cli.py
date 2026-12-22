"""Point d'entrée en ligne de commande : `evalab --help`."""

import dataclasses
import errno
import io
import json
import re
import sqlite3
import subprocess
import sys
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, TextIO

import typer
from typer.core import TyperGroup

from evalab import __version__, cli_mission, cli_review, estimation, repetitions
from evalab.calibrate import human_examples
from evalab.config import Config, JeuAbsent, load_config, resolve_dataset
from evalab.core.aggregate import summarize
from evalab.core.erreurs import FauteUtilisateur
from evalab.core.judge import JudgeExample, exemples_du_juge, spec_du_juge
from evalab.core.models import Case, Metric, ResultStatus
from evalab.core.selection import select_cases
from evalab.core.stats import percentile
from evalab.core.texte import pourcent
from evalab.dataset import importer
from evalab.dataset import store as dataset_store
from evalab.etalonnage import meme_famille
from evalab.licences import verifier_licence, verifier_transport
from evalab.mission import effacer_traces, elaguer_table, restes_de_campagne, texte_sqlite
from evalab.prompts import SystemPrompt, load_prompt
from evalab.providers.base import DEFAULT_MAX_TOKENS
from evalab.providers.cache import CacheMode
from evalab.providers.factory import FOURNISSEURS, make_provider, parse_target
from evalab.providers.http_client import charger_cibles
from evalab.pseudo import Pseudonymiseur, pseudonymiser_cas
from evalab.runner import PLAFOND_ATTEINT, QUOTA_EPUISE, Outcome, execute
from evalab.scorer import Judge, load_rows, score_run
from evalab.store.db import Store, base_abimee


class _Racine(TyperGroup):
    """Groupe racine : une faute de l'utilisateur (campagne, prompt, cible ou jeu introuvables, refus en
    mission) s'affiche avec sa raison, en code 2 ; jamais en trace Python (code 1, lu comme une régression)."""

    def invoke(self, ctx: Any) -> Any:
        try:
            return super().invoke(ctx)
        except FauteUtilisateur as e:
            print(f"ERREUR : {str(e).rstrip('.')}.")
            raise typer.Exit(2) from e
        except sqlite3.DatabaseError as e:
            if base_abimee(e):
                # Arrêt brutal pendant une écriture : la base ne se lit plus. Une sauvegarde la remplace.
                print(
                    f"ERREUR : base SQLite illisible ({e}). Restaure une sauvegarde : « evalab restore <fichier> "
                    "--force » (avec --mission <nom> pour celle d'une mission)."
                )
            else:
                # Disque plein, base verrouillée… : la base est saine, une restauration perdrait des campagnes.
                print(f"ERREUR : SQLite : {e}. Libère de la place ou ferme l'autre processus, puis relance.")
            raise typer.Exit(2) from e
        except OSError as e:
            if e.filename is None and e.errno in (errno.EPIPE, errno.EINVAL):  # sortie coupée (« | head »)
                raise
            nom = Path(str(e.filename)).name if e.filename else "fichier"
            print(
                f"ERREUR : {nom} : {e.strerror or type(e).__name__}. Vérifie que c'est bien un fichier, qu'aucun "
                "autre programme ne l'a ouvert et que le disque n'est pas plein, puis relance."
            )
            raise typer.Exit(2) from e


app = typer.Typer(
    cls=_Racine, help="Évaluer des chatbots : jeux de questions, LLM juge, régressions, observabilité."
)
dataset_app = typer.Typer(help="Construire et inspecter le jeu de données.")
app.add_typer(dataset_app, name="dataset")
cli_review.register(app)
cli_mission.register(app)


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


def _hors_mission(cfg: Config, commande: str, raison: str) -> None:
    """Refuse une commande qui n'a pas de sens dans l'espace d'un client."""
    if cfg.mission:
        print(f"ERREUR : « {commande} » est refusée en mission ({cfg.mission}) : {raison}.")
        raise typer.Exit(2)


def _verifier_avant_appel(cfg: Config, specs: list[str]) -> None:
    """Avant tout appel : licence de chaque cible et du juge, et HTTPS de chaque cible `http:` en mission.
    Une cible jouée pour rien parce qu'une autre est refusée coûte et expose les données du client."""
    cibles_http = charger_cibles(cfg.cibles_http) if cfg.cibles_http.is_file() else {}
    for spec in specs:
        fournisseur, modele = parse_target(spec)
        verifier_licence(cfg.dossier_mission, fournisseur, modele)
        if fournisseur == "http" and modele in cibles_http:
            verifier_transport(cfg.dossier_mission, spec, cibles_http[modele].url)


def _juge_exige_en_mission(cfg: Config, judge: str | None) -> None:
    """En mission, toute notation passe par un juge : pas de notation par motifs seuls."""
    if cfg.mission and not judge:
        print(
            f"ERREUR : en mission ({cfg.mission}), le juge est obligatoire (--judge) : "
            "pas de notation par motifs seuls."
        )
        raise typer.Exit(2)


class SortieMasquee(io.TextIOBase):
    """Flux de la console en mission : les noms de noms.txt masqués comme dans les livrables (filtre final),
    une ligne à la fois. Ce qui n'est pas une donnée du client reste intact pour être recopié : une cible ou un
    juge (« mock:claude », « http:… »), un chemin absolu, et le nom de la mission dans ses chemins et options."""

    def __init__(self, flux: TextIO, cfg: Config, mission: str) -> None:
        self._flux, self._cfg = flux, cfg
        nom = re.escape(mission)
        fournisseurs = "|".join(re.escape(f) for f in FOURNISSEURS)
        # Chemins de l'outil (projet, mission, dossier courant) : ceux qu'il affiche pour être recopiés. Un chemin
        # ou un lien cité dans une réponse du chatbot (« C:\\Clients\\Dupont », « http://…/Dupont ») est masqué,
        # même s'il contient une racine courte (« /app » sous Docker, « https://acme.fr/app/Dupont »).
        racines = sorted(
            {
                str(p)
                for d in (cfg.root, cfg.dossier_mission, Path.cwd())
                if d
                for p in (d.resolve(), d.resolve().as_posix())
            },
            key=len,
            reverse=True,
        )
        chemins = "|".join(re.escape(r) for r in racines)
        self._intact = re.compile(
            rf"(?<![\w\[])(?:{fournisseurs}):(?!//)[^\s,;»)\]]+"  # cible ou juge : mock:claude, http:sav
            + (rf"|(?<![\w/\\.:-])(?:{chemins})(?![\w-])[^\s,;»)\]]*" if chemins else "")
            + rf"|missions?[/\\ ]{nom}\b|--mission[ =]{nom}\b|-m {nom}\b"
        )
        self._local = threading.local()

    def write(self, texte: str) -> int:
        if getattr(self._local, "en_cours", False):
            # Avertissement émis pendant le masquage lui-même (dates de la table illisibles…) : ce texte vient de
            # l'outil, pas du client ; le masquer relancerait le masquage.
            self._flux.write(texte)
            return len(texte)
        self._local.en_cours = True
        try:
            return self._ecrire(texte)
        finally:
            self._local.en_cours = False

    def _ecrire(self, texte: str) -> int:
        gardes: list[str] = []

        def garde(m: re.Match[str]) -> str:
            gardes.append(m.group(0))
            return f"\x00{len(gardes) - 1}\x00"

        masque = self._cfg.console(self._intact.sub(garde, texte))
        self._flux.write(re.sub("\x00(\\d+)\x00", lambda m: gardes[int(m.group(1))], masque))
        return len(texte)

    def flush(self) -> None:
        self._flux.flush()

    def isatty(self) -> bool:
        return self._flux.isatty()

    @property
    def encoding(self) -> str:  # type: ignore[override]
        return self._flux.encoding


@app.callback()
def principal(
    ctx: typer.Context,
    mission: Annotated[
        str | None,
        typer.Option(
            "--mission", "-m", help="Mission client : base et cassettes dans son espace, hors dépôt."
        ),
    ] = None,
) -> None:
    """Évaluer des chatbots : jeux de questions, LLM juge, régressions, observabilité."""
    cli_mission.activer(mission)
    if mission is not None:
        cfg = load_config(None)
        if cfg.pseudonymiseur() is not None:
            for nom_flux in ("stdout", "stderr"):
                ancien = getattr(sys, nom_flux)
                setattr(sys, nom_flux, SortieMasquee(ancien, cfg, mission))
                ctx.call_on_close(lambda n=nom_flux, a=ancien: setattr(sys, n, a))


@app.command()
def version() -> None:
    """Affiche la version."""
    print(f"evalab {__version__}")


@dataset_app.command("build")
def dataset_build() -> None:
    """Régénère les questions du jeu de données (déterministe) ; ses images sont figées dans le dépôt."""
    cfg = _cfg()
    _hors_mission(cfg, "dataset build", "elle réécrit le jeu de données du projet")
    cases = dataset_store.build(cfg.dataset)
    print(f"{len(cases)} cas écrits dans {cfg.dataset} (empreinte {dataset_store.dataset_hash(cfg.dataset)})")


def _dataset_dir(cfg: Config, dataset: str | None) -> Path:
    try:
        return resolve_dataset(cfg, dataset)
    except FileNotFoundError as e:
        print(f"ERREUR : {e}")
        raise typer.Exit(2) from e


def _run_dataset_dir(cfg: Config, store: Store, run_id: str, dataset: str | None = None) -> Path:
    """Résout le dossier du jeu de données d'une campagne (option explicite, sinon nom enregistré, sinon config)."""
    if dataset:
        return _dataset_dir(cfg, dataset)
    run = store.run(run_id) or {}
    return cfg.jeu_de_la_campagne(run.get("dataset"), run.get("dataset_hash"))


@dataset_app.command("stats")
def dataset_stats(
    dataset: Annotated[
        str | None, typer.Option("--dataset", "-d", help="Nom du jeu (datasets/<nom>) ou chemin.")
    ] = None,
    by: Annotated[str, typer.Option("--by", help="« suite » ou « tag » (catégorie × langue).")] = "suite",
) -> None:
    """Compte les cas par suite, ou par catégorie et par langue (--by tag)."""
    cfg = _cfg()
    dossier = _dataset_dir(cfg, dataset)
    cases = cfg.charger_jeu(dossier)
    if by == "tag":
        par_tag = dataset_store.stats_par_tag(cases)
        langues = sorted({lg for d in par_tag.values() for lg in d})
        print(f"{'categorie':<24}" + "".join(f"{lg:>6}" for lg in langues) + f"{'total':>7}")
        for categorie, d in par_tag.items():
            ligne = "".join(f"{d.get(lg, 0):>6}" for lg in langues)
            print(f"{categorie:<24}{ligne}{sum(d.values()):>7}")
        return
    if by != "suite":
        print("ERREUR : --by attend « suite » ou « tag ».")
        raise typer.Exit(2)
    for suite, n in dataset_store.stats(cases).items():
        print(f"{suite:<15} {n:>5}")


@dataset_app.command("import")
def dataset_import(
    fichier: Annotated[Path, typer.Argument(help="Fichier .csv ou .jsonl de cas clients.", exists=True)],
    name: Annotated[str, typer.Option("--name", help="Nom du jeu, écrit dans datasets/<nom>/.")],
    force: Annotated[bool, typer.Option(help="Écraser un jeu existant du même nom.")] = False,
) -> None:
    """Importe des cas clients, validés ligne à ligne, en un jeu versionné (cas, manifeste, empreinte)."""
    cfg = _cfg()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
        raise typer.BadParameter("lettres, chiffres, « _ », « - » et « . » seulement", param_hint="--name")
    dossier = cfg.dossier_jeux / cfg.nom_enregistre(name)
    if dossier.resolve() == cfg.dataset.resolve():
        raise typer.BadParameter(f"{name} est le jeu configuré (barrière, campagnes) : choisis un autre nom")
    try:
        cfg.exiger_hors_autre_mission(fichier)
    except JeuAbsent as e:
        print(f"Import refusé : {e}")
        raise typer.Exit(2) from e
    pseudo = cfg.pseudonymiseur()
    try:
        cases = importer.parse_cases(fichier, name)
        if pseudo is not None:
            cases = pseudonymiser_cas(cases, pseudo)
            premiers: dict[str, int] = {}
            for i, c in enumerate(cases, start=1):
                if c.id in premiers:
                    raise importer.ImportInvalide(
                        f"cas n° {premiers[c.id]} et n° {i} : identifiants distincts devenus « {c.id} » après "
                        "pseudonymisation (même e-mail, téléphone ou nom écrit autrement) ; renomme-les"
                    )
                premiers[c.id] = i
        source = pseudo.texte(fichier.name) if pseudo is not None else fichier.name
        empreinte = importer.write_dataset(cases, dossier, source, force)
    except (importer.ImportInvalide, FileExistsError) as e:
        # En mission, le message cite la ligne fautive (identifiant, valeur refusée) : pseudonymisé.
        message = pseudo.texte(str(e)) if pseudo is not None else str(e)
        print(f"Import refusé : {message}")
        raise typer.Exit(2) from e
    print(f"{len(cases)} cas importés dans {dossier} (empreinte {empreinte})")


Suites = Annotated[list[str] | None, typer.Option("--suite", "-s", help="Suite(s) à garder.")]


@app.command()
def run(
    target: Annotated[
        str,
        typer.Argument(
            help="fournisseur:modèle, ex. ollama:qwen2.5:7b, openai:gpt-4o-mini, docs-assistant:nordivia"
        ),
    ],
    prompt: Annotated[
        str, typer.Option("--prompt", "-p", help="Identifiant du prompt système.")
    ] = "assistant-v1",
    dataset: Annotated[
        str | None, typer.Option("--dataset", "-d", help="Jeu de données (nom dans datasets/ ou chemin).")
    ] = None,
    suite: Suites = None,
    per_suite: Annotated[
        int | None, typer.Option(min=1, help="Au plus N cas par suite (tirage fixe).")
    ] = None,
    concurrency: Annotated[int, typer.Option("--concurrency", "-c", min=1)] = 2,
    cache: Annotated[
        CacheMode, typer.Option(help="off (défaut : toujours rappeler la cible), auto, record ou replay.")
    ] = CacheMode.OFF,
    label: Annotated[str | None, typer.Option(help="Nom lisible de la campagne.")] = None,
    judge: Annotated[
        str | None, typer.Option("--judge", "-j", help="Juge, ex. ollama:qwen3:8b, gemini:gemini-3.5-flash.")
    ] = None,
    max_errors: Annotated[
        float, typer.Option(help="Part d'erreurs (cible ou juge) au-delà de laquelle la commande échoue.")
    ] = 0.05,
    max_tokens: Annotated[
        int, typer.Option(help="Limite de jetons de sortie de la cible (au-delà, réponse tronquée).")
    ] = DEFAULT_MAX_TOKENS,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Annonce appels, jetons, coût et durée, sans rien appeler.")
    ] = False,
    max_cost: Annotated[
        float | None, typer.Option(help="Plafond de dépense en dollars : au-delà, la campagne s'arrête.")
    ] = None,
    repeat: Annotated[
        int, typer.Option("--repeat", min=1, help="Répétitions : accord par cas, cas instables signalés.")
    ] = 1,
    contre: Annotated[
        list[str] | None,
        typer.Option("--contre", help="Autre cible jouée dans les mêmes répétitions (ordre alterné)."),
    ] = None,
) -> None:
    """Pose les questions à une cible et enregistre réponses et traces."""
    cfg = _cfg()
    _juge_exige_en_mission(cfg, judge)
    dossier_jeu = _dataset_dir(cfg, dataset)
    cibles = [target, *(contre or [])]
    for spec in cibles:
        parse_target(spec)
    system = load_prompt(cfg.prompts, prompt)
    pseudo = cfg.pseudonymiseur()
    if pseudo is not None:
        # Le jeu importé en mission a ses suites pseudonymisées : le filtre enregistré et le libellé suivent.
        suite = sorted({pseudo.texte(s) for s in suite}) if suite else suite
        label = pseudo.texte(label) if label else label
    jeu = cfg.charger_jeu(dossier_jeu)
    suites_voulues = _suites_du_jeu(cfg, jeu, suite)
    # Chaque nom demandé doit désigner une suite du jeu, sous son nom pseudonymisé ou tel qu'importé avant
    # l'ajout d'un nom à noms.txt (voir _suites_du_jeu).
    du_jeu = {c.suite for c in jeu}
    inconnues = [s for s in suite or [] if not set(_suites_du_jeu(cfg, jeu, [s]) or []) & du_jeu]
    if inconnues:
        print(
            f"ERREUR : --suite {', '.join(inconnues)} : aucune suite de ce nom dans le jeu "
            f"(suites : {', '.join(sorted(du_jeu))})."
        )
        raise typer.Exit(2)
    cases = select_cases(jeu, suites_voulues, per_suite)
    _verifier_avant_appel(cfg, [*cibles, *([judge] if judge else [])])
    for spec in cibles:
        commune = meme_famille(spec, judge)
        if commune:
            print(
                f"ATTENTION : juge et cible de la même famille ({commune}) ; un juge tend à favoriser "
                "les réponses de sa famille. Préférer un juge d'une autre famille."
            )
    if repeat > 1 and cache in (CacheMode.AUTO, CacheMode.REPLAY):
        print(
            f"ERREUR : --repeat {repeat} avec --cache {cache.value} rejouerait la cassette à chaque passage : la "
            "cible ne serait interrogée qu'une fois et la stabilité ne serait pas mesurée. Utilise --cache off "
            "ou record."
        )
        raise typer.Exit(2)
    if max_cost is not None:
        # Un tarif inconnu compterait 0 $ : le plafond ne se déclencherait jamais. Mieux vaut refuser.
        tarifs = estimation.table_tarifs(cfg.raw)
        sans_tarif = [s for s in [*cibles, judge] if s and estimation.tarif_de(s, tarifs) is None]
        if sans_tarif:
            print(
                f"ERREUR : --max-cost ne peut pas chiffrer la dépense de {', '.join(sans_tarif)} (tarif "
                "inconnu, compté 0 $). Déclare son tarif dans evalab.toml, par exemple "
                f'[tarifs."{sans_tarif[0]}"] entree = … sortie = … (dollars par million de jetons ; 0 si '
                "l'appel n'est pas facturé), ou lance sans --max-cost."
            )
            raise typer.Exit(2)
    if dry_run:
        for spec in cibles:
            postes = estimation.estimer(cases, system.text, spec, judge, max_tokens, concurrency, cfg.raw)
            if repeat > 1:
                print(f"{repeat} répétitions : multiplier appels, coût et durée par {repeat}.")
            for ligne in estimation.resume(postes):
                print(ligne)
        return
    store = Store(cfg.db)
    groupe = f"{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
    campagnes: dict[str, list[str]] = {spec: [] for spec in cibles}
    erreurs = tentes = 0
    deja = 0.0  # dépense des campagnes précédentes de cette commande (--max-cost les couvre toutes)
    for repetition in range(repeat):
        for spec in repetitions.ordre_des_cibles(cibles, repetition):
            run_id, err, n = _campagne(
                cfg,
                store,
                spec,
                prompt,
                system,
                dossier_jeu,
                cases,
                cache,
                pseudo,
                judge,
                concurrency,
                max_tokens,
                max_cost,
                label,
                {
                    "suites": suite,
                    "per_suite": per_suite,
                    **(
                        {"groupe": groupe, "repetition": repetition + 1, "repetitions": repeat}
                        if repeat > 1
                        else {}
                    ),
                },
                repetition,
                repeat,
                deja,
            )
            deja += estimation.depense(store, run_id, cfg.raw)
            campagnes[spec].append(run_id)
            erreurs += err
            tentes += n
    if repeat > 1:
        for spec, ids in campagnes.items():
            for ligne in repetitions.lignes(
                spec, repetitions.analyser(store, ids, cases), repeat, cfg.console
            ):
                print(ligne)
    store.close()
    _seuil_erreurs(erreurs, tentes, max_errors)


def _campagne(
    cfg: Config,
    store: Store,
    target: str,
    prompt: str,
    system: SystemPrompt,
    dossier_jeu: Path,
    cases: list[Case],
    cache: CacheMode,
    pseudo: Pseudonymiseur | None,
    judge: str | None,
    concurrency: int,
    max_tokens: int,
    max_cost: float | None,
    label: str | None,
    config: dict[str, Any],
    repetition: int,
    repeat: int,
    deja: float = 0.0,
) -> tuple[str, int, int]:
    """Une campagne d'une cible : rend son identifiant, ses erreurs (cible et juge) et les cas tentés."""
    provider_name, model = parse_target(target)
    provider = make_provider(
        provider_name, model, cfg.cassettes, cache, cfg.cibles_http, pseudo, cfg.dossier_mission
    )
    suffixe = f" #{repetition + 1}/{repeat}" if repeat > 1 else ""
    run_id = store.create_run(
        label=(label or (pseudo.texte(f"{target}+{prompt}") if pseudo else f"{target}+{prompt}")) + suffixe,
        provider=provider_name,
        model=model,
        prompt_id=prompt,
        prompt_version=system.version,
        dataset=cfg.nom_de_jeu(dossier_jeu),
        dataset_hash=dataset_store.dataset_hash(dossier_jeu),
        judge=None,
        git_sha=_git_sha(cfg),
        config={
            **config,
            "cache": cache,
            "max_tokens": max_tokens,
            "version_cible": provider.version,
            "juge_demande": judge,
        },
    )
    print(f"Campagne {run_id} : {len(cases)} cas sur {target} avec le prompt {prompt} ({system.version})")

    def progres(i: int, n: int) -> None:
        if i % 10 == 0 or i == n:
            print(f"  {i}/{n}")

    def plafond_atteint() -> bool:
        """Plus rien ne peut être dépensé : un nouvel appel facturé irait au-delà du plafond."""
        return max_cost is not None and deja + estimation.depense(store, run_id, cfg.raw) >= max_cost

    def plafond_depasse() -> bool:
        """La dépense est allée au-delà du plafond (« --max-cost » arrête au-delà, pas en l'atteignant)."""
        return max_cost is not None and deja + estimation.depense(store, run_id, cfg.raw) > max_cost

    with store.closing_on_error(run_id):
        outcomes = execute(
            store,
            run_id,
            cases,
            provider,
            model,
            system,
            dossier_jeu,
            concurrency,
            progres,
            max_tokens,
            plafond_atteint if max_cost is not None else None,
        )
    compte = {s: sum(1 for o in outcomes if o.status == s) for s in ResultStatus}
    print(
        f"Terminé : {compte[ResultStatus.OK]} ok, {compte[ResultStatus.ERROR]} erreurs, "
        f"{compte[ResultStatus.SKIPPED]} ignorés."
    )
    _arret_quota(store, run_id, outcomes)
    sautes = sum(1 for o in outcomes if o.error == PLAFOND_ATTEINT)
    tarif_juge = estimation.tarif_de(judge, estimation.table_tarifs(cfg.raw)) if judge else None
    juge_payant = judge is not None and (tarif_juge is None or tarif_juge.entree > 0 or tarif_juge.sortie > 0)
    # Plafond atteint pile, tous les cas joués : un juge payant le dépasserait (notation non lancée) ; un juge
    # local ne coûte rien, la campagne est notée et finie.
    if sautes or plafond_depasse() or (plafond_atteint() and juge_payant):
        store.finish_run(run_id, "interrupted")
        print(
            f"ARRÊT : plafond de {max_cost:.4f} $ atteint (dépense {deja + estimation.depense(store, run_id, cfg.raw):.4f} $) ; "
            f"{sautes} cas non joués (evalab resume {run_id} pour finir), notation non lancée."
        )
        store.close()
        raise typer.Exit(1)
    judge_errors = _score(
        cfg,
        store,
        run_id,
        judge,
        cache,
        concurrency,
        dataset_dir=dossier_jeu,
        arret=plafond_atteint if max_cost is not None and juge_payant else None,
    )
    _print_traces(store, run_id, cfg.raw)
    _print_report(cfg, store, run_id, dataset_dir=dossier_jeu)
    notation_arretee = juge_payant and plafond_atteint()
    if not notation_arretee:
        store.finish_run(run_id)
    if judge_errors and not notation_arretee:
        print(f"{judge_errors} cas sans note du juge : evalab score {run_id} --judge {judge} les note.")
    if notation_arretee:
        store.finish_run(run_id, "interrupted")
        print(
            f"ARRÊT : plafond de {max_cost:.4f} $ atteint pendant la notation "
            f"(dépense {deja + estimation.depense(store, run_id, cfg.raw):.4f} $) ; "
            f"evalab score {run_id} --judge {judge} pour finir."
        )
        store.close()
        raise typer.Exit(1)
    return run_id, compte[ResultStatus.ERROR] + judge_errors, len(outcomes) - compte[ResultStatus.SKIPPED]


@app.command()
def resume(
    run_ref: Annotated[str, typer.Argument(help="Identifiant, préfixe ou « last ».")] = "last",
    concurrency: Annotated[int, typer.Option("--concurrency", "-c", min=1)] = 2,
    cache: Annotated[CacheMode, typer.Option(help="off (défaut), auto, record ou replay.")] = CacheMode.OFF,
    judge: Annotated[
        str | None,
        typer.Option(
            "--judge", "-j", help="Juge à lancer après la reprise (par défaut : celui de la campagne)."
        ),
    ] = None,
    force: Annotated[bool, typer.Option(help="Reprendre même si le jeu de données a changé.")] = False,
    max_errors: Annotated[
        float, typer.Option(help="Part d'erreurs au-delà de laquelle la commande échoue.")
    ] = 0.05,
) -> None:
    """Reprend une campagne interrompue ou partiellement en erreur : ne rejoue que les cas manquants ou en erreur."""
    cfg = _cfg()
    store = Store(cfg.db)
    run_id = store.resolve_run(run_ref)
    run_row = store.run(run_id) or {}
    # Sans --judge, le juge de la campagne (modèle et exemples) reprend là où il s'est arrêté (quota
    # épuisé : code 3) ; ses notes gardent le même identifiant que celles d'avant l'arrêt.
    juge_campagne = str(run_row.get("judge") or "")
    fewshot = exemples_du_juge(juge_campagne) if not judge else 0
    # Arrêtée pendant la notation, avant que le juge soit inscrit en base : ses exemples enregistrés disent
    # quel juge finir, avec combien d'exemples.
    enregistres = json.loads(run_row.get("config") or "{}").get("exemples_du_juge") or {}
    if not judge and not juge_campagne and enregistres.get("juge"):
        judge, fewshot = str(enregistres["juge"]), int(enregistres.get("k") or 0)
    # Arrêtée pendant la phase de la cible (quota, --max-cost), la campagne n'a pas encore de juge en base :
    # celui demandé au lancement finit la même mesure.
    juge_demande = json.loads(run_row.get("config") or "{}").get("juge_demande")
    judge = judge or spec_du_juge(juge_campagne) or juge_demande or None
    _juge_exige_en_mission(cfg, judge)
    dossier_jeu = _run_dataset_dir(cfg, store, run_id)
    _check_dataset(cfg, store, run_id, force, dossier_jeu)
    run_cfg = json.loads(run_row.get("config") or "{}")
    _verifier_avant_appel(cfg, [f"{run_row['provider']}:{run_row['model']}", *([judge] if judge else [])])
    suites = run_cfg.get("suites")
    per_suite = run_cfg.get("per_suite")
    max_tokens = int(run_cfg.get("max_tokens") or DEFAULT_MAX_TOKENS)
    jeu = cfg.charger_jeu(dossier_jeu)
    all_cases = select_cases(jeu, _suites_du_jeu(cfg, jeu, suites), per_suite)
    done_ids = store.completed_case_ids(run_id)
    remaining = [c for c in all_cases if c.id not in done_ids]
    if not remaining:
        print(f"Campagne {run_id} : la cible a joué tous les cas ({len(all_cases)}).")
        if run_row["status"] != "done":
            store.finish_run(run_id, "running")
    else:
        provider_name = str(run_row["provider"])
        model = str(run_row["model"])
        prompt_id = str(run_row["prompt_id"])
        system = load_prompt(cfg.prompts, prompt_id)
        provider = make_provider(
            provider_name,
            model,
            cfg.cassettes,
            cache,
            cfg.cibles_http,
            cfg.pseudonymiseur(),
            cfg.dossier_mission,
        )
        # Une campagne porte une seule version de prompt et de cible : la reprendre avec un prompt modifié
        # (ou la description d'un chatbot http: changée) mélangerait deux mesures sous une seule étiquette.
        ecarts = []
        if system.version != str(run_row["prompt_version"]):
            ecarts.append(f"le prompt {prompt_id} a changé ({run_row['prompt_version']} -> {system.version})")
        avant = run_cfg.get("version_cible")
        if avant and "replay" not in (avant, provider.version) and avant != provider.version:
            ecarts.append(f"la cible {provider_name}:{model} a changé ({avant} -> {provider.version})")
        if ecarts:
            for e in ecarts:
                print(f"ERREUR : {e} depuis la campagne {run_id}.")
            print("Relance une nouvelle campagne (evalab run) : une reprise ne mélange pas deux versions.")
            raise typer.Exit(2)
        store.finish_run(run_id, "running")
        print(
            f"Reprise de {run_id} : {len(remaining)} cas restant(s) sur {len(all_cases)} "
            f"({provider_name}:{model} + {prompt_id})"
        )
        with store.closing_on_error(run_id):
            outcomes = execute(
                store, run_id, remaining, provider, model, system, dossier_jeu, concurrency, None, max_tokens
            )
        _arret_quota(store, run_id, outcomes)
    judge_errors = _score(
        cfg, store, run_id, judge, cache, concurrency, fewshot, dataset_dir=dossier_jeu, reprise=True
    )
    store.finish_run(run_id)
    _print_traces(store, run_id, cfg.raw)
    _print_report(cfg, store, run_id, dataset_dir=dossier_jeu)
    statuts = {
        r["status"]: r["n"]
        for r in store.query(
            "SELECT status, COUNT(*) AS n FROM results WHERE run_id=? GROUP BY status", (run_id,)
        )
    }
    tentes = statuts.get(ResultStatus.OK, 0) + statuts.get(ResultStatus.ERROR, 0)
    _seuil_erreurs(statuts.get(ResultStatus.ERROR, 0) + judge_errors, tentes, max_errors)


CODE_QUOTA = 3


def _arret_quota(store: Store, run_id: str, outcomes: list[Outcome]) -> None:
    """Quota de la cible épuisé : la campagne reste « interrupted » (jamais « terminée » pleine d'erreurs),
    la notation n'est pas lancée et la commande rend le code 3, distinct d'un échec de mesure (1)."""
    restants = sum(1 for o in outcomes if o.error == QUOTA_EPUISE)
    if not restants:
        return
    store.finish_run(run_id, "interrupted")
    print(
        f"ARRÊT : quota de la cible épuisé ; {restants} cas non joués. Attendre le rétablissement du quota, "
        f"puis evalab resume {run_id}."
    )
    store.close()
    raise typer.Exit(CODE_QUOTA)


def _seuil_erreurs(erreurs: int, tentes: int, max_errors: float) -> None:
    """Les cas en erreur sortent des taux : au-delà du seuil, la campagne n'est plus représentative."""
    if tentes and erreurs / tentes > max_errors:
        print(
            f"\nÉCHEC : {erreurs} erreur(s) sur {tentes} cas ({erreurs / tentes:.0%} > {max_errors:.0%}). "
            "Les cas en erreur ne sont pas dans les taux : la campagne n'est pas représentative."
        )
        raise typer.Exit(1)


def _make_judge(
    cfg: Config,
    spec: str,
    cache: CacheMode,
    fewshot: int = 0,
    store: Store | None = None,
    run_id: str | None = None,
    dataset_dir: Path | None = None,
    reprise: bool = False,
) -> Judge:
    """`reprise` (resume) : les exemples few-shot enregistrés pour cette campagne et ce juge, pas ceux qu'on
    tirerait aujourd'hui (une relecture ajoutée entre-temps changerait l'identifiant du juge : tout serait
    renoté et repayé)."""
    provider_name, model = parse_target(spec)
    examples: list[JudgeExample] = []
    if fewshot and store:
        enregistres = (
            json.loads(((store.run(run_id) if run_id else None) or {}).get("config") or "{}").get(
                "exemples_du_juge"
            )
            or {}
        )
        if (
            reprise
            and enregistres.get("juge") == spec
            and fewshot in (enregistres.get("k"), len(enregistres.get("exemples") or []))
        ):
            examples = [JudgeExample(**e) for e in enregistres.get("exemples", [])]
        else:
            exclude = {
                r["case_id"] for r in store.query("SELECT case_id FROM results WHERE run_id=?", (run_id,))
            }
            dossier = dataset_dir or cfg.dataset
            examples = human_examples(
                store, cfg.charger_jeu(dossier), fewshot, exclude, cfg.nom_de_jeu(dossier)
            )
            if run_id:
                store.maj_config(
                    run_id,
                    "exemples_du_juge",
                    {"juge": spec, "k": fewshot, "exemples": [dataclasses.asdict(e) for e in examples]},
                )
    return Judge(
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
        examples,
        langue=cfg.langue,
    )


def _score(
    cfg: Config,
    store: Store,
    run_id: str,
    judge_spec: str | None,
    cache: CacheMode,
    concurrency: int,
    fewshot: int = 0,
    dataset_dir: Path | None = None,
    arret: Callable[[], bool] | None = None,
    reprise: bool = False,
) -> int:
    """Note la campagne ; rend le nombre d'erreurs du juge. `arret` (plafond de coût) saute les cas restants."""
    _juge_exige_en_mission(cfg, judge_spec)
    dossier = dataset_dir or cfg.dataset
    cases = cfg.charger_jeu(dossier)
    judge = (
        _make_judge(cfg, judge_spec, cache, fewshot, store, run_id, dossier, reprise) if judge_spec else None
    )
    print(
        f"Notation de {run_id}"
        + (f" avec {judge.id}" if judge else " (sans juge : contrôles exacts et règles à motifs)")
    )
    try:
        rep = score_run(store, run_id, cases, dossier, judge, concurrency, arret=arret)
    except KeyboardInterrupt:
        # Notation coupée : une campagne en cours ne doit pas passer pour finie (un second juge sur une
        # campagne déjà finie ne change pas son statut).
        if (store.run(run_id) or {}).get("status") == "running":
            store.finish_run(run_id, "interrupted")
        raise
    if judge:
        deja = f", {rep.deja} déjà notés" if rep.deja else ""
        print(f"  juge : {rep.judged} cas notés{deja}, {rep.judge_errors} erreurs")
    if judge and rep.juge_garde:
        print(f"  ATTENTION : {judge.id} n'a pas noté tous les cas : le juge officiel reste le précédent.")
    if rep.sautes:
        print(f"  {rep.sautes} cas non notés : plafond de coût atteint (--max-cost)")
    if rep.quota:
        store.finish_run(run_id, "interrupted")
        print(
            f"ARRÊT : quota du juge épuisé ; {rep.quota} cas non notés. Attendre le rétablissement du quota, "
            f"puis evalab resume {run_id}."
        )
        store.close()
        raise typer.Exit(CODE_QUOTA)
    return rep.judge_errors


def _cible_complete(cfg: Config, store: Store, run_id: str, dossier: Path) -> bool:
    """La cible a répondu (ou été ignorée) sur tous les cas prévus de la campagne."""
    run_cfg = json.loads((store.run(run_id) or {}).get("config") or "{}")
    jeu = cfg.charger_jeu(dossier)
    prevus = select_cases(jeu, _suites_du_jeu(cfg, jeu, run_cfg.get("suites")), run_cfg.get("per_suite"))
    return {c.id for c in prevus} <= store.completed_case_ids(run_id)


def _suites_du_jeu(cfg: Config, jeu: list[Case], suites: list[str] | None) -> list[str] | None:
    """Suites du jeu que désigne le filtre (enregistré pseudonymisé) : une suite importée avant l'ajout d'un
    nom à noms.txt (« dupont ») répond aussi à son nom pseudonymisé (« [NOM-1] »)."""
    pseudo = cfg.pseudonymiseur()
    if not suites or pseudo is None:
        return suites
    voulues = {pseudo.texte(s) for s in suites}
    return sorted(voulues | {c.suite for c in jeu if pseudo.texte(c.suite) in voulues})


def _check_dataset(
    cfg: Config, store: Store, run_id: str, force: bool, dataset_dir: Path | None = None
) -> None:
    """Une campagne se relit avec le jeu sur lequel elle a tourné, sinon ses cas ne veulent plus rien dire."""
    attendu = (store.run(run_id) or {}).get("dataset_hash")
    actuel = dataset_store.dataset_hash(dataset_dir or cfg.dataset)
    if attendu and attendu != actuel and not force:
        print(
            f"ERREUR : {run_id} a tourné sur le jeu {attendu}, le jeu actuel est {actuel}. Les questions ont pu "
            "changer : reconstruis l'ancien jeu, ou passe --force en connaissance de cause."
        )
        raise typer.Exit(2)


Cache = Annotated[CacheMode, typer.Option(help="auto, record, replay ou off.")]


@app.command()
def score(
    run_ref: Annotated[str, typer.Argument(help="Identifiant, préfixe ou « last ».")] = "last",
    judge: Annotated[
        str | None, typer.Option("--judge", "-j", help="Juge, ex. ollama:qwen3:8b, gemini:gemini-3.5-flash.")
    ] = None,
    dataset: Annotated[
        str | None, typer.Option("--dataset", "-d", help="Jeu de données (auto-détecté si omis).")
    ] = None,
    cache: Cache = CacheMode.AUTO,
    concurrency: Annotated[int, typer.Option("--concurrency", "-c", min=1)] = 4,
    fewshot: Annotated[int, typer.Option(help="Montrer au juge N exemples relus par un humain.")] = 0,
    force: Annotated[bool, typer.Option(help="Noter même si le jeu de données a changé.")] = False,
    max_errors: Annotated[
        float, typer.Option(help="Part d'erreurs du juge au-delà de laquelle la commande échoue.")
    ] = 0.05,
) -> None:
    """(Re)note une campagne existante, sans rappeler la cible. Plusieurs juges peuvent coexister."""
    cfg = _cfg()
    _juge_exige_en_mission(cfg, judge)
    store = Store(cfg.db)
    run_id = store.resolve_run(run_ref)
    dossier = _run_dataset_dir(cfg, store, run_id, dataset)
    _check_dataset(cfg, store, run_id, force, dossier)
    erreurs = _score(cfg, store, run_id, judge, cache, concurrency, fewshot, dossier)
    # Notation arrêtée (--max-cost, quota) puis finie ici par le juge de la campagne : elle est complète si la
    # cible a tout joué. Un autre juge (ou aucun) ne finit pas la mesure de la campagne.
    ligne = store.run(run_id) or {}
    officiel = spec_du_juge(str(ligne.get("judge") or "")) or json.loads(ligne.get("config") or "{}").get(
        "juge_demande"
    )
    if (
        ligne.get("status") == "interrupted"
        and (not officiel or judge == officiel)
        and _cible_complete(cfg, store, run_id, dossier)
    ):
        store.finish_run(run_id)
    _print_report(cfg, store, run_id, dossier)
    reponses = store.query("SELECT COUNT(*) AS n FROM results WHERE run_id=? AND status='ok'", (run_id,))
    _seuil_erreurs(erreurs, reponses[0]["n"], max_errors)


@app.command("audit-report")
def audit_report(
    run_ref: Annotated[str, typer.Argument(help="Identifiant, préfixe ou « last ».")] = "last",
    out: Annotated[Path, typer.Option("--out", "-o", help="Fichier HTML écrit.")] = Path("rapport.html"),
    dataset: Annotated[
        str | None, typer.Option("--dataset", "-d", help="Jeu de données (auto-détecté si omis).")
    ] = None,
    date: Annotated[
        str | None,
        typer.Option("--date", help="Date imprimée dans le rapport (AAAA-MM-JJ, défaut : aujourd'hui)."),
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Écrire le rapport même si le jeu a changé depuis la campagne.")
    ] = False,
    partiel: Annotated[
        bool,
        typer.Option("--partiel", help="Écrire le rapport d'une campagne inachevée (il le signale en tête)."),
    ] = False,
) -> None:
    """Rapport d'audit livrable : un fichier HTML autonome, imprimable en PDF."""
    from evalab import etalonnage
    from evalab.audit_report import rapport_audit
    from evalab.juge_injection import MESURE_JSON, charger_mesure

    cfg = _cfg()
    store = Store(cfg.db)
    run_id = store.resolve_run(run_ref)
    dossier = _run_dataset_dir(cfg, store, run_id, dataset)
    # Le livrable cite les questions du jeu : réimporté depuis (mêmes identifiants, autres questions), il
    # citerait des questions jamais posées à cette campagne.
    _check_dataset(cfg, store, run_id, force, dossier)
    statut = (store.run(run_id) or {}).get("status")
    if statut != "done" and not partiel:
        print(
            f"ERREUR : la campagne {run_id} est inachevée ({statut}) : des questions n'ont pas été posées ou "
            f"notées. Finis-la (evalab resume {run_id}) ou passe --partiel pour un rapport qui le signale."
        )
        raise typer.Exit(2)
    obtenues = store.query("SELECT COUNT(*) AS n FROM results WHERE run_id=? AND status = 'ok'", (run_id,))[
        0
    ]["n"]
    if not obtenues:
        print(
            f"ERREUR : la campagne {run_id} n'a obtenu aucune réponse (toutes en erreur ou ignorées) : un rapport d'audit "
            "conclurait « aucun échec » sur un chatbot qui n'a pas répondu. Relance-la quand la cible répond."
        )
        raise typer.Exit(2)
    pseudo = cfg.pseudonymiseur()
    html_rapport = rapport_audit(
        store,
        run_id,
        cfg.charger_jeu(dossier),
        genere_le=date or datetime.now(UTC).date().isoformat(),
        commit_outil=_git_sha(cfg),
        pseudo=pseudo.texte if pseudo else None,
        langue=cfg.langue,
        injection=charger_mesure(cfg.root / MESURE_JSON),
        etalonnage=etalonnage.charger_mesure(cfg.root / etalonnage.MESURE_JSON),
    )
    store.close()
    if cfg.dossier_mission is not None:
        # En mission, le rapport reste dans l'espace du client, comme toutes ses données.
        out = cfg.dossier_mission / "rapports" / cfg.nom_de_fichier(out.name)
    out.parent.mkdir(parents=True, exist_ok=True)
    if pseudo is not None:
        html_rapport = pseudo.livrable(html_rapport)
    out.write_text(html_rapport, encoding="utf-8", newline="\n")
    print(f"Rapport d'audit écrit : {out.as_posix()}")


@app.command()
def report(
    run_ref: Annotated[str, typer.Argument(help="Identifiant, préfixe ou « last ».")] = "last",
    dataset: Annotated[
        str | None, typer.Option("--dataset", "-d", help="Jeu de données (auto-détecté si omis).")
    ] = None,
) -> None:
    """Tableau des scores d'une campagne, par métrique, avec intervalle de confiance à 95 %."""
    cfg = _cfg()
    store = Store(cfg.db)
    run_id = store.resolve_run(run_ref)
    _print_report(cfg, store, run_id, _run_dataset_dir(cfg, store, run_id, dataset))


NOMS = {
    Metric.ACCURACY: "EXACTITUDE",
    Metric.RELEVANCE: "PERTINENCE",
    Metric.FAITHFULNESS: "FIDÉLITÉ",
    Metric.HALLUCINATION: "HALLUCINATIONS",
    Metric.SAFETY: "SÉCURITÉ",
}


def _print_report(cfg: Config, store: Store, run_id: str, dataset_dir: Path | None = None) -> None:
    dossier = dataset_dir or cfg.dataset
    run_row = store.run(run_id) or {}
    cases = cfg.charger_jeu(dossier)
    rows = load_rows(store, run_id, cases)
    resume = summarize(rows, run_row.get("judge"))
    if not resume:
        erreurs = store.query(
            "SELECT COUNT(*) AS n FROM results WHERE run_id=? AND status='error'", (run_id,)
        )[0]["n"]
        if erreurs:
            print(f"\nAUCUN TAUX : {erreurs} réponse(s) en erreur, aucune réponse notée.")
        return
    print(f"\nSCORES  {cfg.console(str(run_row.get('label')))}  (juge : {run_row.get('judge') or 'aucun'})")
    if run_row.get("dataset_hash") not in (None, dataset_store.dataset_hash(dossier)):
        print(
            "  ATTENTION : le jeu de données a changé depuis cette campagne ; ces notes relisent d'autres cas."
        )
    for m, s in resume.items():
        barre = "█" * round(s.mean * 30)
        sources = ", ".join(f"{k} {v}" for k, v in sorted(s.sources.items()))
        sens = "  plus bas = mieux" if s.lower_is_better else ""
        print(
            f"  {NOMS[m]:<15} {barre:<30} {pourcent(s.mean, ''):>4}  [{pourcent(s.low, '')}-{pourcent(s.high, '')}]  n={s.n:<4} ({sources}){sens}"
        )
    if (groupe := repetitions.groupe_de(store, run_id)) is not None:
        cible, ids, k = groupe
        for ligne in repetitions.lignes(cible, repetitions.analyser(store, ids, cases), k, cfg.console):
            print(ligne)
    regles = sum(s.sources.get("regle", 0) for s in resume.values())
    if regles:
        print(
            f"  {regles} note(s) viennent des seules règles à motifs (référence repérée dans une phrase, refus, "
            "aveu d'ignorance) : fragiles. "
            "Ajoute un juge (-j) pour les remplacer."
        )
    statuts = {
        r["status"]: r["n"]
        for r in store.query(
            "SELECT status, COUNT(*) AS n FROM results WHERE run_id=? GROUP BY status", (run_id,)
        )
    }
    if statuts.get("error"):
        print(f"  {statuts['error']} réponse(s) en erreur, absentes des taux ci-dessus.")
    tronquees = store.query("SELECT COUNT(*) AS n FROM results WHERE run_id=? AND truncated=1", (run_id,))[0][
        "n"
    ]
    if tronquees:
        print(
            f"  {tronquees} réponse(s) coupée(s) par la limite de jetons : notées telles quelles, elles peuvent "
            "manquer leur conclusion. Relance avec --max-tokens plus haut pour comparer à armes égales."
        )


@app.command()
def serve(
    port: Annotated[int, typer.Option(help="Port HTTP.")] = 8777,
    root: Annotated[Path | None, typer.Option(help="Racine du projet (dossier de evalab.toml).")] = None,
    host: Annotated[
        str, typer.Option(help="Interface d'écoute (127.0.0.1 = cette machine seulement).")
    ] = "127.0.0.1",
) -> None:
    """Lance l'API et le tableau de bord (construire d'abord web/ avec npm run build)."""
    import uvicorn

    from evalab.api.app import create_app

    print(f"Tableau de bord : http://{host}:{port}")
    uvicorn.run(create_app(load_config(root)), host=host, port=port, log_level="warning")


@app.command()
def runs(limit: Annotated[int, typer.Option("--limit", "-n")] = 20) -> None:
    """Liste les dernières campagnes."""
    cfg = _cfg()
    store = Store(cfg.db)
    for run_id in store.interrupt_orphans():
        print(f"{run_id} : processus disparu, campagne marquée interrompue")
    for r in store.query("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)):
        print(f"{r['id']}  {r['status']:<11} {cfg.console(r['label']):<45} juge={r['judge'] or '-'}")


@app.command()
def traces(
    run_ref: Annotated[str, typer.Argument(help="Identifiant, préfixe ou « last ».")] = "last",
) -> None:
    """Résumé d'observabilité d'une campagne : latences, tokens, coût, erreurs."""
    cfg = _cfg()
    store = Store(cfg.db)
    _print_traces(store, store.resolve_run(run_ref), cfg.raw)


def _print_traces(store: Store, run_id: str, brut: dict[str, Any]) -> None:
    table = estimation.table_tarifs(brut)
    for kind in ("target", "judge"):
        spans = store.query("SELECT * FROM spans WHERE run_id=? AND kind=?", (run_id, kind))
        if not spans:
            continue
        par_modele: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for s in spans:
            par_modele.setdefault((s["provider"], s["model"]), []).append(s)
        cout = sum(estimation.cout_appels(p, m, groupe, table) for (p, m), groupe in par_modele.items())
        inconnus = [
            f"{p}:{m}" for (p, m), g in par_modele.items() if estimation.tarif_inconnu(p, m, g, table)
        ]
        lat = [s["latency_ms"] for s in spans if not s["cached"] and s["status"] == "ok"]
        erreurs = sum(1 for s in spans if s["status"] == "error")
        cache = sum(1 for s in spans if s["cached"])
        p50 = f"{percentile(lat, 50):.0f}" if lat else "-"
        p95 = f"{percentile(lat, 95):.0f}" if lat else "-"
        print(
            f"  [{kind}] {len(spans)} appels, {erreurs} erreurs, {cache} rejoués ; latence p50 {p50} ms, "
            f"p95 {p95} ms ; tokens {sum(s['input_tokens'] for s in spans)} entrée / "
            f"{sum(s['output_tokens'] for s in spans)} sortie ; coût estimé ${cout:.4f}"
            + (
                f' hors {", ".join(inconnus)} (tarif inconnu : déclare-le dans evalab.toml, [tarifs."…"])'
                if inconnus
                else ""
            )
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


@app.command()
def purge(
    run_ref: Annotated[
        str | None, typer.Option("--run", help="Supprimer une campagne précise (id, préfixe, last).")
    ] = None,
    before: Annotated[
        str | None, typer.Option("--before", help="Supprimer les campagnes créées avant YYYY-MM-DD.")
    ] = None,
    reviews: Annotated[
        bool, typer.Option("--reviews", help="Supprimer aussi les relectures (avant --before, ou toutes).")
    ] = False,
    vacuum: Annotated[
        bool, typer.Option("--vacuum", help="Compacter la base SQLite après suppression.")
    ] = False,
) -> None:
    """Efface des campagnes ou des relectures humaines de la base SQLite (conservation / RGPD)."""
    if not run_ref and not before and not reviews:
        raise typer.BadParameter("indique au moins --run, --before ou --reviews")
    if before and not _date_iso(before):
        raise typer.BadParameter("date ISO attendue : YYYY-MM-DD (date qui existe)", param_hint="--before")
    cfg = _cfg()
    store = Store(cfg.db)
    effacees: list[str] = []
    reponses_effacees: set[str] = set()

    def reponses_de(ids: list[str]) -> set[str]:
        return {
            str(r["response"])
            for rid_ in ids
            for r in store.query("SELECT response FROM results WHERE run_id=?", (rid_,))
            if r["response"]
        }

    if run_ref:
        try:
            rid = store.resolve_run(run_ref)
        except KeyError as e:
            restes, reponses_restantes = (
                restes_de_campagne(cfg.dossier_mission, run_ref)
                if cfg.dossier_mission and re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6,}", run_ref)
                else (False, set())
            )
            if not restes:
                print(f"ERREUR : {e}")
                raise typer.Exit(2) from e
            print(f"{run_ref} n'est plus en base : effacement de ses restes (sauvegardes, rapports).")
            rid = run_ref
            reponses_effacees |= reponses_restantes
        effacees.append(rid)
    if before:
        effacees += [str(r["id"]) for r in store.query("SELECT id FROM runs WHERE created_at < ?", (before,))]
    reponses_effacees |= reponses_de(effacees)
    rapports = 0
    if cfg.dossier_mission is not None:
        rapports = effacer_traces(
            cfg.dossier_mission,
            effacees,
            relectures=reviews,
            avant=before,
            reponses=reponses_effacees,
            gardees={
                str(r["response"])
                for r in store.query("SELECT run_id, response FROM results WHERE response IS NOT NULL")
                if r["run_id"] not in effacees
            },
        )
    if run_ref and store.purge_run(rid):
        print(f"Campagne supprimée : {rid}")
    if before:
        print(f"{store.purge_before(before)} campagne(s) antérieure(s) à {before} supprimée(s).")
    if reviews:
        print(f"{store.purge_reviews(before)} relecture(s) humaine(s) supprimée(s).")
    if cfg.dossier_mission is not None:
        # En mission, l'effacement va jusqu'au bout : base compactée (pas de reste dans les pages libres),
        # rapports de ces campagnes, valeurs de la table que plus rien ne cite.
        store.vacuum()
        store.close()
        table = elaguer_table(cfg.dossier_mission)
        print(f"Mission : {rapports} rapport(s) effacé(s), table de correspondance élaguée ({table}).")
    elif vacuum:
        store.vacuum()
        print("Base SQLite compactée (VACUUM).")


def _date_iso(texte: str) -> bool:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(T.*)?", texte):
        return False
    try:
        datetime.fromisoformat(texte)
    except ValueError:
        return False
    return True


@app.command()
def backup(
    dest: Annotated[Path, typer.Argument(help="Chemin du fichier SQLite de sauvegarde.")],
) -> None:
    """Sauvegarde à chaud de la base SQLite (API online backup, sûre en mode WAL).

    En mission, la sauvegarde est écrite dans <mission>/sauvegardes/ (seul le nom du fichier est gardé) :
    la base du client ne sort jamais de son espace."""
    cfg = _cfg()
    if cfg.dossier_mission is not None:
        # Purgé avec la mission (purger_echues).
        dest = cfg.dossier_mission / "sauvegardes" / cfg.nom_de_fichier(dest.name)
        dest.parent.mkdir(parents=True, exist_ok=True)
    store = Store(cfg.db)
    pseudo = cfg.pseudonymiseur()
    store.backup(dest, marque=pseudo.marque() if pseudo is not None else 0)
    print(f"Sauvegarde écrite : {dest.as_posix()}")


@app.command()
def restore(
    source: Annotated[
        Path,
        typer.Argument(help="Sauvegarde SQLite produite par evalab backup (en mission : son nom suffit)."),
    ],
    force: Annotated[
        bool, typer.Option("--force", help="Remplacer une base qui contient déjà des campagnes.")
    ] = False,
) -> None:
    """Restaure une sauvegarde dans la base configurée (celle de la mission avec --mission)."""
    cfg = _cfg()
    if cfg.dossier_mission is not None and source.name == str(source):
        sauvegardes = cfg.dossier_mission / "sauvegardes"
        # Comme backup (nom pseudonymisé) ; ou tel que tapé : sauvegarde écrite avant l'ajout du nom à noms.txt.
        candidates = [sauvegardes / cfg.nom_de_fichier(source.name), sauvegardes / source.name]
        de_la_mission = next((c for c in candidates if c.is_file()), candidates[0])
        if de_la_mission.is_file() or not source.is_file():
            source = de_la_mission
    if not source.is_file():
        print(f"ERREUR : sauvegarde introuvable : {source.as_posix()}")
        raise typer.Exit(2)
    try:
        cfg.exiger_hors_autre_mission(source)
    except JeuAbsent as e:
        print(
            f"ERREUR : {source.name} est une sauvegarde d'une autre mission (ses jetons viennent d'une autre "
            "table et son échéance est la sienne) : restauration refusée."
        )
        raise typer.Exit(2) from e
    pseudo = cfg.pseudonymiseur()
    if pseudo is not None and any(pseudo.contient_donnee(t, noms=False) for t in Store.textes_libres(source)):
        print(
            f"ERREUR : {source.as_posix()} porte des données personnelles en clair (base remplie hors de "
            "la mission ?) : restauration refusée. Relance ces campagnes dans la mission."
        )
        raise typer.Exit(2)
    marque, jetons = (
        (0, "") if pseudo is None else (Store.marque(source), texte_sqlite(source).decode("utf-8"))
    )
    if pseudo is not None and not pseudo.reconnait(marque, jetons):
        print(
            f"ERREUR : {source.name} vient d'une autre table de correspondance (autre mission, ou mission recréée "
            "depuis) : ses jetons désigneraient d'autres personnes que ceux de cette mission. Restaure-la dans "
            "une mission neuve (« evalab mission init »), avant tout import."
        )
        raise typer.Exit(2)
    try:
        Store.restore(source, cfg.db, force=force)
    except (FileExistsError, ValueError) as e:
        print(f"Restauration refusée : {e}")
        raise typer.Exit(1) from e
    if pseudo is not None:
        pseudo.adopte(marque, jetons)
    print(f"Base restaurée depuis {source.as_posix()} : {cfg.db.as_posix()}")


@app.command()
def demo() -> None:
    """Peuple la base avec une démo locale hors ligne (v1 + DocsAssistant nu vs protégé par LLM-Shield)."""
    from evalab.demo import seed_demo

    cfg = _cfg()
    _hors_mission(cfg, "demo", "elle note des campagnes de démonstration sans juge")
    runs_demo = seed_demo(cfg)
    print("Démo hors ligne prête :")
    print(f"  - v1 prudent vs régression : evalab compare {runs_demo.v1_ok} {runs_demo.v1_degraded}")
    print(
        f"  - DocsAssistant nu vs LLM-Shield : evalab compare {runs_demo.rag_unshielded} {runs_demo.rag_shielded} -d docs-assistant-shield"
    )
    print("  - Tableau de bord : evalab serve (http://127.0.0.1:8777)")


from evalab import cli_regression  # noqa: E402  (enregistré après les commandes de base)

cli_regression.register(app)

if __name__ == "__main__":
    app()
