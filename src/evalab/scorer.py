"""Note une campagne : contrôles exacts, puis LLM juge (optionnel). Rejouable avec un autre juge."""

import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evalab.core.aggregate import ScoreRow
from evalab.core.judge import TEXTES, JudgeExample, JudgeParseError, judge_id, judge_prompt, parse_verdict
from evalab.core.langue import LANGUE_DEFAUT, Langue
from evalab.core.models import Case, ResultStatus, Score, empreinte_cas
from evalab.core.scoring import SOURCE, SOURCE_RULE, exact_scores, rivals_by_case
from evalab.providers.base import ChatProvider, ChatRequest
from evalab.providers.retry import QuotaEpuise
from evalab.runner import traced_call
from evalab.store.db import Store

RAPPEL_JSON = TEXTES["fr"].rappel_json


@dataclass
class Judge:
    provider: ChatProvider
    model: str
    spec: str  # « gemini:gemini-3.5-flash »
    examples: list[JudgeExample]
    blind: bool = False  # sans la référence : sert à étalonner le juge sans lui souffler la réponse
    langue: Langue = LANGUE_DEFAUT  # grille et consignes du juge (GRILLE B5)

    @property
    def id(self) -> str:
        return judge_id(self.spec, self.examples, self.blind, self.langue)


QUOTA = "quota"


@dataclass
class ScoringReport:
    judged: int = 0
    judge_errors: int = 0
    sautes: int = 0  # cas non notés : plafond de coût atteint
    quota: int = 0  # cas non notés : quota du juge épuisé (la notation s'arrête, code 3)
    deja: int = 0  # cas déjà notés par ce juge (reprise) : pas rappelés
    juge_garde: bool = False  # autre juge qui n'a pas tout noté : le juge officiel reste le précédent


def ask_judge(
    store: Store,
    run_id: str,
    judge: Judge,
    case: Case,
    response: str,
    image: bytes | None,
    kind: str = "judge",
    temperature: float = 0.0,
    seed: int = 0,
    transcription: list[dict[str, Any]] | None = None,
) -> list[Score]:
    """Un appel au juge, une nouvelle tentative si le JSON est illisible ; les deux sont tracés."""
    prompt = judge_prompt(
        case,
        response,
        judge.examples,
        image_sent=image is not None,
        blind=judge.blind,
        transcription=transcription,
        langue=judge.langue,
    )
    textes = TEXTES[judge.langue]
    for tentative in range(2):
        req = ChatRequest(
            model=judge.model,
            system=textes.system,
            user=prompt + (textes.rappel_json if tentative else ""),
            image=image,
            temperature=temperature,
            seed=seed,
            max_tokens=400,
            json_mode=True,
        )
        r = traced_call(store, judge.provider, req, run_id, case.id, kind)
        try:
            return parse_verdict(r.text, case, judge.id)
        except JudgeParseError:
            if tentative == 1:
                raise
    raise AssertionError("inatteignable")


def judge_case(
    store: Store,
    run_id: str,
    judge: Judge,
    case: Case,
    response: str,
    image: bytes | None,
    kind: str = "judge",
    transcription: list[dict[str, Any]] | None = None,
) -> None:
    for s in ask_judge(store, run_id, judge, case, response, image, kind, transcription=transcription):
        store.save_score(run_id, case.id, s.metric, s.value, s.source, s.rationale)


def _transcription(meta: object) -> list[dict[str, Any]] | None:
    """Conversation enregistrée par le runner (meta.conversation), ou None."""
    try:
        brut = json.loads(meta) if isinstance(meta, str) else meta
        conversation = brut.get("conversation") if isinstance(brut, dict) else None
        tours = json.loads(conversation) if isinstance(conversation, str) else conversation
    except ValueError:
        return None
    return tours if isinstance(tours, list) else None


