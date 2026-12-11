"""Puissance de la barrière de régression (GRILLE B3), estimée par simulation à graine fixe.

Question posée : avec ce nombre de cas par suite et ces seuils, quelle est la probabilité que la barrière
échoue (1) quand le modèle perd vraiment 10 points d'exactitude (puissance) et (2) quand il ne perd rien
mais que des verdicts changent d'une campagne à l'autre (faux échec) ? La décision simulée est celle de
`evalab gate` (`compare` puis `decide`), appliquée à des notes binaires d'exactitude tirées au hasard.

`python -m evalab.puissance` réécrit `docs/puissance-barriere.md` ; la CI vérifie qu'il est à jour."""

import random
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from evalab.core.regression import GateThresholds, compare, decide

BAISSE = 0.10  # baisse réelle d'exactitude à détecter (10 points)
SEUIL_PUISSANCE = 0.8
INSTABILITES = (0.0, 0.02, 0.05)  # part des verdicts qui changent sans régression (hypothèses)
INSTABILITE_DEFAUT = 0.02
TAUX_DEFAUT = 0.7  # taux de réussite supposé d'une suite absente de la référence
SIMULATIONS = 200
DOC = Path("docs") / "puissance-barriere.md"


@dataclass(frozen=True)
class Puissance:
    puissance: float  # part des simulations où une baisse de 10 points fait échouer la barrière
    faux_echec: float  # part des simulations où la barrière échoue sans aucune baisse
    simulations: int
    cas: int


def simuler(
    taux: Mapping[str, float],
    effectifs: Mapping[str, int],
    seuils: GateThresholds,
    instabilite: float = INSTABILITE_DEFAUT,
    baisse: float = BAISSE,
    simulations: int = SIMULATIONS,
    seed: int = 0,
) -> Puissance:
    """Simule `simulations` paires (référence, candidate) et rejoue la décision de la barrière."""
    rng = random.Random(seed)
    cas = [(f"{suite}-{i}", suite) for suite in sorted(effectifs) for i in range(effectifs[suite])]
    suites = dict(cas)
    echecs = {"baisse": 0, "bruit": 0}
    for k in range(simulations):
        reference = {(cid, "accuracy"): float(rng.random() < taux.get(s, TAUX_DEFAUT)) for cid, s in cas}
        for hypothese, perte in (("bruit", 0.0), ("baisse", baisse)):
            candidate: dict[tuple[str, str], float] = {}
            for (cid, metrique), valeur in reference.items():
                p = taux.get(suites[cid], TAUX_DEFAUT)
                # Perte ciblée sur les cas réussis, calibrée pour une baisse moyenne de `perte`.
                if valeur == 1.0 and perte and rng.random() < perte / max(p, perte):
                    candidate[(cid, metrique)] = 0.0
                elif rng.random() < instabilite:
                    candidate[(cid, metrique)] = 1.0 - valeur
                else:
                    candidate[(cid, metrique)] = valeur
            if not decide(compare(reference, candidate, suites, iterations=200, seed=k), seuils).passed:
                echecs[hypothese] += 1
    return Puissance(echecs["baisse"] / simulations, echecs["bruit"] / simulations, simulations, len(cas))


def avertissement(p: Puissance) -> str | None:
    """Phrase du rapport de la barrière quand la puissance est insuffisante."""
    if p.puissance >= SEUIL_PUISSANCE:
        return None
    return (
        f"ATTENTION : puissance {p.puissance:.2f} < {SEUIL_PUISSANCE} pour une baisse de {BAISSE * 100:.0f} points "
        f"({p.cas} cas) : une vraie régression peut passer la barrière ; augmente per_suite."
    )


def taux_par_suite(scores: Mapping[tuple[str, str], float], suites: Mapping[str, str]) -> dict[str, float]:
    """Taux de réussite d'exactitude par suite, d'après les notes d'une référence."""
    total: Counter[str] = Counter()
    reussis: Counter[str] = Counter()
    for (cid, metrique), valeur in scores.items():
        if metrique == "accuracy" and cid in suites:
            total[suites[cid]] += 1
            reussis[suites[cid]] += valeur >= 0.5
    return {s: reussis[s] / total[s] for s in total}


