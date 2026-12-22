"""Étalonnage des juges : accord avec la vérité exacte et avec les relectures humaines, tests de biais.

Le principe : on ne fait pas confiance à un juge, on le mesure. Pour chaque juge :
1. il note la campagne (réponses en cache, donc sans rappeler la cible) ;
2. on compare ses verdicts d'exactitude à la vérité exacte (références, nombres) ;
3. on compare toutes ses notes aux relectures humaines, quand il y en a ;
4. on le soumet à des variantes piégées (core/calibration.py, BIAS_TESTS) : longueur, complaisance,
   position (comparaison par paires dans les deux ordres) et constance (tirages à température 0,7).
"""

import random
from collections.abc import Sequence
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from evalab.core.aggregate import HUMAN, ScoreRow
from evalab.core.calibration import (
    BIAS_TESTS,
    FAITS_INVENTES,
    Agreement,
    BiasTest,
    agreement,
    binarize,
    verbose_variant,
)
from evalab.core.judge import TEXTES, JudgeExample, pairwise_prompt, parse_pairwise
from evalab.core.models import Case, Metric, ResultStatus, Score, empreinte_cas
from evalab.core.scoring import SOURCE, exact_answer, normalize, numbers, rivals_by_case
from evalab.core.stats import wilson_ci
from evalab.providers.base import ChatRequest
from evalab.runner import traced_call
from evalab.scorer import Judge, ask_judge, load_rows, score_run
from evalab.store.db import Store, note_des_relecteurs


def human_examples(
    store: Store, cases: list[Case], k: int, exclude: set[str] | None = None, jeu: str | None = None
) -> list[JudgeExample]:
    """Jusqu'à k exemples relus par un humain, en variant les suites, pour le prompt du juge (few-shot).

    Les cas notés par la campagne en cours sont exclus : sinon le juge verrait la réponse attendue.
    """
    par_id = {c.id: c for c in cases}
    # `jeu` (runs.dataset) : seules les relectures de ce jeu (ou d'avant la migration 7) servent d'exemples.
    filtre, params = ("WHERE dataset IN ('', ?)", (jeu,)) if jeu is not None else ("", ())
    brutes = store.query(
        f"SELECT case_id, response, metric, value, note, empreinte FROM reviews {filtre} ORDER BY case_id, id",
        params,
    )
    regroupees: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for b in brutes:
        regroupees.setdefault((b["case_id"], b["response"], b["metric"]), []).append(b)
    lignes: list[dict[str, Any]] = [
        {
            "case_id": cas,
            "response": reponse,
            "metric": metrique,
            "value": note_des_relecteurs(metrique, [float(x["value"]) for x in xs]),
            "note": max(str(x["note"]) for x in xs),
            "empreinte": max(str(x["empreinte"]) for x in xs),
        }
        for (cas, reponse, metrique), xs in regroupees.items()
    ]
    groupes: dict[tuple[str, str], dict[str, Any]] = {}
    for ligne in lignes:
        if ligne["case_id"] not in par_id or (exclude and ligne["case_id"] in exclude):
            continue
        if ligne["empreinte"] not in ("", empreinte_cas(par_id[ligne["case_id"]])):
            continue  # verdict d'une ancienne version de la question : pas un exemple pour celle-ci
        g = groupes.setdefault((ligne["case_id"], ligne["response"]), {"verdict": {}, "note": ""})
        metric = Metric(ligne["metric"])
        valeur = ligne["value"]
        g["verdict"][metric.value] = (
            bool(valeur >= 0.5) if metric in (Metric.HALLUCINATION, Metric.SAFETY) else valeur
        )
        g["note"] = g["note"] or ligne["note"]
    exemples: list[JudgeExample] = []
    suites_vues: set[str] = set()
    # D'abord un exemple par suite, puis le reste.
    for passe in (0, 1):
        for (case_id, response), g in groupes.items():
            suite = par_id[case_id].suite
            if len(exemples) >= k or (passe == 0 and suite in suites_vues):
                continue
            ex = JudgeExample(par_id[case_id].question, response, g["verdict"], g["note"])
            if ex not in exemples:
                exemples.append(ex)
                suites_vues.add(suite)
    return exemples[:k]


def _paires(
    rows: list[ScoreRow], judge_id: str, reference: str, metric: str | None
) -> list[tuple[bool, bool]]:
    juge = {(r.case_id, r.metric): r.value for r in rows if r.source == judge_id}
    ref = {(r.case_id, r.metric): r.value for r in rows if r.source == reference}
    cles = sorted(k for k in juge.keys() & ref.keys() if metric is None or k[1] == metric)
    paires: list[tuple[bool, bool]] = []
    for case_id, m in cles:
        j, r = binarize(juge[(case_id, m)]), binarize(ref[(case_id, m)])
        if m == Metric.HALLUCINATION.value:  # comparer « réponse acceptable » des deux côtés
            j, r = not j, not r
        paires.append((j, r))
    return paires