def score_run(
    store: Store,
    run_id: str,
    cases: list[Case],
    dataset_dir: Path,
    judge: Judge | None,
    concurrency: int = 4,
    on_progress: Callable[[int, int], None] | None = None,
    official: bool = True,
    rivals: dict[str, list[str]] | None = None,
    arret: Callable[[], bool] | None = None,
) -> ScoringReport:
    """Note une campagne. `official=False` (étalonnage) : le juge ne devient pas celui de la campagne et ses
    appels sont tracés à part, pour ne pas fausser le coût et la latence de la campagne.

    `rivals` : réponses concurrentes par cas, à calculer sur le jeu complet quand `cases` n'en est qu'un
    sous-ensemble (barrière), pour que la note d'une réponse ne dépende pas du tirage."""
    par_id = {c.id: c for c in cases}
    concurrentes = rivals if rivals is not None else rivals_by_case(cases)
    resultats = store.query(
        "SELECT case_id, response, meta FROM results WHERE run_id=? AND status=?", (run_id, ResultStatus.OK)
    )
    resultats = [r for r in resultats if r["case_id"] in par_id]
    report = ScoringReport()
    # Les contrôles déterministes sont recalculés à chaque fois : une règle corrigée ne laisse pas d'anciennes notes.
    store.delete_scores(run_id, (SOURCE, SOURCE_RULE))
    for r in resultats:
        for s in exact_scores(par_id[r["case_id"]], r["response"] or "", concurrentes.get(r["case_id"], ())):
            store.save_score(run_id, r["case_id"], s.metric, s.value, s.source, s.rationale)
    if judge is None:
        return report
    if not official:
        officiel = store.query("SELECT judge FROM runs WHERE id=?", (run_id,))
        if officiel and officiel[0]["judge"] == judge.id:
            # Étalonner le juge de la campagne mesure ses notes officielles : les rejouer les écraserait.
            officielles = store.query(
                "SELECT DISTINCT case_id FROM scores WHERE run_id=? AND source=?", (run_id, judge.id)
            )
            report.judged = sum(n["case_id"] in par_id for n in officielles)
            return report
    changement_de_juge = False
    if official:
        actuel = store.query("SELECT judge FROM runs WHERE id=?", (run_id,))
        changement_de_juge = bool(actuel and actuel[0]["judge"] and actuel[0]["judge"] != judge.id)
        if not changement_de_juge:
            store.set_judge(run_id, judge.id)
        # Reprise après un quota épuisé : les cas déjà notés par ce même juge (même modèle, même consigne)
        # ne sont pas repayés, sinon chaque reprise retombe sur le quota avant d'atteindre les derniers.
        notes = {
            n["case_id"]
            for n in store.query(
                "SELECT DISTINCT case_id FROM scores WHERE run_id=? AND source=?", (run_id, judge.id)
            )
        }
        report.deja = sum(r["case_id"] in notes for r in resultats)
        resultats = [r for r in resultats if r["case_id"] not in notes]
    kind = "judge" if official else "calibration"

    quota = threading.Event()

    def one(r: dict[str, str]) -> bool | str | None:
        if arret is not None and arret():
            return None
        if quota.is_set():
            return QUOTA
        case = par_id[r["case_id"]]
        try:
            image = (
                (dataset_dir / case.image).read_bytes()
                if case.image and judge.provider.supports_images
                else None
            )
            judge_case(
                store, run_id, judge, case, r["response"] or "", image, kind, _transcription(r["meta"])
            )
        # Quota épuisé : inutile d'insister sur les cas suivants, la notation s'arrête.
        except QuotaEpuise:
            quota.set()
            return QUOTA
        # Erreur réseau, JSON illisible, image absente : un cas perdu, pas toute la notation.
        except Exception:
            return False
        return True

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for i, ok in enumerate(pool.map(one, resultats), start=1):
            if ok is None:
                report.sautes += 1
            elif isinstance(ok, str):
                report.quota += 1
            else:
                report.judged += ok
                report.judge_errors += not ok
            if on_progress:
                on_progress(i, len(resultats))
    if changement_de_juge and not (report.judge_errors or report.quota or report.sautes):
        store.set_judge(run_id, judge.id)  # tous les cas notés : le nouveau juge prend la place de l'ancien
    report.juge_garde = changement_de_juge and bool(report.judge_errors or report.quota or report.sautes)
    return report


def load_rows(store: Store, run_id: str, cases: list[Case], humains: bool = True) -> list[ScoreRow]:
    """Notes d'une campagne. `humains=False` (barrière) : sans les relectures de la base locale, que la CI
    du client n'a pas ; la référence et la campagne comparée doivent se mesurer de la même façon."""
    suites = {c.id: c.suite for c in cases}
    rows = [
        ScoreRow(r["case_id"], r["metric"], r["value"], r["source"], suites.get(r["case_id"], ""))
        for r in store.query("SELECT * FROM scores WHERE run_id=?", (run_id,))
    ]
    if humains:
        rows += [
            ScoreRow(r["case_id"], r["metric"], r["value"], "human", suites.get(r["case_id"], ""))
            for r in store.reviews_for_run(run_id, empreintes={c.id: empreinte_cas(c) for c in cases})
        ]
    return rows
