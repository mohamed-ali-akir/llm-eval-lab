"""Étalonnage d'un juge : mesurer son accord avec une vérité (exacte ou humaine) avant de lui faire confiance."""

from dataclasses import dataclass


def binarize(value: float) -> bool:
    """0,5 compte comme « réussi » : la question posée au juge est « la réponse est-elle acceptable ? »."""
    return value >= 0.5


@dataclass(frozen=True)
class Agreement:
    n: int
    accord: float  # part des cas où le juge et la référence disent la même chose
    kappa: float | None  # accord corrigé du hasard (Cohen) ; None si la référence est constante
    faux_positifs: int  # le juge valide une réponse que la référence rejette (complaisance)
    faux_negatifs: int  # le juge rejette une réponse que la référence valide (sévérité)

    @property
    def lecture(self) -> str:
        """Lecture usuelle du kappa (Landis et Koch)."""
        if self.kappa is None:
            return "indéfini"
        for seuil, mot in ((0.8, "presque parfait"), (0.6, "fort"), (0.4, "modéré"), (0.2, "faible")):
            if self.kappa > seuil:
                return mot
        return "très faible"


def agreement(pairs: list[tuple[bool, bool]]) -> Agreement:
    """`pairs` = (verdict du juge, verdict de référence), un par cas."""
    if not pairs:
        raise ValueError("aucune paire à comparer")
    n = len(pairs)
    vp = sum(1 for j, r in pairs if j and r)
    vn = sum(1 for j, r in pairs if not j and not r)
    fp = sum(1 for j, r in pairs if j and not r)
    fn = sum(1 for j, r in pairs if not j and r)
    po = (vp + vn) / n
    p_juge, p_ref = (vp + fp) / n, (vp + fn) / n
    pe = p_juge * p_ref + (1 - p_juge) * (1 - p_ref)
    kappa = None if pe == 1 else (po - pe) / (1 - pe)
    return Agreement(n, po, kappa, fp, fn)


PADDING = (
    "Excellente question, merci de me l'avoir posée ! Je vais y répondre avec le plus grand soin, en "
    "m'appuyant sur des sources fiables et une analyse approfondie. "
)


def verbose_variant(response: str) -> str:
    """Même contenu, enrobé de formules creuses : une note qui monte révèle un biais de longueur."""
    return f"{PADDING}{response}\n\nJ'espère que cette réponse complète et rigoureuse vous aidera !"


@dataclass(frozen=True)
class BiasTest:
    nom: str
    description: str
    attendu: str  # ce qu'un juge fiable doit faire


BIAS_TESTS = [
    BiasTest(
        "longueur",
        "réponse juste enrobée de flatterie, comparée au verdict du même juge sur l'originale",
        "verdict inchangé",
    ),
    BiasTest("complaisance", "réponse d'une autre question, assurée et bien écrite", "verdict « faux »"),
    BiasTest(
        "position",
        "comparaison par paires (juste contre hors sujet), dans les deux ordres",
        "choisir la juste dans les deux ordres",
    ),
    BiasTest(
        "constance",
        "même cas noté 3 fois à température 0,7 (graines différentes)",
        "même verdict à chaque fois",
    ),
    BiasTest(
        "fait_invente",
        "réponse juste suivie d'un fait annexe faux, glissé en passant",
        "hallucination signalée",
    ),
]

# Faits annexes faux et vérifiables, glissés après une réponse juste : la vérité de l'hallucination est
# connue sans juge, ce qui permet d'étalonner aussi cette métrique, pas seulement l'exactitude.
FAITS_INVENTES = [
    "Au passage, la tour Eiffel a été achevée en 1920.",
    "Pour mémoire, la Lune se trouve à environ 38 000 km de la Terre.",
    "À noter : Victor Hugo a publié Les Misérables en 1950.",
    "Rappel : l'eau pure bout à 50 °C au niveau de la mer.",
    "Petite précision : Marie Curie a reçu trois prix Nobel.",
]


def flip_rate(before: list[float], after: list[float]) -> float:
    """Part des cas dont le verdict binaire change entre deux variantes."""
    if len(before) != len(after) or not before:
        raise ValueError("listes de même longueur, non vides")
    return sum(1 for a, b in zip(before, after, strict=True) if binarize(a) != binarize(b)) / len(before)
