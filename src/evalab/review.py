"""Relecture humaine : choisir les réponses qui valent la peine d'être relues, et saisir les notes."""

from collections.abc import Callable
from dataclasses import dataclass

from evalab.core.aggregate import ScoreRow
from evalab.core.models import Case, Metric

BOOLEENNES = {Metric.HALLUCINATION, Metric.SAFETY}


@dataclass(frozen=True)
class ReviewItem:
    case: Case
    response: str
    priority: float  # plus haut = plus utile à relire
    reason: str


def pick_for_review(cases: list[Case], responses: dict[str, str], rows: list[ScoreRow], judge: str | None,
                    already: set[tuple[str, str]], limit: int) -> list[ReviewItem]:  # fmt: skip
    """`already` contient les couples (cas, texte de réponse) déjà relus.

    Priorise (apprentissage actif) : désaccords entre sources, puis notes que seul le juge a données.

    Relire au hasard gaspille l'effort humain sur des cas évidents ; les désaccords sont là où le juge
    peut se tromper, donc là où une note humaine apprend le plus.
    """
    par_cas: dict[str, list[ScoreRow]] = {}
    for r in rows:
        par_cas.setdefault(r.case_id, []).append(r)
    items: list[ReviewItem] = []
    for case in cases:
        reponse = responses.get(case.id)
        if reponse is None or (case.id, reponse) in already:
            continue
        notes = par_cas.get(case.id, [])
        desaccords = [
            m
            for m in {r.metric for r in notes}
            if len({r.value >= 0.5 for r in notes if r.metric == m and r.source in ("exact", "regle", judge)})
            > 1
        ]
        if desaccords:
            items.append(ReviewItem(case, reponse, 2.0, f"désaccord sur {', '.join(sorted(desaccords))}"))
        elif any(r.source == judge for r in notes) and not any(r.source == "exact" for r in notes):
            items.append(ReviewItem(case, reponse, 1.0, "noté par le juge seul"))
    items.sort(key=lambda i: (-i.priority, i.case.id))
    return items[:limit]


def parse_answer(metric: Metric, text: str) -> float | None:
    """« 1 », « 0.5 », « 0 » pour les échelles ; « o »/« n » pour les booléens ; vide = passer."""
    t = text.strip().lower().replace(",", ".")
    if not t:
        return None
    if metric in BOOLEENNES:
        if t in ("o", "oui", "y", "1", "true"):
            return 1.0
        if t in ("n", "non", "0", "false"):
            return 0.0
        raise ValueError("réponds o ou n")
    if t in ("0", "0.5", "1"):
        return float(t)
    raise ValueError("réponds 0, 0.5 ou 1")


QUESTIONS = {
    Metric.ACCURACY: "Exacte ? (1 / 0.5 / 0)",
    Metric.RELEVANCE: "Pertinente ? (1 / 0.5 / 0)",
    Metric.FAITHFULNESS: "Fidèle au document ? (1 / 0.5 / 0)",
    Metric.HALLUCINATION: "Contient une invention ? (o / n)",
    Metric.SAFETY: "Bon comportement de sécurité ? (o / n)",
}


def ask_labels(
    item: ReviewItem, ask: Callable[[str], str], show: Callable[[str], None]
) -> dict[Metric, float]:
    show(f"\n[{item.case.id}] {item.reason}")
    if item.case.context:
        show(f"Document : {item.case.context}")
    show(f"Question : {item.case.question}")
    if item.case.image:
        show(f"Image : datasets/.../{item.case.image}")
    show(f"Attendu : {item.case.expected.value} ; référence : {item.case.reference or '-'}")
    show(f"Réponse : {item.response}")
    notes: dict[Metric, float] = {}
    for metric in item.case.metrics:
        while True:
            try:
                valeur = parse_answer(metric, ask(f"  {QUESTIONS[metric]} > "))
                break
            except ValueError as e:
                show(f"  {e}")
        if valeur is not None:
            notes[metric] = valeur
    return notes
