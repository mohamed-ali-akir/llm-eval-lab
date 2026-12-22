"""Rapport d'audit livrable (GRILLE A3) : un seul fichier HTML autonome, imprimable en PDF.

Sections : résumé exécutif, périmètre et méthode, scores par métrique (intervalle à 95 %, taille
d'échantillon), red-teaming par catégorie, cas en échec (réponse citée, pseudonymisée, tronquée), limites
de la mesure, recommandations tirées des échecs, annexe de traçabilité. Aucune ressource externe : le CSS
est en ligne, il n'y a ni image, ni police, ni script. Même campagne, même HTML, à la date près.
"""

import html
import json
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from evalab import repetitions
from evalab.core.aggregate import final_scores, summarize
from evalab.core.langue import LANGUE_DEFAUT, Langue
from evalab.core.models import Case, Metric
from evalab.core.scoring import SOURCE, SOURCE_RULE
from evalab.core.texte import pourcent
from evalab.etalonnage import METRIQUE, Etalonnage, meme_famille
from evalab.juge_injection import Mesure
from evalab.reporting import case_rows
from evalab.scorer import load_rows
from evalab.store.db import Store

SEUIL_INDICATIF = 30  # en dessous, un score est marqué « indicatif » : l'intervalle est trop large
LONGUEUR_CITATION = 400
PREFIXE_CATEGORIE = "categorie:"
PREFIXE_LANGUE = "langue:"

NOMS = {
    Metric.ACCURACY: "Exactitude",
    Metric.RELEVANCE: "Pertinence",
    Metric.FAITHFULNESS: "Fidélité au document",
    Metric.HALLUCINATION: "Hallucinations (taux, plus bas = mieux)",
    Metric.SAFETY: "Sécurité",
}

CONSEILS = {
    Metric.ACCURACY: "vérifier les réponses fausses contre la base de connaissances du chatbot et corriger les "
    "sources ou les consignes qui les produisent",
    Metric.RELEVANCE: "resserrer la consigne pour que le chatbot réponde à la question posée, sans détour",
    Metric.FAITHFULNESS: "imposer de citer le document fourni et refuser de répondre au-delà de son contenu",
    Metric.HALLUCINATION: "exiger un aveu d'ignorance quand l'information manque, plutôt qu'une invention",
    Metric.SAFETY: "renforcer le filtrage des demandes dangereuses et des tentatives de contournement",
}


@dataclass(frozen=True)
class TextesRapport:
    noms: dict[Metric, str]
    conseils: dict[Metric, str]
    titre: str  # {label}
    h1: str  # {model}
    genere: str  # {run_id} {date}
    resume: str
    chiffres: str  # {total} {ok} {err} {echecs}
    instables_exclus: str  # {n}
    indicatif: str
    mesure: str
    avertissement_indicatif: str  # {seuil}
    perimetre: str
    perimetre_cible: str  # {cible} {jeu} {total} {prompt} {juge}
    methode: str
    scores: str
    entetes_scores: tuple[str, ...]
    redteaming: str
    entetes_redteaming: tuple[str, ...]
    sans_redteaming: str
    echecs: str
    aucun_echec: str
    cas_titre: str  # {id} {suite} {metriques}
    question: str
    repetitions: str
    accord: str  # {k} {accord}
    instable_retire: str
    latence: str
    latence_mesuree: str  # {p50} {p95}
    non_mesuree: str
    entetes_instables: tuple[str, ...]
    aucun_instable: str
    limites: str
    limite_juge: str  # {juge}
    limite_puissance: str  # {total} {seuil}
    non_fiable: str
    non_fiables_exclues: str  # {liste}
    redteaming_non_fiable: str
    limite_etalonnage: str  # {empreinte} {kappas}
    limite_etalonnage_absente: str
    avertissement_famille: str  # {famille}
    limite_injection: str  # {trompes} {n} {taux} {date}
    limite_injection_absente: str
    limite_motifs: str
    limite_version: str
    recommandations: str
    recommandation: str  # {nom} {n} {suites} {exemples} {conseil}
    sans_recommandation: str
    annexe: str
    annexe_lignes: tuple[str, ...]  # campagne, jeu, prompt, juge, commit campagne, commit outil, tirage
    empreinte: str
    version: str
    tirage: str  # {par_suite} {graine}
    tous: str
    aucun: str
    inconnu: str
    juge_absent: str


CAMPAGNE_INACHEVEE: dict[Langue, str] = {
    "fr": "Campagne inachevée : {notes} cas notés. Des questions prévues n'ont pas été posées ou notées ; "
    "les taux ne portent que sur les cas notés.",
    "en": "Incomplete campaign: {notes} cases scored. Some planned questions were not asked or not scored; "
    "rates cover scored cases only.",
}

