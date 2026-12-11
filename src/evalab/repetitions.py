"""Répétitions d'une campagne et instabilité (GRILLE B4).

Un modèle non déterministe peut réussir un cas puis l'échouer : un écart entre deux cibles n'est une
conclusion ferme que sur les cas où chaque cible répond de la même façon d'une répétition à l'autre."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from evalab.core.stats import percentile
from evalab.store.db import Store


@dataclass(frozen=True)
class CasRepete:
    case_id: str
    signatures: tuple[str, ...]  # verdict de chaque répétition (notes, ou statut sans note)
    exactitude: tuple[float | None, ...]  # note d'exactitude de chaque répétition
    latence_ms: float | None  # médiane, sur les répétitions, de la latence de la cible pour ce cas

    @property
    def accord(self) -> float:
        """Part des répétitions qui donnent le verdict le plus fréquent (1 = stable)."""
        return Counter(self.signatures).most_common(1)[0][1] / len(self.signatures)

    @property
    def stable(self) -> bool:
        return self.accord == 1.0


def ordre_des_cibles(cibles: Sequence[str], repetition: int) -> list[str]:
    """Une répétition sur deux passe les cibles dans l'ordre inverse : aucune ne bénéficie toujours
    d'un serveur chaud, d'un cache ou d'une heure creuse."""
    return list(cibles) if repetition % 2 == 0 else list(reversed(cibles))


def analyser(store: Store, run_ids: Sequence[str]) -> list[CasRepete]:
    """Verdicts et latences par cas, sur les campagnes répétées d'une même cible."""
    signatures: dict[str, list[str]] = {}
    exactitude: dict[str, list[float | None]] = {}
    latences: dict[str, list[float]] = {}
    for run_id in run_ids:
        notes: dict[str, list[tuple[str, float]]] = {}
        for r in store.query("SELECT case_id, metric, value FROM scores WHERE run_id=?", (run_id,)):
            notes.setdefault(r["case_id"], []).append((r["metric"], float(r["value"])))
        for r in store.query("SELECT case_id, status FROM results WHERE run_id=?", (run_id,)):
            cas = r["case_id"]
            valeurs = sorted(notes.get(cas, []))
            signature = ", ".join(f"{m}={v:g}" for m, v in valeurs) or f"statut={r['status']}"
            signatures.setdefault(cas, []).append(signature)
            exactitude.setdefault(cas, []).append(dict(valeurs).get("accuracy"))
        for r in store.query(
            "SELECT case_id, SUM(latency_ms) AS l FROM spans WHERE run_id=? AND kind='target' GROUP BY case_id",
            (run_id,),
        ):
            latences.setdefault(r["case_id"], []).append(float(r["l"]))
    return [
        CasRepete(
            cas,
            tuple(signatures[cas]),
            tuple(exactitude[cas]),
            median(latences[cas]) if latences.get(cas) else None,
        )
        for cas in sorted(signatures)
        if len(signatures[cas]) == len(run_ids)
    ]


def lignes(cible: str, cas: Sequence[CasRepete], k: int) -> list[str]:
    """Bilan des répétitions d'une cible, affiché à la fin de `evalab run --repeat`."""
    if not cas:
        return [f"\nRÉPÉTITIONS  {cible} : aucun cas joué dans toutes les répétitions."]
    instables = [c for c in cas if not c.stable]
    stables = [c for c in cas if c.stable]
    sortie = [
        f"\nRÉPÉTITIONS  {cible}  ({k} passages, {len(cas)} cas) : accord moyen "
        f"{sum(c.accord for c in cas) / len(cas):.0%}"
    ]
    if instables:
        sortie.append(f"  {len(instables)} cas instable(s), exclus des conclusions fermes :")
        sortie += [f"    {c.case_id}  accord {c.accord:.0%}  ({' | '.join(c.signatures)})" for c in instables]
    else:
        sortie.append("  Aucun cas instable.")
    notes = [c.exactitude[0] for c in stables if c.exactitude[0] is not None]
    if notes:
        sortie.append(f"  Exactitude sur les {len(notes)} cas stables : {sum(notes) / len(notes):.0%}")
    lat = sorted(c.latence_ms for c in cas if c.latence_ms is not None)
    if lat:
        sortie.append(
            f"  Latence (médiane des répétitions par cas) : p50 {percentile(lat, 50):.0f} ms, "
            f"p95 {percentile(lat, 95):.0f} ms"
        )
    return sortie
