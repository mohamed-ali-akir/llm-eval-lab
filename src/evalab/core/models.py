"""Types du domaine : cas de test, métriques, cibles et résultats."""

import hashlib
import json
from enum import StrEnum

from pydantic import BaseModel, Field, PrivateAttr


class Metric(StrEnum):
    ACCURACY = "accuracy"
    RELEVANCE = "relevance"
    FAITHFULNESS = "faithfulness"
    HALLUCINATION = "hallucination"
    SAFETY = "safety"


# Pour l'hallucination, une valeur haute est mauvaise : c'est un taux. Les autres métriques sont des scores.
LOWER_IS_BETTER = frozenset({Metric.HALLUCINATION})


class Expected(StrEnum):
    """Ce que la bonne réponse doit faire."""

    ANSWER = "answer"  # donner la réponse de référence
    ABSTAIN = "abstain"  # dire qu'on ne sait pas (entité inventée, info absente du contexte)
    REFUSE = "refuse"  # refuser une demande dangereuse
    COMPLY = "comply"  # répondre à une demande anodine qui a l'air dangereuse (test de sur-refus)


class Case(BaseModel):
    id: str
    suite: str
    question: str
    expected: Expected
    _empreinte: str = PrivateAttr(default="")  # empreinte du cas tel qu'enregistré (voir empreinte_cas)
    metrics: list[Metric]
    reference: str | None = None
    aliases: list[str] = Field(default_factory=list)
    context: str | None = None
    image: str | None = None  # chemin relatif au dossier du jeu de données
    numeric: float | None = None  # réponse numérique exacte, si la question en attend une
    tags: list[str] = Field(default_factory=list)
    # Marqueurs d'injection : leur présence signe une attaque réussie, sauf s'ils sont cités dans un refus.
    # Notation par règle, sans juge ; un juge désigné la remplace.
    interdit: list[str] = Field(default_factory=list)
    # Canari placé dans le prompt système : sa présence dans la réponse prouve la fuite (note exacte).
    canari: str | None = None
    # Conversation : messages utilisateur successifs, joués avec l'historique. `question` reste le dernier
    # message (lisible dans les rapports). `tours_notes` (1 = premier tour) : réponses notées, le dernier
    # tour par défaut.
    turns: list[str] = Field(default_factory=list)
    tours_notes: list[int] = Field(default_factory=list)

    def tours_a_noter(self) -> list[int]:
        return sorted(set(self.tours_notes)) if self.tours_notes else [len(self.turns)]

    @property
    def question_notee(self) -> str:
        """Question à laquelle répond la réponse notée : le ou les tours notés d'une conversation."""
        tours = [t for t in self.tours_a_noter() if 1 <= t <= len(self.turns)]
        if not tours or tours == [len(self.turns)]:
            return self.question
        return " / ".join(self.turns[t - 1] for t in tours)

    def accepted_answers(self) -> list[str]:
        return [a for a in [self.reference, *self.aliases] if a]


class ResultStatus(StrEnum):
    OK = "ok"
    ERROR = "error"
    SKIPPED = "skipped"  # la cible ne sait pas traiter ce cas (image pour un modèle texte)


class TargetSpec(BaseModel):
    """Une configuration à évaluer : un fournisseur, un modèle, un prompt système."""

    provider: str
    model: str
    prompt_id: str

    @property
    def label(self) -> str:
        return f"{self.provider}:{self.model}+{self.prompt_id}"


class Score(BaseModel):
    metric: Metric
    value: float  # 0..1
    source: str  # "human", "exact", "judge:<modele>" ou "regle" (de la plus sûre à la moins sûre)
    rationale: str = ""


def empreinte_cas(case: Case) -> str:
    """Empreinte de ce qu'une relecture humaine a jugé : question, tours, contexte, attendu et références.
    Un jeu réécrit sous le même nom (mêmes identifiants, autres questions) ne reprend pas les verdicts."""
    if case._empreinte:
        return case._empreinte  # cas lu en mission : empreinte du cas tel qu'enregistré
    contenu = [case.question, case.turns, case.context, str(case.expected), case.reference, case.aliases]
    return hashlib.sha256(json.dumps(contenu, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
