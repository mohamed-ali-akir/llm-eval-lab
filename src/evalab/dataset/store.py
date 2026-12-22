"""Écriture et lecture d'un jeu de données versionné : datasets/<version>/cases.jsonl + images/."""

import hashlib
import json
from collections import Counter
from pathlib import Path

from evalab.core import jsonl
from evalab.core.erreurs import FauteUtilisateur
from evalab.core.models import Case
from evalab.dataset.images import all_image_cases
from evalab.dataset.textcases import all_text_cases

GRAINE = 20261209


class ImagesAbsentes(FauteUtilisateur):
    """`dataset build` hors du jeu versionné : ses images ne se redessinent pas."""


def build(dossier: Path) -> list[Case]:
    """Régénère questions et manifeste du jeu. Même contenu à chaque fois, octet pour octet ; les images, figées,
    doivent déjà être dans le dossier."""
    cases = all_text_cases(GRAINE)
    for case in all_image_cases(GRAINE):
        case.image = f"images/{case.id}.png"
        cases.append(case)
    if manquantes := sum(1 for c in cases if c.image and not (dossier / c.image).is_file()):
        raise ImagesAbsentes(
            f"{manquantes} image(s) absente(s) de {dossier / 'images'} : copie celles de datasets/v1 (elles sont "
            "figées, `dataset build` ne régénère que les questions)"
        )
    ids = [c.id for c in cases]
    doublons = [i for i, n in Counter(ids).items() if n > 1]
    if doublons:
        raise ValueError(f"identifiants en double : {doublons}")
    lignes = [c.model_dump_json(exclude_defaults=True) for c in cases]
    (dossier / "cases.jsonl").write_text("\n".join(lignes) + "\n", encoding="utf-8", newline="\n")
    manifeste = {"seed": GRAINE, "count": len(cases), "hash": dataset_hash(dossier)}
    (dossier / "manifest.json").write_text(
        json.dumps(manifeste, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return cases


def load(dossier: Path) -> list[Case]:
    return [Case.model_validate_json(ligne) for ligne in jsonl.lire(dossier / "cases.jsonl")]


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