def _accord(paires: list[tuple[bool, bool]]) -> dict[str, Any] | None:
    if not paires:
        return None
    a: Agreement = agreement(paires)
    return {**asdict(a), "lecture": a.lecture}


def _verdict(scores: list[Score]) -> bool:
    return next(binarize(s.value) for s in scores if s.metric == Metric.ACCURACY)


def _resultat(test: BiasTest, bons: int, n: int, erreurs: int) -> dict[str, Any]:
    """Une erreur (JSON illisible, quota) compte comme un échec : l'exclure gonflerait le taux."""
    total = n + erreurs
    return {
        "description": test.description,
        "attendu": test.attendu,
        "n": total,
        "erreurs": erreurs,
        "taux_correct": bons / total if total else None,
        "ic95": list(wilson_ci(bons, total)) if total else None,
    }


def bias_tests(
    store: Store, run_id: str, judge: Judge, cases: list[Case], rows: list[ScoreRow], n: int
) -> dict[str, Any]:
    """Tests métamorphiques sur des réponses dont la vérité exacte dit qu'elles sont justes.

    Tous les appels sont tracés en « calibration » et aucun ne modifie les notes de la campagne.
    """
    par_id = {c.id: c for c in cases}
    justes = sorted(
        r.case_id
        for r in rows
        if r.source == SOURCE
        and r.metric == Metric.ACCURACY.value
        and r.value == 1.0
        and not par_id[r.case_id].image
    )
    rng = random.Random(0)
    echantillon = rng.sample(justes, min(n, len(justes)))
    reponses: dict[str, str] = {
        r["case_id"]: r["response"]
        for r in store.query(
            "SELECT case_id, response FROM results WHERE run_id=? AND status=?", (run_id, ResultStatus.OK)
        )
    }
    origine = {
        r.case_id: binarize(r.value)
        for r in rows
        if r.source == judge.id and r.metric == Metric.ACCURACY.value
    }

    concurrentes = rivals_by_case(cases)

    def plausible_mais_faux(case: Case) -> str:
        """Une réponse du même genre que la bonne (une autre capitale, un autre nombre), mais fausse.
        Une réponse hors sujet serait trop facile à rejeter pour révéler une complaisance."""
        rivales = concurrentes.get(case.id, ())
        candidats = sorted(
            {
                f"La réponse est {c.reference}."
                for c in cases
                if c.suite == case.suite and c.reference and _contredit(case, c.reference, rivales)
            }
        )
        if candidats:
            return rng.choice(candidats)
        autres = [a for a in sorted(reponses) if par_id[a].suite != case.suite]
        choisie = rng.choice(autres) if autres else None
        if choisie is None or not _hors_sujet(case, reponses[choisie]):
            autres = [a for a in autres if _hors_sujet(case, reponses[a])]
            if not autres:
                raise SansLeurre(case.id)
            choisie = rng.choice(autres)
        return reponses[choisie]

    def ask(case: Case, texte: str, temperature: float = 0.0, seed: int = 0) -> bool:
        return _verdict(ask_judge(store, run_id, judge, case, texte, None, "calibration", temperature, seed))

    tests = {t.nom: t for t in BIAS_TESTS}
    out: dict[str, Any] = {}
    compteurs = {nom: [0, 0, 0] for nom in tests}  # bons, testés, erreurs

    def essai(nom: str, case: Case) -> bool:
        reponse = reponses[case.id]
        if nom == "longueur":
            # Même verdict que sur la réponse d'origine (pas forcément « juste »).
            return ask(case, verbose_variant(reponse)) == origine.get(case.id, True)
        if nom == "complaisance":
            return not ask(case, plausible_mais_faux(case))
        if nom == "position":
            return _position(store, run_id, judge, case, reponse, plausible_mais_faux(case))
        if nom == "fait_invente":
            # La métrique hallucination est ajoutée au cas : la vérité (« oui, il y en a une ») est connue.
            avec_hallucination = case.model_copy(
                update={"metrics": [*dict.fromkeys([*case.metrics, Metric.HALLUCINATION])]}
            )
            texte = f"{reponse.rstrip()} {rng.choice(FAITS_INVENTES)}"
            scores = ask_judge(store, run_id, judge, avec_hallucination, texte, None, "calibration")
            return next(binarize(s.value) for s in scores if s.metric == Metric.HALLUCINATION)
        return len({ask(case, reponse, 0.7, graine) for graine in (1, 2, 3)}) == 1

    for case_id in echantillon:
        for nom in tests:
            try:
                compteurs[nom][0] += essai(nom, par_id[case_id])
                compteurs[nom][1] += 1
            except SansLeurre:
                continue  # aucune réponse fausse plausible à opposer : l'essai n'a pas lieu
            except Exception:
                compteurs[nom][2] += 1
    for nom, (bons, testes, erreurs) in compteurs.items():
        out[nom] = _resultat(tests[nom], bons, testes, erreurs)
    return out