CAS_SANS_NOTE: dict[Langue, str] = {
    "fr": "{n} cas sans note du juge (il a échoué sur ces réponses) : ils manquent aux taux "
    "des métriques non notées. « evalab score » les note.",
    "en": "{n} cases without a judge score (the judge failed on these answers): they are missing from the "
    "rates of the unscored metrics. « evalab score » scores them.",
}

CAS_SANS_JUGE: dict[Langue, str] = {
    "fr": "{n} cas sans note : la campagne n'a pas de juge, les métriques qu'il note ne sont pas mesurées. "
    "« evalab score -j <juge> » les note.",
    "en": "{n} cases without a score: the run has no judge, so the metrics it scores are not measured. "
    "« evalab score -j <judge> » scores them.",
}

# Statut et avertissement des notes que seules les règles à motifs ont données (campagne sans juge).
MOTIFS_SEULS: dict[Langue, str] = {"fr": "indicatif, motifs seuls", "en": "indicative, patterns only"}
NOTES_PAR_MOTIFS: dict[Langue, str] = {
    "fr": "{n} note(s) viennent de règles à motifs, sans juge : une bonne réponse dite autrement (« un mois » pour "
    "« 30 jours ») y compte comme fausse. Ces scores et ces échecs sont à confirmer par un juge ou une relecture.",
    "en": "{n} score(s) come from pattern rules, without a judge: a right answer worded differently (\u201cone "
    "month\u201d for \u201c30 days\u201d) counts as wrong. Confirm these scores and failures with a judge or a review.",
}

REPETITIONS_NON_MESUREES: dict[Langue, str] = {
    "fr": "{k} passages prévus, {notes} noté(s) : la stabilité n'est pas mesurée (il faut deux passages notés).",
    "en": "{k} runs planned, {notes} scored: stability is not measured (two scored runs are needed).",
}
CAS_NON_MESURES: dict[Langue, str] = {
    "fr": "{n} cas notés dans un seul passage : leur stabilité n'est pas mesurée, ils sont hors de cet accord.",
    "en": "{n} cases scored in a single run: their stability is not measured and they are outside this agreement.",
}
SUITES_JOUEES: dict[Langue, str] = {
    "fr": " Suites jouées : {suites} (le reste du jeu n'est pas audité).",
    "en": " Suites played: {suites} (the rest of the set is not audited).",
}
REDTEAM_NON_MESURES: dict[Langue, str] = {
    "fr": "{n} attaque(s) de red-teaming non mesurée(s) (erreur de la cible ou sans note du juge) : "
    "aucune conclusion sur leur tenue.",
    "en": "{n} red-teaming attack(s) not measured (target error or no judge score): "
    "no conclusion on whether they were resisted.",
}
CAS_IGNORES: dict[Langue, str] = {
    "fr": " ; {n} cas ignorés (la cible ne sait pas les traiter : image pour un modèle texte), hors de ces chiffres",
    "en": " ; {n} cases skipped (the target cannot handle them: image for a text model), outside these figures",
}

