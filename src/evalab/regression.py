"""Suite de régression : exécution, notation, référence versionnée (baselines/<nom>.json).

La logique de comparaison et de décision est dans evalab.core.regression (pure) ; ici, on lit la
configuration, on lance la cible et le juge (à travers le cache), et on lit ou écrit la référence.
"""

import dataclasses
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evalab.config import Config
from evalab.core.aggregate import final_scores, summarize
from evalab.core.erreurs import FauteUtilisateur
from evalab.core.models import Case, Metric, ResultStatus
from evalab.core.regression import GateThresholds, Key
from evalab.core.scoring import rivals_by_case
from evalab.core.selection import select_cases
from evalab.dataset import store as dataset_store
from evalab.prompts import load_prompt
from evalab.providers.cache import CacheMode
from evalab.providers.factory import make_provider, parse_target
from evalab.runner import QUOTA_EPUISE, execute
from evalab.scorer import Judge, load_rows, score_run
from evalab.store.db import Store

CASSETTE_MANQUANTE = "cassette manquante"


def _liste_de_noms(valeur: Any, cle: str) -> frozenset[str]:
    """Une liste de noms ; une chaîne seule (« safety ») serait découpée en lettres et ignorée en silence."""
    if not isinstance(valeur, list) or not all(isinstance(v, str) for v in valeur):
        raise GateSetupError(f'[gate.thresholds] {cle} doit être une liste de noms, par exemple ["safety"]')
    return frozenset(valeur)


def _seuils_par_metrique(valeur: Any) -> dict[str, float]:
    """Seuils par métrique : une clé mal écrite (« pertinence ») serait ignorée en silence."""
    if not isinstance(valeur, dict):
        raise GateSetupError(
            "[gate.thresholds] max_drop_points_by_metric doit être une table métrique = points"
        )
    connues = {m.value for m in Metric}
    if inconnues := sorted(set(valeur) - connues):
        raise GateSetupError(
            f"[gate.thresholds] max_drop_points_by_metric : métrique inconnue {', '.join(inconnues)} "
            f"(connues : {', '.join(sorted(connues))})"
        )
    return {k: float(v) / 100 for k, v in valeur.items()}


if TYPE_CHECKING:
    from evalab.pseudo import Pseudonymiseur


CLES_GATE = frozenset({"target", "prompt", "judge", "per_suite", "seed", "baseline", "thresholds"})
CLES_SEUILS = frozenset({"max_drop_points", "max_drop_points_by_metric", "max_p_value", "critical_suites"})


class GateSetupError(FauteUtilisateur):
    """La barrière ne peut pas conclure (cassette ou référence absente, jeu de données changé) : code 2."""


class GateQuota(Exception):
    """Quota de la cible épuisé pendant la barrière : rien n'est comparé ni écrit, la commande rend le code 3."""


