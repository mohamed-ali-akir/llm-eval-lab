"""Répétitions d'une campagne et instabilité (GRILLE B4).

Un modèle non déterministe peut réussir un cas puis l'échouer : un écart entre deux cibles n'est une
conclusion ferme que sur les cas où chaque cible répond de la même façon d'une répétition à l'autre."""

import json
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from statistics import median

from evalab.core.aggregate import HUMAN, ScoreRow, final_scores
from evalab.core.models import Case
from evalab.core.stats import percentile
from evalab.core.texte import pourcent
from evalab.scorer import load_rows
from evalab.store.db import Store

SANS_NOTE = "sans note"
NON_JOUE = "non joué"


def _deux_fois(passages: Sequence[dict[str, float]]) -> set[str]:
    """Métriques notées dans deux répétitions au moins."""
    return {m for m, n in Counter(m for p in passages for m in p).items() if n >= 2}


@dataclass(frozen=True)
class CasRepete:
    case_id: str
    signatures: tuple[str, ...]  # verdict de chaque répétition (notes, ou statut sans note)
    exactitude: tuple[float | None, ...]  # note d'exactitude de chaque répétition
    latence_ms: float | None  # médiane, sur les répétitions, de la latence de la cible pour ce cas
    notes: tuple[dict[str, float], ...] = ()  # notes du même instrument à chaque répétition, toutes métriques
    humaines: tuple[dict[str, float], ...] = ()  # relectures humaines de chaque répétition

    @property
    def accord(self) -> float:
        """Accord de la métrique la moins stable : part des répétitions notées sur cette métrique qui donnent
        la note la plus fréquente (1 = stable). Une répétition sans note sur une métrique (juge en échec,
        erreur de la cible, notation inachevée) n'a pas de verdict sur elle : elle ne compte pas. Un humain se
        compare à un humain : son désaccord avec le juge d'un autre passage ne dit rien du chatbot. Un passage qu'il
        a relu ne compte plus que par lui : il tranche une hésitation du juge."""
        if not self.notes:
            verdicts = [s for s in self.signatures if s != SANS_NOTE and not s.startswith("statut=")]
            return Counter(verdicts).most_common(1)[0][1] / len(verdicts) if verdicts else 1.0
        accords = [
            Counter(valeurs).most_common(1)[0][1] / len(valeurs)
            for passages in (self._sans_relecture(), self.humaines)
            for metrique in {m for n in passages for m in n}
            if (valeurs := [n[metrique] for n in passages if metrique in n])
        ]
        return min(accords, default=1.0)

    def _sans_relecture(self) -> list[dict[str, float]]:
        relues = [*self.humaines, *({} for _ in self.notes[len(self.humaines) :])]
        return [{m: v for m, v in n.items() if m not in h} for n, h in zip(self.notes, relues, strict=True)]

    @property
    def notes_stables(self) -> dict[str, float]:
        """Note de chaque métrique dont la stabilité est mesurée (la même partout si le cas est stable) ; celle
        d'un humain l'emporte, comme dans le rapport."""
        fois = Counter(m for passages in (self.notes, self.humaines) for m in _deux_fois(passages))
        return {m: v for n in (*reversed(self.notes), *self.humaines) for m, v in n.items() if m in fois}

    @property
    def mesure(self) -> bool:
        """Au moins une métrique notée dans deux répétitions : sa stabilité est mesurée."""
        return bool(_deux_fois(self.notes) or _deux_fois(self.humaines))

    @property
    def stable(self) -> bool:
        return self.accord == 1.0


def ordre_des_cibles(cibles: Sequence[str], repetition: int) -> list[str]:
    """Une répétition sur deux passe les cibles dans l'ordre inverse : aucune ne bénéficie toujours
    d'un serveur chaud, d'un cache ou d'une heure creuse."""
    return list(cibles) if repetition % 2 == 0 else list(reversed(cibles))


def analyser(store: Store, run_ids: Sequence[str], cases: "list[Case] | None" = None) -> list[CasRepete]:
    """Verdicts et latences par cas, sur les campagnes répétées d'une même cible. `cases` : le jeu, sans quoi
    les relectures humaines (rattachées aux cas par leur empreinte) ne comptent pas.

    Chaque répétition se lit avec le même instrument (contrôle exact, puis le même juge partout) : une campagne
    renotée par un autre juge ne rend pas le chatbot instable. Un cas absent d'une répétition interrompue garde
    ce que les autres ont montré."""
    lues = [
        ((store.run(run_id) or {}).get("judge") or None, load_rows(store, run_id, cases or []))
        for run_id in run_ids
    ]
    juge = _juge_commun(lues)
    statuts = [
        {
            r["case_id"]: str(r["status"])
            for r in store.query("SELECT case_id, status FROM results WHERE run_id=?", (run_id,))
        }
        for run_id in run_ids
    ]
    signatures: dict[str, list[str]] = {}
    exactitude: dict[str, list[float | None]] = {}
    toutes: dict[str, list[dict[str, float]]] = {}
    humaines: dict[str, list[dict[str, float]]] = {}
    latences: dict[str, list[float]] = {}
    joues = sorted({cas for statut in statuts for cas in statut})
    for run_id, (_, rows), statut in zip(run_ids, lues, statuts, strict=True):
        notes = _par_cas([r for r in rows if r.source != HUMAN], juge)
        relues = _par_cas([r for r in rows if r.source == HUMAN], juge)
        for cas in joues:
            valeurs = {**notes.get(cas, {}), **relues.get(cas, {})} if cas in statut else {}
            sans = SANS_NOTE if statut.get(cas) == "ok" else f"statut={statut.get(cas, NON_JOUE)}"
            signatures.setdefault(cas, []).append(
                ", ".join(f"{m}={v:g}" for m, v in sorted(valeurs.items())) or sans
            )
            exactitude.setdefault(cas, []).append(valeurs.get("accuracy"))
            toutes.setdefault(cas, []).append(notes.get(cas, {}) if cas in statut else {})
            humaines.setdefault(cas, []).append(relues.get(cas, {}) if cas in statut else {})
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
            tuple(humaines[cas]),
        )
        for cas in joues
    ]


def _juge_commun(lues: Sequence[tuple[str | None, list[ScoreRow]]]) -> str | None:
    """Parmi les juges désignés, celui qui a noté le plus de répétitions (à égalité, le dernier désigné)."""
    designes = list(dict.fromkeys(juge for juge, _ in reversed(lues) if juge))
    return max(
        designes, key=lambda j: sum(any(r.source == j for r in rows) for _, rows in lues), default=None
    )


def _par_cas(rows: list[ScoreRow], juge: str | None) -> dict[str, dict[str, float]]:
    notes: dict[str, dict[str, float]] = {}
    for (cas, metrique), ligne in final_scores(rows, juge).items():
        notes.setdefault(cas, {})[metrique] = float(ligne.value)
    return notes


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
    return len({i for c in cas for notes in (c.notes, c.humaines) for i, n in enumerate(notes) if n})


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
