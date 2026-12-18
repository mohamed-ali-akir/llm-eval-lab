"""Coût et durée annoncés avant une campagne, plafond de dépense pendant (GRILLE D3).

Ce sont des estimations : les jetons sont comptés à raison de 4 caractères par jeton, la longueur des
réponses est supposée, et les tarifs viennent de la configuration (`[tarifs."fournisseur:modèle"]`)."""

import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from evalab.core.judge import SYSTEM as SYSTEM_JUGE
from evalab.core.judge import judge_prompt
from evalab.core.models import Case
from evalab.prompts import user_message
from evalab.providers.base import CARACTERES_PAR_JETON
from evalab.providers.remote import GEMINI_PRIX
from evalab.store.db import Store

SORTIE_CIBLE = 250  # jetons supposés par réponse de la cible (plafonnés par --max-tokens)
SORTIE_JUGE = 150  # jetons supposés par verdict du juge
LATENCE_DEFAUT = 3.0  # secondes par appel, si la configuration n'en donne pas ([latence_s])
LOCAUX = ("ollama", "mock")  # pas de facture : coût nul


@dataclass(frozen=True)
class Tarif:
    entree: float  # dollars par million de jetons d'entrée
    sortie: float  # dollars par million de jetons de sortie

    def cout(self, entree: int, sortie: int) -> float:
        return (entree * self.entree + sortie * self.sortie) / 1_000_000


@dataclass(frozen=True)
class Poste:
    role: str  # « cible » ou « juge »
    spec: str
    appels: int
    jetons_entree: int
    jetons_sortie: int
    cout: float | None  # None : tarif inconnu
    duree_s: float


def table_tarifs(brut: dict[str, Any]) -> dict[str, Tarif]:
    """Tarifs de la configuration, complétés par les prix indicatifs de Gemini connus de l'outil."""
    table = {f"gemini:{m}": Tarif(e, s) for m, (e, s) in GEMINI_PRIX.items()}
    tarifs = brut.get("tarifs") or {}
    for spec, valeurs in tarifs.items() if isinstance(tarifs, dict) else []:
        try:
            table[spec] = Tarif(float(valeurs["entree"]), float(valeurs["sortie"]))
        except (KeyError, TypeError, ValueError):
            if spec not in _TARIFS_SIGNALES:
                _TARIFS_SIGNALES.add(spec)
                sys.stderr.write(
                    f'ATTENTION : evalab.toml, [tarifs."{spec}"] ignoré : entree et sortie attendues, '
                    "en nombres.\n"
                )
    return table


_TARIFS_SIGNALES: set[str] = set()


def tarif_de(spec: str, table: dict[str, Tarif]) -> Tarif | None:
    if spec in table:
        return table[spec]
    return Tarif(0.0, 0.0) if spec.split(":", 1)[0] in LOCAUX else None


def _jetons(*textes: str) -> int:
    return math.ceil(sum(len(t) for t in textes) / CARACTERES_PAR_JETON)


def estimer(
    cases: Sequence[Case],
    systeme: str,
    cible: str,
    juge: str | None,
    max_tokens: int,
    concurrence: int,
    brut: dict[str, Any],
) -> list[Poste]:
    """Appels, jetons, coût et durée prévus pour la cible puis le juge, sans aucun appel."""
    table = table_tarifs(brut)
    latences = brut.get("latence_s") or {}
    sortie = min(SORTIE_CIBLE, max_tokens)
    reponse_type = "x" * sortie * CARACTERES_PAR_JETON
    appels = entree = 0
    for case in cases:
        if not case.turns:
            appels += 1
            entree += _jetons(systeme, user_message(case))
            continue
        # Chaque tour renvoie l'historique : messages et réponses précédents.
        for i in range(len(case.turns)):
            appels += 1
            entree += _jetons(systeme, case.context or "", *case.turns[: i + 1]) + i * sortie
    postes = [_poste("cible", cible, appels, entree, appels * sortie, table, latences, concurrence)]
    if juge:
        entree_juge = sum(_jetons(SYSTEM_JUGE, judge_prompt(c, reponse_type)) for c in cases)
        postes.append(
            _poste(
                "juge", juge, len(cases), entree_juge, len(cases) * SORTIE_JUGE, table, latences, concurrence
            )
        )
    return postes