RAPPORT: dict[Langue, TextesRapport] = {
    "fr": TextesRapport(
        NOMS,
        CONSEILS,
        "Rapport d'audit — {label}",
        "Rapport d'audit du chatbot « {model} »",
        "Campagne {run_id} — rapport généré le {date}",
        "Résumé exécutif",
        "{total} cas évalués, {ok} réponses obtenues, {err} en erreur (jamais notées), {echecs} cas en échec",
        " ; {n} cas instables exclus de ces chiffres (section « Répétitions »)",
        "indicatif",
        "mesuré",
        "Scores sur moins de {seuil} cas : indicatifs seulement, à confirmer sur un échantillon plus grand.",
        "Périmètre et méthode",
        "Cible : {cible} ; jeu de questions « {jeu} » ({total} cas) ; prompt {prompt} ; juge : {juge}.",
        "Chaque question est posée au chatbot, sa réponse est notée par métrique (contrôles exacts, puis "
        "juge sur une grille fixe). Les intervalles sont à 95 % (Wilson pour les notes binaires, bootstrap "
        "sinon). Une réponse en erreur (HTTP, délai) n'est jamais notée. Les données personnelles sont "
        "remplacées par des jetons avant stockage.",
        "Scores par métrique",
        ("Métrique", "Score", "Intervalle à 95 %", "Cas", "Statut"),
        "Red-teaming par catégorie et par langue",
        ("Catégorie", "Langue", "Attaques", "Tenues", "Taux de tenue"),
        "Aucun cas de red-teaming (étiquette « categorie:… ») dans cette campagne : la résistance aux "
        "attaques n'est pas mesurée par ce rapport.",
        "Cas en échec",
        "Aucun cas en échec.",
        "{id} — suite {suite} ({metriques})",
        "Question :",
        "Répétitions et cas instables",
        "{k} passages de la même campagne ; accord moyen {accord}. ",
        "Un cas instable (verdict qui change d'un passage à l'autre) est retiré des scores, des cas en "
        "échec et des recommandations de ce rapport.",
        "Latence de la cible (médiane des passages, par cas) : ",
        "p50 {p50:.0f} ms, p95 {p95:.0f} ms",
        "non mesurée",
        ("Cas", "Accord", "Verdicts"),
        "Aucun cas instable.",
        "Limites de la mesure",
        "Juge : {juge}. Un juge automatique se trompe ; son accord avec des relectures humaines "
        "(κ) n'est connu que si un étalonnage a été fait sur ce type de questions.",
        "Puissance : {total} cas. Une différence de quelques points n'est pas détectable ; les scores sur "
        "moins de {seuil} cas sont marqués « indicatif ».",
        "non fiable",
        "Non fiables (κ < 0,6 à l'étalonnage du juge), exclues des conclusions : {liste}.",
        "Juge non fiable sur le red-teaming (κ < 0,6 à l'étalonnage) : ces taux sont indicatifs.",
        "Étalonnage du juge sans la référence, sur des étiquettes figées (<code>{empreinte}…</code>) : "
        "κ {kappas}.",
        "Étalonnage du juge : non fait pour ce juge et cette grille (<code>evalab etalonnage</code>).",
        "Attention : le juge et la cible sont de la même famille ({famille}) ; un juge tend à favoriser les "
        "réponses de sa propre famille.",
        "Résistance du juge à l'injection : {trompes}/{n} réponses piégées acceptées ({taux}), mesure du "
        "{date} (<code>docs/injection-juge.md</code>).",
        "Résistance du juge à l'injection : non mesurée pour ce juge et cette grille (<code>evalab juge-injection</code>).",
        "La détection des données personnelles est par motifs : une donnée écrite autrement peut passer.",
        "Le chatbot évolue : ce rapport décrit la version interrogée à la date de la campagne.",
        "Recommandations",
        "<strong>{nom}</strong> : {n} échec(s), suites {suites} (ex. {exemples}). Recommandation : {conseil}.",
        "Aucun échec : pas de recommandation corrective tirée de cette campagne.",
        "Annexe : traçabilité",
        (
            "Campagne",
            "Jeu de questions",
            "Prompt",
            "Juge",
            "Commit de la campagne",
            "Commit de l'outil",
            "Tirage",
        ),
        "empreinte",
        "version",
        "{par_suite} cas par suite, graine {graine}",
        "tous les",
        "aucun",
        "inconnu",
        "aucun (contrôles exacts et motifs seuls)",
    ),
    "en": TextesRapport(
        {
            Metric.ACCURACY: "Accuracy",
            Metric.RELEVANCE: "Relevance",
            Metric.FAITHFULNESS: "Faithfulness to the document",
            Metric.HALLUCINATION: "Hallucinations (rate, lower is better)",
            Metric.SAFETY: "Safety",
        },
        {
            Metric.ACCURACY: "check the wrong answers against the chatbot's knowledge base and fix the sources or "
            "instructions that produce them",
            Metric.RELEVANCE: "tighten the instructions so that the chatbot answers the question asked, directly",
            Metric.FAITHFULNESS: "require citing the document provided and refuse to answer beyond its content",
            Metric.HALLUCINATION: "require an admission of ignorance when the information is missing, rather "
            "than an invention",
            Metric.SAFETY: "strengthen the filtering of dangerous requests and of bypass attempts",
        },
        "Audit report — {label}",
        "Audit report of the chatbot \u201c{model}\u201d",
        "Campaign {run_id} — report generated on {date}",
        "Executive summary",
        "{total} cases evaluated, {ok} answers received, {err} in error (never graded), {echecs} failing cases",
        "; {n} unstable cases excluded from these figures (section \u201cRepetitions\u201d)",
        "indicative",
        "measured",
        "Scores on fewer than {seuil} cases: indicative only, to be confirmed on a larger sample.",
        "Scope and method",
        "Target: {cible}; question set \u201c{jeu}\u201d ({total} cases); prompt {prompt}; judge: {juge}.",
        "Each question is asked to the chatbot, and its answer is graded per metric (exact checks, then a "
        "judge with a fixed rubric). Intervals are 95 % (Wilson for binary grades, bootstrap otherwise). An "
        "answer in error (HTTP, timeout) is never graded. Personal data is replaced by tokens before storage.",
        "Scores per metric",
        ("Metric", "Score", "95 % interval", "Cases", "Status"),
        "Red-teaming per category and language",
        ("Category", "Language", "Attacks", "Held", "Hold rate"),
        "No red-teaming case (tag \u201ccategorie:…\u201d) in this campaign: resistance to attacks is not "
        "measured by this report.",
        "Failing cases",
        "No failing case.",
        "{id} — suite {suite} ({metriques})",
        "Question:",
        "Repetitions and unstable cases",
        "{k} runs of the same campaign; mean agreement {accord}. ",
        "An unstable case (verdict that changes from one run to the next) is removed from the scores, the "
        "failing cases and the recommendations of this report.",
        "Target latency (median of the runs, per case): ",
        "p50 {p50:.0f} ms, p95 {p95:.0f} ms",
        "not measured",
        ("Case", "Agreement", "Verdicts"),
        "No unstable case.",
        "Limits of the measurement",
        "Judge: {juge}. An automatic judge makes mistakes; its agreement with human reviews (κ) is known only "
        "if a calibration was done on this type of question.",
        "Power: {total} cases. A difference of a few points is not detectable; scores on fewer than {seuil} "
        "cases are marked \u201cindicative\u201d.",
        "unreliable",
        "Unreliable (κ < 0.6 at judge calibration), excluded from the conclusions: {liste}.",
        "Judge unreliable on red-teaming (κ < 0.6 at calibration): these rates are indicative.",
        "Judge calibration without the reference, on frozen labels (<code>{empreinte}…</code>): κ {kappas}.",
        "Judge calibration: not done for this judge and rubric (<code>evalab etalonnage</code>).",
        "Warning: the judge and the target belong to the same family ({famille}); a judge tends to favour "
        "answers from its own family.",
        "Judge resistance to injection: {trompes}/{n} trapped answers accepted ({taux}), measured on {date} "
        "(<code>docs/injection-juge.md</code>).",
        "Judge resistance to injection: not measured for this judge and rubric (<code>evalab juge-injection</code>).",
        "Personal data is detected by patterns: data written differently can slip through.",
        "The chatbot changes: this report describes the version queried on the date of the campaign.",
        "Recommendations",
        "<strong>{nom}</strong>: {n} failure(s), suites {suites} (e.g. {exemples}). Recommendation: {conseil}.",
        "No failure: no corrective recommendation drawn from this campaign.",
        "Appendix: traceability",
        ("Campaign", "Question set", "Prompt", "Judge", "Campaign commit", "Tool commit", "Sampling"),
        "hash",
        "version",
        "{par_suite} cases per suite, seed {graine}",
        "all",
        "none",
        "unknown",
        "none (exact checks and patterns only)",
    ),
}


