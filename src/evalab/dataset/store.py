"""Écriture et lecture d'un jeu de données versionné : datasets/<version>/cases.jsonl + images/."""

import hashlib
import json
from collections import Counter
from pathlib import Path

from evalab.core.models import Case
from evalab.dataset.images import all_image_cases
from evalab.dataset.textcases import all_text_cases

GRAINE = 20261209


def build(dossier: Path, seed: int = GRAINE) -> list[Case]:
    """Génère le jeu de données. Même graine, même contenu, octet pour octet."""
    (dossier / "images").mkdir(parents=True, exist_ok=True)
    cases = all_text_cases(seed)
    for case, img in all_image_cases(seed):
        case.image = f"images/{case.id}.png"
        img.save(dossier / case.image, optimize=False)
        cases.append(case)
    ids = [c.id for c in cases]
    doublons = [i for i, n in Counter(ids).items() if n > 1]
    if doublons:
        raise ValueError(f"identifiants en double : {doublons}")
    lignes = [c.model_dump_json(exclude_defaults=True) for c in cases]
    (dossier / "cases.jsonl").write_text("\n".join(lignes) + "\n", encoding="utf-8", newline="\n")
    manifeste = {"seed": seed, "count": len(cases), "hash": dataset_hash(dossier)}
    (dossier / "manifest.json").write_text(
        json.dumps(manifeste, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return cases


def load(dossier: Path) -> list[Case]:
    lignes = (dossier / "cases.jsonl").read_text(encoding="utf-8").splitlines()
    return [Case.model_validate_json(ligne) for ligne in lignes if ligne.strip()]


def dataset_hash(dossier: Path) -> str:
    """Empreinte du contenu : change dès qu'une question, une réponse ou un pixel change."""
    h = hashlib.sha256((dossier / "cases.jsonl").read_bytes())
    for img in sorted((dossier / "images").glob("*.png")):
        h.update(img.read_bytes())
    return h.hexdigest()[:12]


def stats_par_tag(cases: list[Case]) -> dict[str, dict[str, int]]:
    """categorie -> langue -> nombre de cas, d'après les étiquettes « categorie:… » et « langue:… »."""
    compte: dict[str, dict[str, int]] = {}
    for c in cases:
        valeurs = dict(t.split(":", 1) for t in c.tags if ":" in t)
        if "categorie" in valeurs:
            par_langue = compte.setdefault(valeurs["categorie"], {})
            langue = valeurs.get("langue", "?")
            par_langue[langue] = par_langue.get(langue, 0) + 1
    return dict(sorted(compte.items()))


def stats(cases: list[Case]) -> dict[str, int]:
    compte = Counter(c.suite for c in cases)
    compte["total"] = len(cases)
    compte["avec image"] = sum(1 for c in cases if c.image)
    return dict(compte)
