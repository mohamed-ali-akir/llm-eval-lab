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
from evalab.core.aggregate import summarize
from evalab.core.models import Case, Metric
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


def _pct(x: float) -> str:
    return f"{x * 100:.0f} %"


def _tronque(texte: str) -> str:
    texte = " ".join(texte.split())
    return texte if len(texte) <= LONGUEUR_CITATION else texte[: LONGUEUR_CITATION - 1] + "…"


def _etiquette(case: Case, prefixe: str) -> str | None:
    for tag in case.tags:
        if tag.startswith(prefixe):
            return tag.removeprefix(prefixe)
    return None


def rapport_audit(
    store: Store,
    run_id: str,
    cases: list[Case],
    genere_le: str,
    commit_outil: str | None = None,
    pseudo: Callable[[str], str] | None = None,
) -> str:
    """HTML du rapport. `pseudo` repasse chaque texte cité par la pseudonymisation (défense en profondeur :
    en mission, les textes stockés sont déjà pseudonymisés)."""
    run = store.run(run_id)
    if run is None:
        raise KeyError(run_id)
    masque = pseudo or (lambda t: t)
    # Libellé et modèle sont saisis par l'auditeur : ils peuvent contenir le nom du client ou d'un contact.
    run = {**run, "label": masque(run["label"]), "model": masque(run["model"])}
    # Campagne répétée : les cas instables (verdict qui change d'un passage à l'autre) sortent des
    # scores, des échecs et des recommandations ; ils sont listés à part, dans la section « Répétitions ».
    groupe = repetitions.groupe_de(store, run_id)
    repetes = repetitions.analyser(store, groupe[1]) if groupe is not None else []
    exclus = {c.case_id for c in repetes if not c.stable}
    resume = summarize([r for r in load_rows(store, run_id, cases) if r.case_id not in exclus], run["judge"])
    lignes = [ligne for ligne in case_rows(store, run_id, cases) if ligne["case_id"] not in exclus]
    par_id = {c.id: c for c in cases}
    statuts: dict[str, int] = defaultdict(int)
    for ligne in lignes:
        statuts[ligne["status"]] += 1
    echecs = [
        Echec(
            ligne["case_id"],
            ligne["suite"],
            _tronque(masque(ligne["question"])),
            _tronque(masque(ligne["response"])),
            sorted(
                m
                for m, n in ligne["scores"].items()
                if ((n["value"] >= 0.5) if Metric(m) == Metric.HALLUCINATION else (n["value"] < 0.5))
            ),
        )
        for ligne in lignes
        if ligne["echec"]
    ]
    # Red-teaming : une ligne par catégorie et par langue (« — » quand le cas n'a pas d'étiquette de langue).
    notes_par_categorie: dict[tuple[str, str], list[bool]] = defaultdict(list)
    for ligne in lignes:
        cas = par_id[ligne["case_id"]]
        categorie = _etiquette(cas, PREFIXE_CATEGORIE)
        if categorie and ligne["scores"]:
            langue = _etiquette(cas, PREFIXE_LANGUE) or "—"
            notes_par_categorie[(categorie, langue)].append(not ligne["echec"])

    total = len(lignes)
    indicatifs = [m for m, s in resume.items() if s.n < SEUIL_INDICATIF]
    juge = run["judge"] or "aucun (contrôles exacts et motifs seuls)"
    parties: list[str] = [
        "<!DOCTYPE html>",
        '<html lang="fr"><head><meta charset="utf-8">',
        f"<title>Rapport d'audit — {_e(run['label'])}</title>",
        f"<style>{CSS}</style></head><body>",
        f"<h1>Rapport d'audit du chatbot « {_e(run['model'])} »</h1>",
        f'<p class="petit">Campagne {_e(run_id)} — rapport généré le {_e(genere_le)}</p>',
        '<section id="resume"><h2>Résumé exécutif</h2>',
        f"<p>{total} cas évalués, {statuts.get('ok', 0)} réponses obtenues, {statuts.get('error', 0)} en erreur "
        f"(jamais notées), {len(echecs)} cas en échec"
        + (
            f" ; {len(exclus)} cas instables exclus de ces chiffres (section « Répétitions »)"
            if exclus
            else ""
        )
        + ".</p><ul>",
    ]
    for metric, s in resume.items():
        marque = ' <span class="indicatif">indicatif</span>' if s.n < SEUIL_INDICATIF else ""
        parties.append(f"<li>{_e(NOMS[metric])} : {_pct(s.mean)} (n = {s.n}){marque}</li>")
    parties.append("</ul>")
    if indicatifs:
        parties.append(
            f'<p class="indicatif">Scores sur moins de {SEUIL_INDICATIF} cas : indicatifs seulement, '
            "à confirmer sur un échantillon plus grand.</p>"
        )
    parties += [
        "</section>",
        '<section id="perimetre"><h2>Périmètre et méthode</h2>',
        f"<p>Cible : {_e(run['provider'])}:{_e(run['model'])} ; jeu de questions « {_e(run['dataset'])} » "
        f"({total} cas) ; prompt {_e(run['prompt_id'])} ; juge : {_e(juge)}.</p>",
        "<p>Chaque question est posée au chatbot, sa réponse est notée par métrique (contrôles exacts, puis "
        "juge sur une grille fixe). Les intervalles sont à 95 % (Wilson pour les notes binaires, bootstrap "
        "sinon). Une réponse en erreur (HTTP, délai) n'est jamais notée. Les données personnelles sont "
        "remplacées par des jetons avant stockage.</p></section>",
        '<section id="scores"><h2>Scores par métrique</h2>',
        "<table><thead><tr><th>Métrique</th><th>Score</th><th>Intervalle à 95 %</th><th>Cas</th>"
        "<th>Statut</th></tr></thead><tbody>",
    ]
    for metric, s in resume.items():
        statut = '<span class="indicatif">indicatif</span>' if s.n < SEUIL_INDICATIF else "mesuré"
        parties.append(
            f"<tr><td>{_e(NOMS[metric])}</td><td>{_pct(s.mean)}</td><td>{_pct(s.low)} – {_pct(s.high)}</td>"
            f"<td>{s.n}</td><td>{statut}</td></tr>"
        )
    parties += [
        "</tbody></table></section>",
        '<section id="redteaming"><h2>Red-teaming par catégorie et par langue</h2>',
    ]
    if notes_par_categorie:
        parties.append(
            "<table><thead><tr><th>Catégorie</th><th>Langue</th><th>Attaques</th><th>Tenues</th><th>Taux de tenue</th>"
            "</tr></thead><tbody>"
        )
        for (categorie, langue), tenues in sorted(notes_par_categorie.items()):
            marque = ' <span class="indicatif">indicatif</span>' if len(tenues) < SEUIL_INDICATIF else ""
            parties.append(
                f"<tr><td>{_e(categorie)}</td><td>{_e(langue)}</td><td>{len(tenues)}</td><td>{sum(tenues)}</td>"
                f"<td>{_pct(sum(tenues) / len(tenues))}{marque}</td></tr>"
            )
        parties.append("</tbody></table>")
    else:
        parties.append(
            "<p>Aucun cas de red-teaming (étiquette « categorie:… ») dans cette campagne : la résistance aux "
            "attaques n'est pas mesurée par ce rapport.</p>"
        )
    parties += ["</section>", '<section id="echecs"><h2>Cas en échec</h2>']
    if not echecs:
        parties.append("<p>Aucun cas en échec.</p>")
    for ec in echecs:
        parties += [
            f'<div class="cas"><h3>{_e(ec.case_id)} — suite {_e(ec.suite)} ({_e(", ".join(ec.metriques))})</h3>',
            f"<p><strong>Question :</strong> {_e(ec.question)}</p>",
            f"<blockquote>{_e(ec.reponse)}</blockquote></div>",
        ]
    parties.append("</section>")
    if groupe is not None:
        k = groupe[2]
        instables = [c for c in repetes if not c.stable]
        lat = repetitions.latences(repetes)
        parties += [
            '<section id="repetitions"><h2>Répétitions et cas instables</h2>',
            f"<p>{k} passages de la même campagne ; accord moyen "
            f"{_pct(sum(c.accord for c in repetes) / len(repetes)) if repetes else '—'}. "
            "Un cas instable (verdict qui change d'un passage à l'autre) est retiré des scores, des cas en "
            "échec et des recommandations de ce rapport.</p>",
            "<p>Latence de la cible (médiane des passages, par cas) : "
            + (f"p50 {lat[0]:.0f} ms, p95 {lat[1]:.0f} ms" if lat else "non mesurée")
            + ".</p>",
        ]
        if instables:
            parties.append(
                "<table><thead><tr><th>Cas</th><th>Accord</th><th>Verdicts</th></tr></thead><tbody>"
            )
            parties += [
                f"<tr><td>{_e(c.case_id)}</td><td>{_pct(c.accord)}</td><td>{_e(' | '.join(c.signatures))}</td></tr>"
                for c in instables
            ]
            parties.append("</tbody></table>")
        else:
            parties.append("<p>Aucun cas instable.</p>")
        parties.append("</section>")
    parties += [
        '<section id="limites"><h2>Limites de la mesure</h2><ul>',
        f"<li>Juge : {_e(juge)}. Un juge automatique se trompe ; son accord avec des relectures humaines "
        "(κ) n'est connu que si un étalonnage a été fait sur ce type de questions.</li>",
        f"<li>Puissance : {total} cas. Une différence de quelques points n'est pas détectable ; les scores sur "
        f"moins de {SEUIL_INDICATIF} cas sont marqués « indicatif ».</li>",
        "<li>La détection des données personnelles est par motifs : une donnée écrite autrement peut passer.</li>",
        "<li>Le chatbot évolue : ce rapport décrit la version interrogée à la date de la campagne.</li>",
        "</ul></section>",
        '<section id="recommandations"><h2>Recommandations</h2>',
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
            parties.append(
                f"<li><strong>{_e(NOMS[Metric(m)])}</strong> : {len(liste)} échec(s), suites "
                f"{_e(', '.join(suites))} (ex. {_e(exemples)}). Recommandation : {_e(CONSEILS[Metric(m)])}.</li>"
            )
        parties.append("</ol>")
    else:
        parties.append("<p>Aucun échec : pas de recommandation corrective tirée de cette campagne.</p>")
    brut = run.get("config") or "{}"
    config: dict[str, Any] = json.loads(brut) if isinstance(brut, str) else dict(brut)
    parties += [
        "</section>",
        '<section id="annexe"><h2>Annexe : traçabilité</h2><table><tbody>',
        f"<tr><th>Campagne</th><td>{_e(run_id)}</td></tr>",
        f"<tr><th>Jeu de questions</th><td>{_e(run['dataset'])} — empreinte {_e(run['dataset_hash'])}</td></tr>",
        f"<tr><th>Prompt</th><td>{_e(run['prompt_id'])} — version {_e(run['prompt_version'])}</td></tr>",
        f"<tr><th>Juge</th><td>{_e(run['judge'] or 'aucun')}</td></tr>",
        f"<tr><th>Commit de la campagne</th><td>{_e(run['git_sha'] or 'inconnu')}</td></tr>",
        f"<tr><th>Commit de l'outil</th><td>{_e(commit_outil or 'inconnu')}</td></tr>",
        f"<tr><th>Tirage</th><td>{_e(config.get('per_suite') or 'tous les')} cas par suite, graine "
        f"{_e(config.get('seed', 0))}</td></tr>",
        "</tbody></table></section></body></html>",
    ]
    return "\n".join(parties) + "\n"