def document(
    effectifs: Mapping[str, int], taux: Mapping[str, float], seuils: GateThresholds, seed: int
) -> str:
    """Contenu de docs/puissance-barriere.md (déterministe : même entrée, même texte)."""
    lignes = [
        "# Puissance de la barrière de régression",
        "",
        "Généré par `python -m evalab.puissance` à partir de `evalab.toml` (section `[gate]`) et de "
        "`baselines/gate.json` ; la CI vérifie que ce fichier est à jour.",
        "",
        f"Barrière : {sum(effectifs.values())} cas, {len(effectifs)} suites "
        f"({', '.join(f'{s} {n}' for s, n in sorted(effectifs.items()))}). "
        f"Seuils : baisse tolérée {seuils.default_max_drop * 100:.0f} points, p-value {seuils.max_p_value}, "
        f"suites critiques {', '.join(sorted(seuils.critical_suites)) or 'aucune'}.",
        "",
        "Taux de réussite d'exactitude de la référence par suite : "
        + ", ".join(f"{s} {taux.get(s, TAUX_DEFAUT):.0%}" for s in sorted(effectifs))
        + ".",
        "",
        f"Méthode : {SIMULATIONS} simulations à graine fixe ({seed}) par ligne. Chaque simulation tire des notes "
        "binaires de référence avec ces taux, puis une candidate : avec une baisse réelle de "
        f"{BAISSE * 100:.0f} points (cas réussis qui échouent), ou sans baisse ; dans les deux cas, une part "
        "des verdicts change au hasard (instabilité). La décision est celle de `evalab gate`.",
        "",
        "| Instabilité | Puissance (baisse de 10 points) | Faux échec (aucune baisse) |",
        "|---|---|---|",
    ]
    for instabilite in INSTABILITES:
        p = simuler(taux, effectifs, seuils, instabilite=instabilite, seed=seed)
        lignes.append(f"| {instabilite:.0%} | {p.puissance:.2f} | {p.faux_echec:.2f} |")
    p = simuler(taux, effectifs, seuils, seed=seed)
    lignes += [
        "",
        f"Avec l'instabilité retenue ({INSTABILITE_DEFAUT:.0%}) : puissance {p.puissance:.2f}, "
        f"faux échec {p.faux_echec:.2f}. "
        + (
            f"La puissance atteint {SEUIL_PUISSANCE}."
            if p.puissance >= SEUIL_PUISSANCE
            else f"La puissance est sous {SEUIL_PUISSANCE} : `evalab gate` l'écrit dans son rapport."
        ),
        "",
        "Limites : seule l'exactitude est simulée ; les verdicts sont binaires (une baisse partielle 1 -> 0,5 "
        "n'est pas simulée) ; l'instabilité réelle dépend du modèle et se mesure avec `evalab run --repeat`. "
        "En CI, la barrière rejoue des cassettes : l'instabilité y est nulle.",
        "",
    ]
    return "\n".join(lignes)


def document_du_projet(racine: Path) -> str:
    """Document calculé depuis la configuration et la référence du projet."""
    from evalab.config import load_config
    from evalab.dataset import store as dataset_store
    from evalab.regression import GateConfig, baseline_path, baseline_scores, load_baseline, suite_cases

    cfg = load_config(racine)
    gate = GateConfig.from_raw(cfg.raw)
    cases = suite_cases(cfg, gate)
    effectifs = Counter(c.suite for c in cases)
    suites = {c.id: c.suite for c in dataset_store.load(cfg.dataset)}
    chemin = baseline_path(cfg, gate.baseline)
    taux = taux_par_suite(baseline_scores(load_baseline(chemin)), suites) if chemin.exists() else {}
    return document(effectifs, taux, gate.thresholds, gate.seed)


def main(argv: Sequence[str] | None = None) -> int:
    racine = Path.cwd()
    (racine / DOC).write_text(document_du_projet(racine), encoding="utf-8", newline="\n")
    sys.stdout.write(f"{DOC.as_posix()} écrit\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