def _poste(
    role: str,
    spec: str,
    appels: int,
    entree: int,
    sortie: int,
    table: dict[str, Tarif],
    latences: dict[str, Any],
    concurrence: int,
) -> Poste:
    tarif = tarif_de(spec, table)
    latence = float(latences.get(spec, LATENCE_DEFAUT))
    return Poste(
        role,
        spec,
        appels,
        entree,
        sortie,
        tarif.cout(entree, sortie) if tarif else None,
        appels * latence / max(concurrence, 1),
    )


def cout_appels(provider: str, model: str, spans: Sequence[dict[str, Any]], table: dict[str, Tarif]) -> float:
    """Coût des appels réels d'un modèle (les réponses rejouées ne coûtent rien) : coût rapporté par le
    fournisseur, ou jetons × tarif de la configuration s'il est plus élevé (cible qui ne rapporte rien)."""
    reels = [s for s in spans if not s["cached"]]
    rapporte = sum(float(s["cost_usd"] or 0.0) for s in reels)
    tarif = tarif_de(f"{provider}:{model}", table)
    if tarif is None:
        return rapporte
    estime = tarif.cout(
        sum(int(s["input_tokens"] or 0) for s in reels), sum(int(s["output_tokens"] or 0) for s in reels)
    )
    return max(rapporte, estime)


def tarif_inconnu(
    provider: str, model: str, spans: Sequence[dict[str, Any]], table: dict[str, Tarif]
) -> bool:
    """Appels réels d'un modèle sans tarif déclaré ni coût rapporté : leur coût est inconnu, pas nul."""
    reels = [s for s in spans if not s["cached"]]
    return (
        bool(reels)
        and tarif_de(f"{provider}:{model}", table) is None
        and not any(float(s["cost_usd"] or 0.0) for s in reels)
    )


def depense(store: Store, run_id: str, brut: dict[str, Any]) -> float:
    """Dépense d'une campagne : coût rapporté par le fournisseur, ou jetons × tarif s'il est plus élevé."""
    table = table_tarifs(brut)
    total = 0.0
    for r in store.query(
        "SELECT provider, model, SUM(input_tokens) AS e, SUM(output_tokens) AS s, SUM(cost_usd) AS c "
        "FROM spans WHERE run_id=? AND cached=0 GROUP BY provider, model",
        (run_id,),
    ):
        tarif = tarif_de(f"{r['provider']}:{r['model']}", table)
        estime = tarif.cout(int(r["e"] or 0), int(r["s"] or 0)) if tarif else 0.0
        total += max(float(r["c"] or 0.0), estime)
    return total


def _duree(secondes: float) -> str:
    if secondes < 90:
        return f"{secondes:.0f} s"
    if secondes < 5400:
        return f"{secondes / 60:.0f} min"
    return f"{secondes / 3600:.1f} h"


def resume(postes: Sequence[Poste]) -> list[str]:
    """Lignes affichées par `run --dry-run`."""
    lignes = ["Estimation (aucun appel, aucune campagne créée) :"]
    for p in postes:
        cout = f"${p.cout:.4f}" if p.cout is not None else "tarif inconnu"
        lignes.append(
            f"  {p.role:<5} {p.spec:<32} {p.appels:>5} appels  ~{p.jetons_entree} jetons entrée / "
            f"~{p.jetons_sortie} sortie  coût {cout}  durée ~{_duree(p.duree_s)}"
        )
    connus = [p.cout for p in postes if p.cout is not None]
    total = f"${sum(connus):.4f}" + ("" if len(connus) == len(postes) else " (hors tarifs inconnus)")
    lignes.append(
        f"  Total : {sum(p.appels for p in postes)} appels, coût {total}, "
        f"durée ~{_duree(sum(p.duree_s for p in postes))}"
    )
    for p in postes:
        if p.cout is None:
            lignes.append(
                f'  Tarif inconnu pour {p.spec} : ajoute [tarifs."{p.spec}"] avec entree et sortie '
                "(dollars par million de jetons) dans evalab.toml."
            )
    return lignes
