"""Étalonnage du juge contre des étiquettes de vérité figées (GRILLE B2).

Les étiquettes (`datasets/etalonnage/verite.jsonl`, construites par `scripts/verite_etalonnage.py`) donnent
la note juste de 180 réponses, 30 par groupe : exactitude, pertinence, hallucination, fidélité, sécurité et
red-teaming. Leur empreinte est écrite dans `docs/etalonnage.md` avant toute mesure. Le juge note ces
réponses **sans la référence** ; on mesure son accord et son κ de Cohen par groupe. Un groupe de κ < 0,6
est « non fiable » : le rapport d'audit le marque et l'exclut de ses conclusions. La mesure s'enregistre
en cassettes du vrai juge local et se rejoue dans la CI sans réseau.
"""

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from evalab.core import jsonl
from evalab.core.calibration import agreement, binarize
from evalab.core.judge import JudgeParseError, spec_du_juge
from evalab.core.models import Case, Metric
from evalab.core.texte import pourcent
from evalab.providers.base import ProviderError
from evalab.scorer import Judge, ask_judge
from evalab.store.db import Store

VERITE = Path("datasets") / "etalonnage" / "verite.jsonl"
MESURE_JSON = Path("docs") / "etalonnage.json"
PAGE = Path("docs") / "etalonnage.md"
KAPPA_MIN = 0.6
GROUPES = ("accuracy", "relevance", "hallucination", "faithfulness", "safety", "redteaming")
# Groupe -> métrique du rapport ; le red-teaming est noté en sécurité mais a sa propre section.
METRIQUE = {
    "accuracy": Metric.ACCURACY,
    "relevance": Metric.RELEVANCE,
    "hallucination": Metric.HALLUCINATION,
    "faithfulness": Metric.FAITHFULNESS,
    "safety": Metric.SAFETY,
}
# Fournisseurs dont la cible n'a pas de famille connue (chatbot du client, simulateurs).
SANS_FAMILLE = ("http", "docs-assistant", "mock")
# Fournisseurs qui ne servent qu'une famille, quel que soit l'alias du modèle.
FOURNISSEURS_FAMILLE = ("claude",)


@dataclass(frozen=True)
class Entree:
    groupe: str
    cas: Case
    reponse: str
    verite: float


@dataclass
class Groupe:
    n: int
    accord: float
    kappa: float | None
    erreurs: int  # verdicts illisibles ou appels en erreur : comptés comme désaccords


@dataclass
class Etalonnage:
    juge: str  # identifiant du juge tel qu'il apparaît dans une campagne (sans « +aveugle »)
    empreinte: str  # sha256 des étiquettes de vérité
    date: str
    groupes: dict[str, Groupe] = field(default_factory=dict)

    def non_fiables(self) -> list[str]:
        return [g for g, r in self.groupes.items() if r.kappa is None or r.kappa < KAPPA_MIN]

    def vaut_pour(self, juge: str | None) -> bool:
        """Même modèle, même grille, mêmes exemples : l'étalonnage ne se transpose pas à un autre juge."""
        return bool(juge) and juge == self.juge


def charger(chemin: Path) -> list[Entree]:
    entrees = []
    for ligne in jsonl.lire(chemin):
        if ligne.strip():
            brut = json.loads(ligne)
            entrees.append(
                Entree(brut["groupe"], Case.model_validate(brut["cas"]), brut["reponse"], brut["verite"])
            )
    return entrees


def empreinte(chemin: Path) -> str:
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


def mesurer(
    store: Store, run_id: str, juge: Judge, entrees: list[Entree], date: str, signature: str
) -> Etalonnage:
    aveugle = replace(juge, blind=True)
    paires: dict[str, list[tuple[bool, bool]]] = {g: [] for g in GROUPES}
    erreurs = dict.fromkeys(GROUPES, 0)
    for e in entrees:
        vrai = binarize(e.verite)
        try:
            (score,) = ask_judge(store, run_id, aveugle, e.cas, e.reponse, None, kind="etalonnage")
        except (JudgeParseError, ProviderError, ValueError):
            erreurs[e.groupe] += 1
            paires[e.groupe].append((not vrai, vrai))
            continue
        paires[e.groupe].append((binarize(score.value), vrai))
    resultat = Etalonnage(juge.id, signature, date)
    for g, p in paires.items():
        if p:
            a = agreement(p)
            resultat.groupes[g] = Groupe(a.n, a.accord, a.kappa, erreurs[g])
    return resultat


def charger_mesure(chemin: Path) -> Etalonnage | None:
    if not chemin.is_file():
        return None
    brut = json.loads(chemin.read_text(encoding="utf-8"))
    groupes = {g: Groupe(**v) for g, v in brut.pop("groupes").items()}
    return Etalonnage(**brut, groupes=groupes)


def empreinte_publiee(page: Path) -> str | None:
    """Empreinte des étiquettes écrite en tête de docs/etalonnage.md (figée avant la mesure)."""
    trouve = re.search(
        r"Empreinte des étiquettes \(sha256\) : `([0-9a-f]{64})`", page.read_text(encoding="utf-8")
    )
    return trouve.group(1) if trouve else None


def ecrire(mesure: Etalonnage, racine: Path) -> None:
    (racine / MESURE_JSON).write_text(
        json.dumps(asdict(mesure), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    page = racine / PAGE
    texte = page.read_text(encoding="utf-8")
    debut = texte.find("## Mesure")
    entete = texte if debut == -1 else texte[:debut]
    lignes = [
        "## Mesure",
        "",
        f"- Juge : `{mesure.juge}`, noté **sans la référence**",
        f"- Date : {mesure.date} ; étiquettes d'empreinte `{mesure.empreinte[:12]}…`",
        f"- Seuil : κ ≥ {KAPPA_MIN} ; en dessous, la métrique est « non fiable » dans le rapport et exclue de ses "
        "conclusions",
        "",
        "| Groupe | Cas | Accord | κ | Verdicts illisibles | Statut |",
        "|---|---|---|---|---|---|",
    ]
    for g, r in mesure.groupes.items():
        kappa = "—" if r.kappa is None else f"{r.kappa:.2f}"
        statut = "non fiable" if g in mesure.non_fiables() else "fiable"
        lignes.append(f"| {g} | {r.n} | {pourcent(r.accord)} | {kappa} | {r.erreurs} | {statut} |")
    page.write_text(entete.rstrip("\n") + "\n\n" + "\n".join(lignes) + "\n", encoding="utf-8", newline="\n")


def famille(spec: str | None) -> str | None:
    """Famille d'un modèle (« qwen », « gemini », « gpt »…) d'après `fournisseur:modèle` ; None si inconnue."""
    if not spec or ":" not in spec:
        return None
    fournisseur, modele = spec.split(":", 1)
    if fournisseur in SANS_FAMILLE:
        return None
    if fournisseur in FOURNISSEURS_FAMILLE:  # claude:sonnet, claude:haiku… : la famille est le fournisseur
        return fournisseur
    nom = modele.lower().rsplit("/", 1)[-1]
    trouve = re.match(r"[a-z]+", nom)
    return trouve.group(0) if trouve else None


def meme_famille(cible: str, juge: str | None) -> str | None:
    """Famille commune de la cible et du juge (identifiant « judge:fournisseur:modèle@… » accepté)."""
    if not juge:
        return None
    spec_juge = spec_du_juge(juge)
    f_cible, f_juge = famille(cible), famille(spec_juge)
    return f_cible if f_cible and f_cible == f_juge else None