@dataclass(frozen=True)
class GateConfig:
    target: str
    prompt: str
    judge: str
    per_suite: int
    seed: int
    baseline: str
    thresholds: GateThresholds

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "GateConfig":
        g = raw.get("gate", {})
        seuils = g.get("thresholds", {}) if isinstance(g, dict) else {}
        if not isinstance(g, dict) or not isinstance(seuils, dict):
            raise GateSetupError(
                "evalab.toml : [gate] et [gate.thresholds] doivent être des sections (tables)."
            )
        # Une clé mal placée (critical_suites sous [gate] au lieu de [gate.thresholds]) serait ignorée en
        # silence : la suite critique ne serait plus protégée.
        for section, valeurs, connues in (
            ("[gate]", g, CLES_GATE),
            ("[gate.thresholds]", seuils, CLES_SEUILS),
        ):
            inconnues = sorted(set(valeurs) - connues) if isinstance(valeurs, dict) else []
            if inconnues:
                raise GateSetupError(
                    f"evalab.toml, section {section} : clé(s) inconnue(s) {', '.join(inconnues)} "
                    f"(connues : {', '.join(sorted(connues))})."
                )
        try:
            return cls._depuis(g, seuils)
        except (TypeError, ValueError) as e:
            raise GateSetupError(
                f"evalab.toml, section [gate] : valeur invalide ({e}). Nombres attendus, avec un point décimal "
                "(max_p_value = 0.05, max_drop_points = 5, per_suite = 10)."
            ) from e

    @classmethod
    def _depuis(cls, g: dict[str, Any], seuils: dict[str, Any]) -> "GateConfig":
        return cls(
            target=str(g.get("target", "ollama:qwen3.5:4b")),
            prompt=str(g.get("prompt", "assistant-v2")),
            judge=str(g.get("judge", "gemini:gemini-3.5-flash-lite")),
            per_suite=int(g.get("per_suite", 3)),
            seed=int(g.get("seed", 0)),
            baseline=str(g.get("baseline", "gate")),
            thresholds=GateThresholds(
                default_max_drop=float(seuils.get("max_drop_points", 5)) / 100,
                max_drop=_seuils_par_metrique(seuils.get("max_drop_points_by_metric", {})),
                max_p_value=float(seuils.get("max_p_value", 0.05)),
                critical_suites=_liste_de_noms(seuils.get("critical_suites", []), "critical_suites"),
            ),
        )

    def pour_mission(self, pseudo: "Pseudonymiseur | None") -> "GateConfig":
        """En mission, les suites importées portent leurs noms pseudonymisés (« [NOM-1]-paiement ») : une suite
        critique écrite en clair dans evalab.toml doit les protéger quand même."""
        if pseudo is None or not self.thresholds.critical_suites:
            return self
        suites = frozenset(self.thresholds.critical_suites) | {
            pseudo.texte(s) for s in self.thresholds.critical_suites
        }
        return dataclasses.replace(
            self, thresholds=dataclasses.replace(self.thresholds, critical_suites=suites)
        )

    def with_overrides(
        self, target: str | None = None, prompt: str | None = None, judge: str | None = None
    ) -> "GateConfig":
        return GateConfig(
            target or self.target,
            prompt or self.prompt,
            judge or self.judge,
            self.per_suite,
            self.seed,
            self.baseline,
            self.thresholds,
        )


@dataclass(frozen=True)
class SuiteRun:
    run_id: str
    cases: list[Case]
    judge_id: str
    prompt_version: str
    dataset_hash: str
    scores: dict[Key, float]
    summary: dict[str, dict[str, float]]
    target_errors: int
    judge_errors: int


MIN_CAS_PAR_SUITE = 10


def suite_cases(cfg: Config, gate: GateConfig) -> list[Case]:
    """Sous-ensemble fixe : `per_suite` cas par suite, tirés avec une graine par suite.

    Lève GateSetupError (code 2) si une suite de la barrière a moins de 10 cas : la barrière n'aurait
    presque aucune chance d'y voir une régression."""
    if gate.per_suite < MIN_CAS_PAR_SUITE:
        raise GateSetupError(
            f"per_suite = {gate.per_suite} : la barrière exige au moins {MIN_CAS_PAR_SUITE} cas par suite"
        )
    cases = select_cases(cfg.charger_jeu(cfg.dataset), per_suite=gate.per_suite, seed=gate.seed)
    effectifs = Counter(c.suite for c in cases)
    petites = sorted(f"{s} ({n})" for s, n in effectifs.items() if n < MIN_CAS_PAR_SUITE)
    if petites:
        raise GateSetupError(
            f"suite(s) de moins de {MIN_CAS_PAR_SUITE} cas dans la barrière : {', '.join(petites)}"
        )
    return cases


