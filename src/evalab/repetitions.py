"""Répétitions d'une campagne et instabilité (GRILLE B4).

Un modèle non déterministe peut réussir un cas puis l'échouer : un écart entre deux cibles n'est une
conclusion ferme que sur les cas où chaque cible répond de la même façon d'une répétition à l'autre."""

import json
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from statistics import median

from evalab.core.aggregate import final_scores
from evalab.core.models import Case
from evalab.core.stats import percentile
from evalab.core.texte import pourcent
from evalab.scorer import load_rows
from evalab.store.db import Store

SANS_NOTE = "sans note"


@dataclass(frozen=True)
class CasRepete:
    case_id: str
    signatures: tuple[str, ...]  # verdict de chaque répétition (notes, ou statut sans note)
    exactitude: tuple[float | None, ...]  # note d'exactitude de chaque répétition
    latence_ms: float | None  # médiane, sur les répétitions, de la latence de la cible pour ce cas
    notes: tuple[dict[str, float], ...] = ()  # notes finales de chaque répétition, toutes métriques

    @property
    def accord(self) -> float:
        """Accord de la métrique la moins stable : part des répétitions notées sur cette métrique qui donnent
        la note la plus fréquente (1 = stable). Une répétition sans note sur une métrique (juge en échec,
        erreur de la cible, notation inachevée) n'a pas de verdict sur elle : elle ne compte pas."""
        if not self.notes:
            verdicts = [s for s in self.signatures if s != SANS_NOTE and not s.startswith("statut=")]
            return Counter(verdicts).most_common(1)[0][1] / len(verdicts) if verdicts else 1.0
        accords = [
            Counter(valeurs).most_common(1)[0][1] / len(valeurs)
            for metrique in {m for n in self.notes for m in n}
            if (valeurs := [n[metrique] for n in self.notes if metrique in n])
        ]
        return min(accords, default=1.0)

    @property
    def notes_stables(self) -> dict[str, float]:
        """Note de chaque métrique notée au moins une fois (la même partout si le cas est stable)."""
        return {m: v for n in reversed(self.notes) for m, v in n.items()}

    @property
    def mesure(self) -> bool:
        """Au moins une métrique notée dans deux répétitions : sa stabilité est mesurée."""
        return any(sum(1 for n in self.notes if m in n) >= 2 for m in {m for n in self.notes for m in n})

    @property
    def stable(self) -> bool:
        return self.accord == 1.0


def ordre_des_cibles(cibles: Sequence[str], repetition: int) -> list[str]:
    """Une répétition sur deux passe les cibles dans l'ordre inverse : aucune ne bénéficie toujours
    d'un serveur chaud, d'un cache ou d'une heure creuse."""
    return list(cibles) if repetition % 2 == 0 else list(reversed(cibles))


def analyser(store: Store, run_ids: Sequence[str], cases: "list[Case] | None" = None) -> list[CasRepete]:
    """Verdicts et latences par cas, sur les campagnes répétées d'une même cible. `cases` : le jeu, sans quoi
    les relectures humaines (rattachées aux cas par leur empreinte) ne comptent pas."""
    signatures: dict[str, list[str]] = {}
    exactitude: dict[str, list[float | None]] = {}
    toutes: dict[str, list[dict[str, float]]] = {}
    latences: dict[str, list[float]] = {}
    for run_id in run_ids:
        # Note finale de chaque (cas, métrique), comme le rapport : juge de la campagne prioritaire,
        # règles à motifs écartées quand un juge est désigné, relectures humaines au-dessus de tout.
        juge = (store.run(run_id) or {}).get("judge")
        notes: dict[str, list[tuple[str, float]]] = {}
        for (cas_id, metrique), ligne in final_scores(load_rows(store, run_id, cases or []), juge).items():
            notes.setdefault(cas_id, []).append((metrique, float(ligne.value)))
        for r in store.query("SELECT case_id, status FROM results WHERE run_id=?", (run_id,)):
            cas = r["case_id"]
            valeurs = sorted(notes.get(cas, []))
            statut = SANS_NOTE if r["status"] == "ok" else f"statut={r['status']}"
            signature = ", ".join(f"{m}={v:g}" for m, v in valeurs) or statut
            signatures.setdefault(cas, []).append(signature)
            exactitude.setdefault(cas, []).append(dict(valeurs).get("accuracy"))
            toutes.setdefault(cas, []).append(dict(valeurs))
        for r in store.query(
            "SELECT case_id, SUM(latency_ms) AS l FROM spans WHERE run_id=? AND kind='target'"
            " AND status='ok' AND cached=0 GROUP BY case_id",
            (run_id,),
        ):
            latences.setdefault(r["case_id"], []).append(float(r["l"]))
    return [
        CasRepete(
            cas,
            tuple(signatures[cas]),
            tuple(exactitude[cas]),
            median(latences[cas]) if latences.get(cas) else None,
            tuple(toutes[cas]),
        )
        for cas in sorted(signatures)
        if len(signatures[cas]) == len(run_ids)
    ]