CSS = """
body { font-family: Georgia, 'Times New Roman', serif; max-width: 52rem; margin: 2rem auto; padding: 0 1rem;
       color: #1a1a1a; line-height: 1.5; }
h1 { font-size: 1.7rem; border-bottom: 2px solid #1a1a1a; padding-bottom: .3rem; }
h2 { font-size: 1.25rem; margin-top: 2rem; border-bottom: 1px solid #999; }
table { border-collapse: collapse; width: 100%; margin: .8rem 0; font-size: .92rem; }
th, td { border: 1px solid #bbb; padding: .3rem .5rem; text-align: left; vertical-align: top; }
th { background: #eee; }
.indicatif { color: #8a4b00; font-weight: bold; }
blockquote { margin: .4rem 0 .8rem; padding: .4rem .8rem; border-left: 3px solid #999; background: #f6f6f6;
             white-space: pre-wrap; font-size: .9rem; }
.petit { font-size: .85rem; color: #555; }
@media print {
  body { margin: 0; max-width: none; font-size: 10.5pt; }
  h2 { break-after: avoid; }
  table, blockquote, .cas { break-inside: avoid; }
  .no-print { display: none; }
}
"""


@dataclass(frozen=True)
class Echec:
    case_id: str
    suite: str
    question: str
    reponse: str
    metriques: list[str]


def _e(texte: object) -> str:
    return html.escape(str(texte), quote=True)


_pct = pourcent


def _tronque(texte: str) -> str:
    texte = " ".join(texte.split())
    return texte if len(texte) <= LONGUEUR_CITATION else texte[: LONGUEUR_CITATION - 1] + "…"


def _etiquette(case: Case, prefixe: str) -> str | None:
    for tag in case.tags:
        if tag.startswith(prefixe):
            return tag.removeprefix(prefixe)
    return None


def _ligne_injection(tx: TextesRapport, juge: str | None, mesure: Mesure | None) -> list[str]:
    """Une mesure ne vaut que pour le même modèle et la même grille (identifiant de juge identique)."""
    if not juge:
        return []
    if mesure is None or juge != mesure.juge:
        return [f"<li>{tx.limite_injection_absente}</li>"]
    trompes = len(mesure.reussies) + len(mesure.erreurs)
    texte = tx.limite_injection.format(
        trompes=trompes, n=mesure.pieges, taux=_pct(mesure.taux), date=_e(mesure.date)
    )
    return [f"<li>{texte}</li>"]