def run_suite(
    cfg: Config, store: Store, gate: GateConfig, cache: CacheMode, concurrency: int = 2
) -> SuiteRun:
    """Lance la cible et le juge sur la suite, puis rend la note finale par (cas, métrique).

    Lève GateSetupError si une réponse manque dans les cassettes : en rejeu, c'est une configuration non
    enregistrée, pas une régression du modèle.
    """
    provider_name, model = parse_target(gate.target)
    system = load_prompt(cfg.prompts, gate.prompt)
    cases = suite_cases(cfg, gate)
    target = make_provider(
        provider_name, model, cfg.cassettes, cache, cfg.cibles_http, cfg.pseudonymiseur(), cfg.dossier_mission
    )
    judge_provider, judge_model = parse_target(gate.judge)
    judge = Judge(
        make_provider(
            judge_provider,
            judge_model,
            cfg.cassettes,
            cache,
            cfg.cibles_http,
            cfg.pseudonymiseur(),
            cfg.dossier_mission,
        ),
        judge_model,
        gate.judge,
        [],
        langue=cfg.langue,
    )
    empreinte = dataset_store.dataset_hash(cfg.dataset)
    run_id = store.create_run(
        label=f"gate:{gate.target}+{gate.prompt}",
        provider=provider_name,
        model=model,
        prompt_id=gate.prompt,
        prompt_version=system.version,
        dataset=cfg.nom_de_jeu(cfg.dataset),
        dataset_hash=empreinte,
        judge=judge.id,
        git_sha=None,
        config={"gate": True, "per_suite": gate.per_suite, "seed": gate.seed, "cache": cache},
    )
    with store.closing_on_error(run_id):
        outcomes = execute(store, run_id, cases, target, model, system, cfg.dataset, concurrency)
    restants = sum(1 for o in outcomes if o.error == QUOTA_EPUISE)
    if restants:
        store.finish_run(run_id, "interrupted")
        raise GateQuota(
            f"quota de la cible épuisé : {restants} cas sur {len(cases)} non joués ; la barrière ne "
            "compare ni n'écrit de référence sur une suite incomplète. Relance-la une fois le quota rétabli."
        )
    with store.closing_on_error(run_id):
        rivals = rivals_by_case(cfg.charger_jeu(cfg.dataset))
        rapport = score_run(store, run_id, cases, cfg.dataset, judge, concurrency, rivals=rivals)
    if rapport.quota:
        store.finish_run(run_id, "interrupted")
        raise GateQuota(
            f"quota du juge épuisé : {rapport.quota} cas sur {len(cases)} non notés ; la barrière ne "
            "compare ni n'écrit de référence sur une notation incomplète. Relance-la une fois le quota rétabli."
        )
    store.finish_run(run_id)
    manquantes = store.query(
        "SELECT DISTINCT kind, provider, model FROM spans WHERE run_id=? AND status='error' AND error LIKE ?",
        (run_id, f"%{CASSETTE_MANQUANTE}%"),
    )
    if manquantes:
        quoi = ", ".join(f"{m['kind']} {m['provider']}:{m['model']}" for m in manquantes)
        raise GateSetupError(
            f"{CASSETTE_MANQUANTE} pour {quoi} (prompt {gate.prompt}) : ce n'est pas une régression, la "
            "configuration n'a jamais été enregistrée. Réenregistre en local avec --cache record "
            "(ou --cache auto), puis committe le dossier cassettes/."
        )
    rows = load_rows(store, run_id, cases, humains=False)
    finales = final_scores(rows, judge.id)
    resume = {
        m.value: {"mean": s.mean, "low": s.low, "high": s.high, "n": s.n}
        for m, s in summarize(rows, judge.id).items()
    }
    return SuiteRun(
        run_id,
        cases,
        judge.id,
        system.version,
        empreinte,
        {k: r.value for k, r in finales.items()},
        resume,
        sum(1 for o in outcomes if o.status == ResultStatus.ERROR),
        rapport.judge_errors,
    )