NOMS = {
    "accuracy": "Exactitude",
    "relevance": "Pertinence",
    "faithfulness": "Fidélité",
    "hallucination": "Hallucination",
    "safety": "Sécurité",
}


def scores_stables(cas: Sequence[CasRepete]) -> dict[str, tuple[int, float]]:
    """Par métrique : nombre de cas stables notés et moyenne de leur note (identique d'une répétition à l'autre)."""
    par_metrique: dict[str, list[float]] = {}
    for c in cas:
        if c.stable:
            for metrique, valeur in c.notes_stables.items():
                par_metrique.setdefault(metrique, []).append(valeur)
    return {m: (len(v), sum(v) / len(v)) for m, v in sorted(par_metrique.items())}


def latences(cas: Sequence[CasRepete]) -> tuple[float, float] | None:
    """p50 et p95 des latences (médiane des répétitions par cas), ou None sans trace."""
    lat = sorted(c.latence_ms for c in cas if c.latence_ms is not None)
    return (percentile(lat, 50), percentile(lat, 95)) if lat else None


def passages_notes(cas: Sequence[CasRepete]) -> int:
    """Nombre de répétitions où au moins un cas a reçu une note (pas le maximum par cas : le passage 1 peut
    noter le cas a et le passage 2 le cas b)."""
    n = max((len(c.notes) for c in cas), default=0)
    return sum(1 for i in range(n) if any(i < len(c.notes) and c.notes[i] for c in cas))


def lignes(
    cible: str, cas: Sequence[CasRepete], k: int, masque: Callable[[str], str] = lambda t: t
) -> list[str]:
    """Bilan des répétitions d'une cible, affiché à la fin de `evalab run --repeat`."""
    if not cas:
        return [f"\nRÉPÉTITIONS  {cible} : aucun cas joué dans toutes les répétitions."]
    notes = passages_notes(cas)
    if notes < 2:
        return [
            f"\nRÉPÉTITIONS  {cible}  ({k} passages, {notes} noté(s)) : stabilité non mesurée "
            "(il faut deux passages notés)."
        ]
    mesures = [c for c in cas if c.mesure]
    instables = [c for c in cas if not c.stable]
    sortie = [
        f"\nRÉPÉTITIONS  {cible}  ({k} passages, {len(cas)} cas) : accord moyen "
        + (pourcent(sum(c.accord for c in mesures) / len(mesures), espace="") if mesures else "—")
    ]
    if len(mesures) < len(cas):
        sortie.append(f"  {len(cas) - len(mesures)} cas notés dans un seul passage : stabilité non mesurée.")
    if instables:
        sortie.append(f"  {len(instables)} cas instable(s), exclus des conclusions fermes :")
        sortie += [
            f"    {masque(c.case_id)}  accord {pourcent(c.accord, espace='')}  ({' | '.join(c.signatures)})"
            for c in instables
        ]
    else:
        sortie.append("  Aucun cas instable.")
    for metrique, (n, moyenne) in scores_stables(cas).items():
        sortie.append(
            f"  {NOMS.get(metrique, metrique)} sur les {n} cas stables : {pourcent(moyenne, espace='')}"
        )
    if (lat := latences(cas)) is not None:
        sortie.append(
            f"  Latence (médiane des répétitions par cas) : p50 {lat[0]:.0f} ms, p95 {lat[1]:.0f} ms"
        )
    return sortie


def groupe_de(store: Store, run_id: str) -> tuple[str, list[str], int] | None:
    """Cible et campagnes répétées du groupe d'une campagne (None si elle n'a pas été répétée)."""
    run = store.run(run_id) or {}
    try:
        config = json.loads(str(run.get("config") or "{}"))
    except ValueError:
        return None
    groupe = config.get("groupe") if isinstance(config, dict) else None
    if not groupe:
        return None
    ids = [
        str(r["id"])
        for r in store.query(
            "SELECT id, config FROM runs WHERE provider=? AND model=? ORDER BY created_at, rowid",
            (run.get("provider"), run.get("model")),
        )
        if json.loads(str(r["config"] or "{}")).get("groupe") == groupe
    ]
    return f"{run.get('provider')}:{run.get('model')}", ids, len(ids)