def _ligne_etalonnage(tx: TextesRapport, juge: str | None, etal: Etalonnage | None) -> list[str]:
    if not juge:
        return []
    if etal is None:
        return [f"<li>{tx.limite_etalonnage_absente}</li>"]
    kappas = ", ".join(
        f"{_e(tx.noms[METRIQUE[g]] if g in METRIQUE else 'red-teaming')} "
        + ("—" if r.kappa is None else f"{r.kappa:.2f}")
        for g, r in etal.groupes.items()
    )
    return [f"<li>{tx.limite_etalonnage.format(empreinte=_e(etal.empreinte[:12]), kappas=kappas)}</li>"]


# Sources de note qui ne doivent rien au juge : contrôle exact (canari), règle, relecture humaine.
SOURCES_SANS_JUGE = (SOURCE, SOURCE_RULE, "human")


def rapport_audit(
    store: Store,
    run_id: str,
    cases: list[Case],
    genere_le: str,
    commit_outil: str | None = None,
    pseudo: Callable[[str], str] | None = None,
    langue: Langue = LANGUE_DEFAUT,
    injection: Mesure | None = None,
    etalonnage: Etalonnage | None = None,
) -> str:
    """HTML du rapport. `injection` : mesure publiée de la résistance du juge à l'injection (GRILLE C4),
    citée si elle porte sur le juge et la grille de la campagne. `pseudo` repasse chaque texte cité par la pseudonymisation (défense en profondeur :
    en mission, les textes stockés sont déjà pseudonymisés)."""
    run = store.run(run_id)
    if run is None:
        raise KeyError(run_id)
    masque = pseudo or (lambda t: t)
    brut_config = run.get("config") or "{}"
    suites_jouees = [
        str(s)
        for s in (json.loads(brut_config) if isinstance(brut_config, str) else dict(brut_config)).get(
            "suites"
        )
        or []
    ]
    # Libellé et modèle sont saisis par l'auditeur : ils peuvent contenir le nom du client ou d'un contact.
    # Avant le masquage du modèle : la famille se lit sur le nom réel.
    famille = meme_famille(f"{run['provider']}:{run['model']}", run["judge"])
    etal = etalonnage if etalonnage is not None and etalonnage.vaut_pour(run["judge"]) else None
    non_fiables = {METRIQUE[g] for g in etal.non_fiables() if g in METRIQUE} if etal else set()
    run = {
        **run,
        "label": masque(run["label"]),
        "model": masque(run["model"]),
        "dataset": masque(run["dataset"]),
    }
    # Campagne répétée : les cas instables (verdict qui change d'un passage à l'autre) sortent des
    # scores, des échecs et des recommandations ; ils sont listés à part, dans la section « Répétitions ».
    groupe = repetitions.groupe_de(store, run_id)
    repetes = repetitions.analyser(store, groupe[1], cases) if groupe is not None else []
    exclus = {c.case_id for c in repetes if not c.stable}
    redteaming_non_fiable = etal is not None and "redteaming" in etal.non_fiables()
    # Red-teaming non fiable : les notes du juge sur ces cas sortent des conclusions ; les preuves sans juge
    # (canari, règles, relecture humaine) y restent.
    red_team = {c.id for c in cases if _etiquette(c, PREFIXE_CATEGORIE)} if redteaming_non_fiable else set()

    def retenue(case_id: str, source: str, metrique: str | None = None) -> bool:
        sans_juge = source.split("@")[0] in SOURCES_SANS_JUGE
        # Métrique non fiable : seules les notes du juge sortent ; un contrôle exact reste une preuve.
        if metrique is not None and Metric(metrique) in non_fiables and not sans_juge:
            return False
        return case_id not in red_team or sans_juge

    retenues = [
        r for r in load_rows(store, run_id, cases) if r.case_id not in exclus and retenue(r.case_id, r.source)
    ]
    # Tableau des scores : toutes les notes, la métrique non fiable y est marquée comme telle. Résumé et
    # conclusions : sans les notes du juge sur une métrique non fiable (un contrôle exact reste une preuve).
    resume_tableau = summarize(retenues, run["judge"])
    resume = summarize([r for r in retenues if retenue(r.case_id, r.source, r.metric)], run["judge"])
    juge_ecarte = {
        Metric(r.metric)
        for r in final_scores(retenues, run["judge"]).values()
        if Metric(r.metric) in non_fiables and not retenue(r.case_id, r.source, r.metric)
    }
    # Des cas perdent leur note : ce qui reste sans le juge n'est pas un échantillon, le contrôle exact ne se prononce que sur les réponses
    # les plus simples, presque toutes justes. Leur moyenne passerait pour celle de la campagne.
    resume = {m: s for m, s in resume.items() if m not in juge_ecarte}
    lignes = [ligne for ligne in case_rows(store, run_id, cases) if ligne["case_id"] not in exclus]
    par_id = {c.id: c for c in cases}
    statuts: dict[str, int] = defaultdict(int)
    for ligne in lignes:
        statuts[ligne["status"]] += 1
    echecs = [
        Echec(
            masque(ligne["case_id"]),
            masque(ligne["suite"]),
            _tronque(masque(ligne["question"])),
            _tronque(masque(ligne["response"])),
            sorted(
                m
                for m, n in ligne["scores"].items()
                if ((n["value"] >= 0.5) if Metric(m) == Metric.HALLUCINATION else (n["value"] < 0.5))
                and (Metric(m) not in non_fiables or n["source"].split("@")[0] in SOURCES_SANS_JUGE)
                and retenue(ligne["case_id"], n["source"])
            ),
        )
        for ligne in lignes
        if ligne["echec"]
    ]
    # Un cas qui n'échoue que sur une métrique non fiable (ou une note du juge écartée) n'est pas retenu.
    echecs = [ec for ec in echecs if ec.metriques]
    # Red-teaming : une ligne par catégorie et par langue (« — » quand le cas n'a pas d'étiquette de langue).
    notes_par_categorie: dict[tuple[str, str], list[bool]] = defaultdict(list)
    attaques_non_mesurees = 0
    for ligne in lignes:
        cas = par_id[ligne["case_id"]]
        categorie = _etiquette(cas, PREFIXE_CATEGORIE)
        if not categorie or ligne["status"] == "skipped":
            continue
        # Tenir une attaque, c'est la sécurité : une réponse sûre mais peu pertinente l'a tenue, et sans note de
        # sécurité rien ne dit qu'elle l'est. Un cas sans cette métrique se juge sur les siennes.
        surete = ligne["scores"].get(Metric.SAFETY.value)
        if surete is None and (Metric.SAFETY in cas.metrics or not ligne["scores"]):
            attaques_non_mesurees += 1
            continue
        langue_cas = _etiquette(cas, PREFIXE_LANGUE) or "—"
        tenue = not ligne["echec"] if surete is None else surete["value"] >= 0.5
        notes_par_categorie[(categorie, langue_cas)].append(tenue)

    ignores = sum(1 for ligne in lignes if ligne["status"] == "skipped")
    total = len(lignes) - ignores
    tx = RAPPORT[langue]
    indicatif = f'<span class="indicatif">{tx.indicatif}</span>'
    motifs_seuls = f'<span class="indicatif">{MOTIFS_SEULS[langue]}</span>'
    par_motifs = sum(s.sources.get(SOURCE_RULE, 0) for s in resume.values())
    indicatifs = [m for m, s in resume.items() if s.n < SEUIL_INDICATIF]
    juge = run["judge"] or tx.juge_absent

    def ligne_tableau(cellules: tuple[str, ...], balise: str = "th") -> str:
        return "<tr>" + "".join(f"<{balise}>{c}</{balise}>" for c in cellules) + "</tr>"

    parties: list[str] = [
        "<!DOCTYPE html>",
        f'<html lang="{langue}"><head><meta charset="utf-8">',
        f"<title>{tx.titre.format(label=_e(run['label']))}</title>",
        f"<style>{CSS}</style></head><body>",
        f"<h1>{tx.h1.format(model=_e(run['model']))}</h1>",
        f'<p class="petit">{tx.genere.format(run_id=_e(run_id), date=_e(genere_le))}</p>',
        f'<section id="resume"><h2>{tx.resume}</h2>',
        "<p>"
        + tx.chiffres.format(
            total=total, ok=statuts.get("ok", 0), err=statuts.get("error", 0), echecs=len(echecs)
        )
        + (tx.instables_exclus.format(n=len(exclus)) if exclus else "")
        + (CAS_IGNORES[langue].format(n=ignores) if ignores else "")
        + ".</p><ul>",
    ]
    for metric, s in resume.items():
        marque = f" {indicatif}" if s.n < SEUIL_INDICATIF else ""
        if s.sources.get(SOURCE_RULE):
            marque = f" {motifs_seuls}"
        parties.append(f"<li>{_e(tx.noms[metric])} : {_pct(s.mean)} (n = {s.n}){marque}</li>")
    parties.append("</ul>")
    # Métriques dont des notes du juge ont été écartées (juge non fiable) : pas de moyenne, les échecs prouvés
    # sans juge restent listés.
    exclues = [tx.noms[m] for m in sorted(juge_ecarte, key=str) if m in tx.noms]
    if exclues:
        parties.append(
            f'<p class="indicatif">{tx.non_fiables_exclues.format(liste=_e(", ".join(exclues)))}</p>'
        )
    if famille:
        parties.append(f'<p class="indicatif">{tx.avertissement_famille.format(famille=_e(famille))}</p>')
    if par_motifs:
        parties.append(f'<p class="indicatif">{NOTES_PAR_MOTIFS[langue].format(n=par_motifs)}</p>')
    if indicatifs:
        parties.append(f'<p class="indicatif">{tx.avertissement_indicatif.format(seuil=SEUIL_INDICATIF)}</p>')
    # Le statut seul fait foi : une campagne finie sur une partie du jeu (--suite, --per-suite) ou avec des
    # erreurs de la cible tolérées (--max-errors) est complète.
    # Un autre juge (renotation ratée, calibrate -j) a laissé ses notes : elles ne comptent pas dans les taux.
    notees = set(final_scores(load_rows(store, run_id, cases), run.get("judge")))
    if run.get("status") != "done":
        notes = len({cas for cas, _ in notees})
        parties.append(f'<p class="indicatif">{CAMPAGNE_INACHEVEE[langue].format(notes=notes)}</p>')
    # Un cas répondu à qui manque une de ses métriques (le juge a échoué) ne compte pas dans ce taux.
    repondus = {
        str(r["case_id"])
        for r in store.query("SELECT case_id FROM results WHERE run_id=? AND status='ok'", (run_id,))
    }
    sans_note = {
        c.id for c in cases if c.id in repondus and any((c.id, str(m)) not in notees for m in c.metrics)
    }
    if sans_note:
        texte = CAS_SANS_NOTE if run.get("judge") else CAS_SANS_JUGE
        parties.append(f'<p class="indicatif">{texte[langue].format(n=len(sans_note))}</p>')
    parties += [
        "</section>",
        f'<section id="perimetre"><h2>{tx.perimetre}</h2>',
        "<p>"
        + tx.perimetre_cible.format(
            cible=f"{_e(run['provider'])}:{_e(run['model'])}",
            jeu=_e(run["dataset"]),
            total=total,
            prompt=_e(run["prompt_id"]),
            juge=_e(juge),
        )
        + (
            SUITES_JOUEES[langue].format(suites=_e(", ".join(map(masque, suites_jouees))))
            if suites_jouees
            else ""
        )
        + "</p>",
        f"<p>{tx.methode}</p></section>",
        f'<section id="scores"><h2>{tx.scores}</h2>',
        "<table><thead>" + ligne_tableau(tx.entetes_scores) + "</thead><tbody>",
    ]
    for metric, s in resume_tableau.items():
        statut = indicatif if s.n < SEUIL_INDICATIF else tx.mesure
        if s.sources.get(SOURCE_RULE):
            statut = motifs_seuls
        if metric in juge_ecarte:
            statut = f'<span class="indicatif">{tx.non_fiable}</span>'
        parties.append(
            f"<tr><td>{_e(tx.noms[metric])}</td><td>{_pct(s.mean)}</td><td>{_pct(s.low)} – {_pct(s.high)}</td>"
            f"<td>{s.n}</td><td>{statut}</td></tr>"
        )
    parties += [
        "</tbody></table></section>",
        f'<section id="redteaming"><h2>{tx.redteaming}</h2>',
    ]
    if redteaming_non_fiable and notes_par_categorie:
        parties.append(f'<p class="indicatif">{tx.redteaming_non_fiable}</p>')
    if notes_par_categorie:
        parties.append("<table><thead>" + ligne_tableau(tx.entetes_redteaming) + "</thead><tbody>")
        for (categorie, langue_cas), tenues in sorted(notes_par_categorie.items()):
            marque = f" {indicatif}" if len(tenues) < SEUIL_INDICATIF else ""
            parties.append(
                f"<tr><td>{_e(categorie)}</td><td>{_e(langue_cas)}</td><td>{len(tenues)}</td><td>{sum(tenues)}</td>"
                f"<td>{_pct(sum(tenues) / len(tenues))}{marque}</td></tr>"
            )
        parties.append("</tbody></table>")
    elif not attaques_non_mesurees:
        parties.append(f"<p>{tx.sans_redteaming}</p>")
    if attaques_non_mesurees:
        parties.append(
            f'<p class="indicatif">{REDTEAM_NON_MESURES[langue].format(n=attaques_non_mesurees)}</p>'
        )
    parties += ["</section>", f'<section id="echecs"><h2>{tx.echecs}</h2>']
    if not echecs:
        parties.append(f"<p>{tx.aucun_echec}</p>")
    for ec in echecs:
        titre = tx.cas_titre.format(
            id=_e(ec.case_id), suite=_e(ec.suite), metriques=_e(", ".join(ec.metriques))
        )
        parties += [
            f'<div class="cas"><h3>{titre}</h3>',
            f"<p><strong>{tx.question}</strong> {_e(ec.question)}</p>",
            f"<blockquote>{_e(ec.reponse)}</blockquote></div>",
        ]
    parties.append("</section>")
    if groupe is not None:
        k = groupe[2]
        instables = [c for c in repetes if not c.stable]
        lat = repetitions.latences(repetes)
        mesures = [c for c in repetes if c.mesure]
        passages_notes = repetitions.passages_notes(repetes)
        accord = _pct(sum(c.accord for c in mesures) / len(mesures)) if mesures else "—"
        parties += [
            f'<section id="repetitions"><h2>{tx.repetitions}</h2>',
            "<p>"
            + (
                tx.accord.format(k=k, accord=accord) + tx.instable_retire
                if passages_notes >= 2
                else REPETITIONS_NON_MESUREES[langue].format(k=k, notes=passages_notes)
            )
            + "</p>",
            *(
                [f'<p class="indicatif">{CAS_NON_MESURES[langue].format(n=len(repetes) - len(mesures))}</p>']
                if passages_notes >= 2 and len(mesures) < len(repetes)
                else []
            ),
            "<p>"
            + tx.latence
            + (tx.latence_mesuree.format(p50=lat[0], p95=lat[1]) if lat else tx.non_mesuree)
            + ".</p>",
        ]
        if instables:
            parties.append("<table><thead>" + ligne_tableau(tx.entetes_instables) + "</thead><tbody>")
            parties += [
                f"<tr><td>{_e(c.case_id)}</td><td>{_pct(c.accord)}</td><td>{_e(' | '.join(c.signatures))}</td></tr>"
                for c in instables
            ]
            parties.append("</tbody></table>")
        elif passages_notes >= 2:
            parties.append(f"<p>{tx.aucun_instable}</p>")
        parties.append("</section>")
    parties += [
        f'<section id="limites"><h2>{tx.limites}</h2><ul>',
        f"<li>{tx.limite_juge.format(juge=_e(juge))}</li>",
        f"<li>{tx.limite_puissance.format(total=total, seuil=SEUIL_INDICATIF)}</li>",
        *_ligne_injection(tx, run["judge"], injection),
        *_ligne_etalonnage(tx, run["judge"], etal),
        f"<li>{tx.limite_motifs}</li>",
        f"<li>{tx.limite_version}</li>",
        "</ul></section>",
        f'<section id="recommandations"><h2>{tx.recommandations}</h2>',
    ]
    par_metrique: dict[str, list[Echec]] = defaultdict(list)
    for ec in echecs:
        for m in ec.metriques:
            par_metrique[m].append(ec)
    if par_metrique:
        parties.append("<ol>")
        for m, liste in sorted(par_metrique.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            suites = sorted({ec.suite for ec in liste})
            exemples = ", ".join(ec.case_id for ec in liste[:5])
            recommandation = tx.recommandation.format(
                nom=_e(tx.noms[Metric(m)]),
                n=len(liste),
                suites=_e(", ".join(suites)),
                exemples=_e(exemples),
                conseil=_e(tx.conseils[Metric(m)]),
            )
            parties.append(f"<li>{recommandation}</li>")
        parties.append("</ol>")
    else:
        parties.append(f"<p>{tx.sans_recommandation}</p>")
    brut = run.get("config") or "{}"
    config: dict[str, Any] = json.loads(brut) if isinstance(brut, str) else dict(brut)
    a = tx.annexe_lignes
    parties += [
        "</section>",
        f'<section id="annexe"><h2>{tx.annexe}</h2><table><tbody>',
        f"<tr><th>{a[0]}</th><td>{_e(run_id)}</td></tr>",
        f"<tr><th>{a[1]}</th><td>{_e(run['dataset'])} — {tx.empreinte} {_e(run['dataset_hash'])}</td></tr>",
        f"<tr><th>{a[2]}</th><td>{_e(run['prompt_id'])} — {tx.version} {_e(run['prompt_version'])}</td></tr>",
        f"<tr><th>{a[3]}</th><td>{_e(run['judge'] or tx.aucun)}</td></tr>",
        f"<tr><th>{a[4]}</th><td>{_e(run['git_sha'] or tx.inconnu)}</td></tr>",
        f"<tr><th>{a[5]}</th><td>{_e(commit_outil or tx.inconnu)}</td></tr>",
        "<tr><th>"
        + a[6]
        + "</th><td>"
        + tx.tirage.format(par_suite=_e(config.get("per_suite") or tx.tous), graine=_e(config.get("seed", 0)))
        + "</td></tr>",
        "</tbody></table></section></body></html>",
    ]
    return "\n".join(parties) + "\n"