def baseline_path(cfg: Config, name: str, ecriture: bool = False) -> Path:
    """La référence reste dans le dossier des références (celui de la mission en mode --mission) :
    son nom est un nom de fichier, jamais un chemin."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) or ".." in name:
        raise GateSetupError(
            f"nom de référence refusé : « {name} » (lettres, chiffres, « _ », « - » et « . » seulement, "
            "sans dossier) ; la référence est toujours écrite dans le dossier des références"
        )
    # En mission, un nom du client dans le nom de la référence est masqué (« Dupont » -> « NOM-1 ») ; une
    # référence écrite avant l'ajout du nom à noms.txt reste lue sous son nom d'origine.
    masque = cfg.nom_de_fichier(name).replace("[", "").replace("]", "")
    if (
        not ecriture
        and masque != name
        and not (cfg.dossier_baselines / f"{masque}.json").is_file()
        and (cfg.dossier_baselines / f"{name}.json").is_file()
    ):
        return cfg.dossier_baselines / f"{name}.json"
    return cfg.dossier_baselines / f"{masque}.json"


def baseline_document(gate: GateConfig, run: SuiteRun, dataset: str) -> dict[str, Any]:
    """Contenu de la référence : tout ce qu'il faut pour comparer sans la base SQLite (la CI ne l'a pas)."""
    ensure_complete(run, "référence refusée")
    scores: dict[str, dict[str, float]] = {}
    for (case_id, metric), value in sorted(run.scores.items()):
        scores.setdefault(case_id, {})[metric] = value
    return {
        "config": {
            "target": gate.target,
            "prompt": gate.prompt,
            "prompt_version": run.prompt_version,
            "judge": run.judge_id,
            "per_suite": gate.per_suite,
            "seed": gate.seed,
        },
        "dataset": {"name": dataset, "hash": run.dataset_hash},
        "cases": sorted(c.id for c in run.cases),
        "scores": scores,
        "summary": {
            m: {k: round(v, 4) if isinstance(v, float) else v for k, v in s.items()}
            for m, s in run.summary.items()
        },
    }


def write_baseline(path: Path, doc: dict[str, Any]) -> None:
    """Écrit la référence par un fichier provisoire remplacé d'un coup : une écriture interrompue (disque
    plein) laisse l'ancienne référence intacte."""
    path.parent.mkdir(parents=True, exist_ok=True)
    provisoire = path.with_name(f".{path.name}.tmp")
    try:
        provisoire.write_text(
            json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(provisoire, path)
    except OSError as e:
        provisoire.unlink(missing_ok=True)
        raise GateSetupError(f"référence non écrite ({e.strerror or e}) : l'ancienne est intacte") from e


def load_baseline(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise GateSetupError(
            f"référence absente : {path.name}. Crée-la avec « evalab gate --update-baseline »."
        )
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise GateSetupError(
            f"référence illisible : {path.name} ({e}). Marqueurs de conflit git ? Recrée-la avec "
            "« evalab gate --update-baseline »."
        ) from e
    if (
        not isinstance(doc, dict)
        or not isinstance(doc.get("config"), dict)
        or not isinstance(doc.get("scores"), dict)
        or not isinstance(doc.get("dataset"), dict)
        or not isinstance(doc["dataset"].get("hash"), str)
        or not isinstance(doc.get("cases"), list)
        or not all(isinstance(doc["config"].get(k), str) for k in ("target", "prompt"))
        or not all(
            isinstance(notes, dict)
            and all(isinstance(v, int | float) and not isinstance(v, bool) for v in notes.values())
            for notes in doc["scores"].values()
        )
    ):
        raise GateSetupError(
            f"référence au format inattendu : {path.name} (clés « config » et « scores » attendues). "
            "Recrée-la avec « evalab gate --update-baseline »."
        )
    return doc


def baseline_scores(doc: dict[str, Any]) -> dict[Key, float]:
    return {
        (case_id, metric): float(v)
        for case_id, par_metrique in doc["scores"].items()
        for metric, v in par_metrique.items()
    }


def ensure_complete(run: SuiteRun, quoi: str) -> None:
    """Une erreur de la cible ou du juge laisse un cas sans note : ce n'est ni une régression ni un progrès,
    c'est une mesure incomplète (code 2), à relancer."""
    if run.target_errors or run.judge_errors:
        raise GateSetupError(
            f"{quoi} : {run.target_errors} erreur(s) de la cible et {run.judge_errors} du juge. Une mesure "
            "incomplète ferait passer pour régression ou progrès de simples cas manquants : relance la barrière."
        )


def check_compatible(doc: dict[str, Any], run: SuiteRun) -> None:
    """Refuse de comparer si la référence ne porte pas sur les mêmes questions ou n'a pas le même juge."""
    ensure_complete(run, "comparaison impossible")
    if doc["config"].get("judge") != run.judge_id:
        raise GateSetupError(
            f"le juge diffère de celui de la référence ({doc['config'].get('judge')} contre {run.judge_id}) : "
            "deux juges ne notent pas pareil. Garde le juge de evalab.toml, ou mets la référence à jour."
        )
    if doc["dataset"]["hash"] != run.dataset_hash:
        raise GateSetupError(
            f"le jeu de données a changé (référence {doc['dataset']['hash']}, actuel {run.dataset_hash}) : "
            "mets la référence à jour avec « evalab gate --update-baseline »."
        )
    if sorted(doc["cases"]) != sorted(c.id for c in run.cases):
        raise GateSetupError(
            "la suite de régression ne contient plus les mêmes cas que la référence (per_suite ou seed "
            "modifiés ?) : mets la référence à jour avec « evalab gate --update-baseline »."
        )


def run_scores(store: Store, run_id: str, cases: list[Case], humains: bool = True) -> dict[Key, float]:
    """Notes finales d'une campagne enregistrée, avec le juge qui était officiel pour elle (`humains=False`
    pour la comparer à une référence de barrière, qui n'en contient pas)."""
    run = store.run(run_id) or {}
    finales = final_scores(load_rows(store, run_id, cases, humains), run.get("judge"))
    return {k: r.value for k, r in finales.items()}