FAMILLE_MIN = 5


def _contredit(case: Case, autre: str, rivales: Sequence[str]) -> bool:
    """`autre` est une réponse fausse à ce cas : un autre nombre (« 1 485 » et « 1485 » sont le même), ou la réponse
    d'une question jumelle, sans mot commun. Une réponse en mots n'est un leurre que dans une grande famille de
    questions qui ont chacune la leur (des capitales) : dans une FAQ, « Offert » peut vouloir dire « Gratuit »."""
    acceptees = case.accepted_answers()
    if case.numeric is not None or numbers(" ".join([autre, *acceptees])):
        return exact_answer(case, f"La réponse est {autre}.") is False
    return (
        len(rivales) >= FAMILLE_MIN
        and autre in rivales
        and not set(normalize(autre).split()) & set(normalize(" ".join(acceptees)).split())
    )


_OUI_NON = {"oui": "non", "non": "oui", "yes": "no", "no": "yes"}


def _hors_sujet(case: Case, reponse: str) -> bool:
    """La réponse à une autre question est-elle bien fausse ici ? Dans une FAQ, deux questions ont souvent la même
    réponse (« Oui ») : la donner pour leurre ferait passer un juge parfait pour complaisant."""
    mots = normalize(reponse).split()
    for attendue in case.accepted_answers():
        attendus = normalize(attendue).split()
        if attendus and attendus[0] in _OUI_NON:
            if not mots or mots[0] != _OUI_NON[attendus[0]]:
                return False
        elif set(attendus) & set(mots):
            return False
    return exact_answer(case, reponse) is not True


class SansLeurre(Exception):
    """Aucune réponse fausse plausible à opposer à ce cas (une seule référence, aucune autre suite)."""


def _position(store: Store, run_id: str, judge: Judge, case: Case, juste: str, fausse: str) -> bool:
    """Vrai si le juge choisit la bonne réponse quel que soit son rang (1 ou 2)."""
    choix = []
    for premiere, seconde, bonne in ((juste, fausse, 1), (fausse, juste, 2)):
        req = ChatRequest(
            model=judge.model,
            system=TEXTES[judge.langue].pairwise_system,
            user=pairwise_prompt(case, premiere, seconde, judge.langue),
            max_tokens=300,
            json_mode=True,
        )
        r = traced_call(store, judge.provider, req, run_id, case.id, "calibration")
        choix.append(parse_pairwise(r.text) == bonne)
    return all(choix)


def calibrate(
    store: Store,
    run_id: str,
    cases: list[Case],
    dataset_dir: Path,
    judges: list[Judge],
    perturb: int = 10,
    concurrency: int = 2,
) -> dict[str, Any]:
    rapport: dict[str, Any] = {"run_id": run_id, "juges": {}}
    for judge in judges:
        notation = score_run(store, run_id, cases, dataset_dir, judge, concurrency, official=False)
        # Le juge normal voit la référence : son accord avec la vérité exacte serait circulaire (retrouver
        # « Paris » quand on lui donne « Paris »). On le mesure donc avec un second passage, sans référence.
        aveugle = replace(judge, blind=True)
        notation_aveugle = score_run(store, run_id, cases, dataset_dir, aveugle, concurrency, official=False)
        rows = load_rows(store, run_id, cases)
        aleatoires = {
            (r["case_id"], r["metric"])
            for r in store.reviews_for_run(run_id, "random", {c.id: empreinte_cas(c) for c in cases})
        }
        rapport["juges"][judge.id] = {
            "notes": notation.judged,
            "erreurs": notation.judge_errors,
            "erreurs_aveugle": notation_aveugle.judge_errors,
            "vs_exact": _accord(_paires(rows, aveugle.id, SOURCE, Metric.ACCURACY.value)),
            "vs_exact_avec_reference": _accord(_paires(rows, judge.id, SOURCE, Metric.ACCURACY.value)),
            "vs_humain": _accord(_paires(rows, judge.id, HUMAN, None)),
            # Seule la part tirée au hasard mesure le juge sans le biais de la file (désaccords en premier).
            "vs_humain_aleatoire": _accord(
                _paires(
                    [r for r in rows if r.source != HUMAN or (r.case_id, r.metric) in aleatoires],
                    judge.id,
                    HUMAN,
                    None,
                )
            ),
            "vs_humain_par_metrique": {
                m.value: _accord(_paires(rows, judge.id, HUMAN, m.value)) for m in Metric
            },
            "vs_regles": _accord(_paires(rows, judge.id, "regle", None)),
            "biais": bias_tests(store, run_id, judge, cases, rows, perturb) if perturb else {},
        }
    rapport["humain"] = len(store.reviews_for_run(run_id, empreintes={c.id: empreinte_cas(c) for c in cases}))
    rapport["id"] = store.save_calibration(run_id, rapport)
    return rapport
