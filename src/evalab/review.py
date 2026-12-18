"""Relecture humaine : choisir les réponses qui valent la peine d'être relues, et saisir les notes."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from random import Random

from evalab.core.aggregate import ScoreRow
from evalab.core.models import Case, Metric

BOOLEENNES = {Metric.HALLUCINATION, Metric.SAFETY}


PART_ALEATOIRE = 0.5
GRAINE_RELECTURE = 0
ECHANTILLON_ALEATOIRE = "random"  # valeur de reviews.sampling pour une relecture tirée au hasard
ECHANTILLON_PRIORITAIRE = "priority"


@dataclass(frozen=True)
class ReviewItem:
    case: Case
    response: str
    priority: float  # plus haut = plus utile à relire
    reason: str
    random: bool = False  # tiré au hasard : seule cette part donne un kappa juge-humain sans biais

    @property
    def sampling(self) -> str:
        return ECHANTILLON_ALEATOIRE if self.random else ECHANTILLON_PRIORITAIRE


def pick_for_review(cases: list[Case], responses: dict[str, str], rows: list[ScoreRow], judge: str | None,
                    already: set[tuple[str, str]], limit: int, random_share: float = PART_ALEATOIRE,
                    seed: int = GRAINE_RELECTURE) -> list[ReviewItem]:  # fmt: skip
    """`already` contient les couples (cas, texte de réponse) déjà relus.

    Deux parts, alternées pour qu'une séance écourtée garde le mélange :
    - prioritaire (apprentissage actif) : désaccords entre sources, puis notes que seul le juge a données ;
      c'est là qu'une note humaine apprend le plus ;
    - aléatoire (`random_share` des places, graine fixe), tirée parmi toutes les réponses non relues : la
      part prioritaire ne contient que des cas difficiles, donc un kappa juge-humain calculé dessus seul
      sous-estime l'accord réel. Ces cas portent `random=True`.
    """
    if not 0 <= random_share <= 1:
        raise ValueError("random_share doit être entre 0 et 1")
    par_cas: dict[str, list[ScoreRow]] = {}
    for r in rows:
        par_cas.setdefault(r.case_id, []).append(r)
    eligibles = [c for c in cases if c.id in responses and (c.id, responses[c.id]) not in already]
    # Permutation complète et reproductible de toutes les réponses : tout préfixe est un échantillon uniforme
    # sans remise. Les cas déjà relus du préfixe en font partie (`relus_du_tirage`), on ne les repropose pas.
    tirage = [c for c in permutation(cases, responses, seed) if (c.id, responses[c.id]) not in already]
    n_aleatoire = min(round(limit * random_share), len(tirage))
    pris = {c.id for c in tirage[:n_aleatoire]}
    prioritaires = _prioritaires([c for c in eligibles if c.id not in pris], responses, par_cas, judge)
    prioritaires = prioritaires[: limit - n_aleatoire]
    # Places prioritaires restées vides : on prolonge le même préfixe. Un cas déjà prioritaire qui sort du
    # tirage est marqué aléatoire lui aussi, sinon l'échantillon ne serait plus uniforme.
    choisis = pris | {i.case.id for i in prioritaires}
    n = n_aleatoire
    while random_share > 0 and len(choisis) < limit and n < len(tirage):
        pris.add(tirage[n].id)
        choisis.add(tirage[n].id)
        n += 1
    prioritaires = [replace(i, random=True) if i.case.id in pris else i for i in prioritaires]
    deja = {i.case.id for i in prioritaires}
    hasard = [
        ReviewItem(c, responses[c.id], 0.0, "tiré au hasard (mesure sans biais)", random=True)
        for c in tirage[:n]
        if c.id not in deja
    ]
    resultat: list[ReviewItem] = []
    for i in range(max(len(prioritaires), len(hasard))):
        resultat.extend(lst[i] for lst in (prioritaires, hasard) if i < len(lst))
    return resultat[:limit]


def permutation(cases: list[Case], responses: dict[str, str], seed: int = GRAINE_RELECTURE) -> list[Case]:
    """Ordre du tirage aléatoire, le même d'une séance à l'autre : toutes les réponses de la campagne."""
    tous = sorted((c for c in cases if c.id in responses), key=lambda c: c.id)
    Random(seed).shuffle(tous)
    return tous


def relus_du_tirage(
    cases: list[Case],
    responses: dict[str, str],
    already: set[tuple[str, str]],
    items: list[ReviewItem],
    seed: int = GRAINE_RELECTURE,
) -> list[tuple[str, str]]:
    """(cas, réponse) déjà relus qui précèdent, dans la permutation, une réponse tirée au hasard : ils
    appartiennent à l'échantillon uniforme et doivent être comptés comme tirés au hasard."""
    ordre = permutation(cases, responses, seed)
    rang = {c.id: i for i, c in enumerate(ordre)}
    tires = [rang[i.case.id] for i in items if i.random and i.case.id in rang]
    if not tires:
        return []
    return [(c.id, responses[c.id]) for c in ordre[: max(tires)] if (c.id, responses[c.id]) in already]


def _prioritaires(
    cases: list[Case], responses: dict[str, str], par_cas: dict[str, list[ScoreRow]], judge: str | None
) -> list[ReviewItem]:
    items: list[ReviewItem] = []
    for case in cases:
        reponse = responses[case.id]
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
    return items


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
    show(f"Question : {item.case.question_notee}")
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
