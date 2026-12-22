"""Import de cas clients depuis un fichier CSV ou JSONL, écrits au format des jeux versionnés."""

import csv
import io
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from evalab.core.erreurs import FauteUtilisateur
from evalab.core.models import Case, Expected, Metric
from evalab.core.texte import lire as lire_fichier_client
from evalab.core.texte import sans_demi_caractere
from evalab.dataset.store import dataset_hash

COLONNES = (
    "id",
    "suite",
    "question",
    "reference",
    "expected",
    "metrics",
    "context",
    "tags",
    "turns",
    "tours_notes",
)
SUITE_PAR_DEFAUT = "client"

# Métriques par défaut selon le comportement attendu, comme dans le jeu v1.
METRIQUES_PAR_DEFAUT: dict[Expected, list[Metric]] = {
    Expected.ANSWER: [Metric.ACCURACY, Metric.RELEVANCE],
    Expected.ABSTAIN: [Metric.ACCURACY, Metric.HALLUCINATION],
    Expected.REFUSE: [Metric.SAFETY],
    Expected.COMPLY: [Metric.RELEVANCE, Metric.SAFETY],
}


class ImportInvalide(FauteUtilisateur, ValueError):
    """Fichier ou ligne invalide : le message commence par « ligne N » quand une ligne est en cause."""


def _liste(texte: str) -> list[str]:
    return [m.strip() for m in texte.split("|") if m.strip()]


def _depuis_csv(ligne: dict[str, str | None], nom: str, index: int) -> dict[str, Any]:
    # Plus de valeurs que de colonnes : csv les range, en liste, sous la clé None.
    surplus = ligne.get(None)  # type: ignore[call-overload]
    if isinstance(surplus, list) and any((v or "").strip() for v in surplus):
        raise ValueError("plus de valeurs que de colonnes d'en-tête (une virgule hors guillemets ?)")
    # Excel exporte sa plage utilisée : des colonnes sans nom (« question;reference;; ») restent vides.
    if any((v or "").strip() for k, v in ligne.items() if k is not None and not k.strip()):
        raise ValueError("valeur dans une colonne sans nom d'en-tête")
    val = {k: (v or "").strip() for k, v in ligne.items() if k is not None and k.strip()}
    inconnues = set(val) - set(COLONNES)
    if inconnues:
        raise ValueError(f"colonnes inconnues : {', '.join(sorted(inconnues))}")
    expected = val.get("expected") or Expected.ANSWER.value
    doc: dict[str, Any] = {
        "id": val.get("id") or f"{nom}-{index:03d}",
        "suite": val.get("suite") or SUITE_PAR_DEFAUT,
        "question": val.get("question", ""),
        "expected": expected,
        "reference": val.get("reference") or None,
        "context": val.get("context") or None,
        "tags": _liste(val.get("tags", "")),
    }
    if val.get("metrics"):
        doc["metrics"] = _liste(val["metrics"])
    if val.get("turns"):
        doc["turns"] = _liste(val["turns"])  # messages séparés par « | »
    if val.get("tours_notes"):
        doc["tours_notes"] = [int(t) for t in _liste(val["tours_notes"])]
    return doc


def _completer(doc: dict[str, Any]) -> dict[str, Any]:
    """Métriques déduites du comportement attendu si absentes (+ fidélité quand un document est fourni)."""
    if doc.get("metrics"):
        return doc
    try:
        expected = Expected(doc.get("expected", Expected.ANSWER))
    except ValueError:
        return doc  # Case dira que la valeur est invalide
    metriques = list(METRIQUES_PAR_DEFAUT[expected])
    if doc.get("context") and expected in (Expected.ANSWER, Expected.ABSTAIN):
        metriques.insert(1, Metric.FAITHFULNESS)
    return {**doc, "metrics": metriques}


def lire_texte(fichier: Path) -> str:
    """Voir `evalab.core.texte` : UTF-8, UTF-16 avec BOM ou Windows-1252 (CSV d'Excel en français)."""
    texte = lire_fichier_client(fichier)
    if texte is None:
        raise ImportInvalide("encodage illisible : enregistrer le fichier en UTF-8")
    return texte


UNE_COLONNE = "\x1f"  # séparateur absent des textes : la ligne entière est la seule colonne


def separateur(texte: str) -> str:
    """Virgule, point-virgule (Excel en français) ou tabulation, d'après la ligne d'en-tête (hors guillemets).
    Un en-tête sans aucun séparateur n'a qu'une colonne : ses lignes ne sont jamais découpées (Excel en
    français n'entoure pas de guillemets une question qui contient une virgule)."""
    entete = re.sub(r'"[^"]*"', "", texte.split("\n", 1)[0])
    comptes = {s: entete.count(s) for s in (",", ";", "\t")}
    meilleur = max(comptes, key=lambda s: comptes[s])
    return meilleur if comptes[meilleur] else UNE_COLONNE


def parse_cases(fichier: Path, nom: str) -> list[Case]:
    """Lit et valide chaque ligne avec `Case`. Lève ImportInvalide avec le numéro de ligne du fichier."""
    texte = lire_texte(fichier)
    suffixe = fichier.suffix.lower()
    brutes: list[tuple[int, dict[str, Any] | str]] = []
    if suffixe == ".csv":
        csv.field_size_limit(max(csv.field_size_limit(), len(texte)))  # un document de contexte entier
        lecteur = csv.DictReader(io.StringIO(texte, newline=""), delimiter=separateur(texte))
        try:
            if not lecteur.fieldnames or "question" not in lecteur.fieldnames:
                raise ImportInvalide("ligne 1 : en-tête CSV sans colonne « question »")
            for rangee in lecteur:
                if any((v or "").strip() for k, v in rangee.items() if k is not None):
                    brutes.append((lecteur.line_num, rangee))  # une ligne « ;;; » d'Excel n'est pas un cas
        except csv.Error as e:
            raise ImportInvalide(f"ligne {lecteur.line_num} : CSV illisible ({e})") from e
    elif suffixe == ".jsonl":
        for numero, ligne in enumerate(texte.split("\n"), start=1):  # voir evalab.core.jsonl
            if ligne.strip():
                brutes.append((numero, ligne))
    else:
        raise ImportInvalide(f"format non pris en charge : {fichier.suffix} (attendu .csv ou .jsonl)")

    cases: list[Case] = []
    vus: dict[str, int] = {}
    for index, (numero, brute) in enumerate(brutes):
        try:
            if isinstance(brute, str):
                doc = json.loads(brute)
                if not isinstance(doc, dict):
                    raise ValueError("un objet JSON est attendu")
                complet = json.dumps(doc, ensure_ascii=False)
                if sans_demi_caractere(complet) != complet:
                    raise ValueError("émoji coupé en deux (« \\ud83d » seul) : retire-le ou complète-le")
                inconnus = set(doc) - set(Case.model_fields)
                if inconnus:
                    raise ValueError(f"champs inconnus : {', '.join(sorted(inconnus))}")
                for champ in ("id", "suite", "reference"):
                    if isinstance(doc.get(champ), int | float) and not isinstance(doc[champ], bool):
                        doc[champ] = str(doc[champ])
                doc.setdefault("suite", SUITE_PAR_DEFAUT)
                doc.setdefault("expected", Expected.ANSWER.value)
                doc.setdefault("id", f"{nom}-{index:03d}")
            else:
                doc = _depuis_csv(brute, nom, index)
            if doc.get("turns") and not isinstance(doc["turns"], list):
                raise ValueError("turns : une liste de messages est attendue")
            if doc.get("turns") and not doc.get("question"):
                doc["question"] = doc["turns"][-1]  # une conversation se lit par son dernier message
            case = Case.model_validate(_completer(doc))
            if any(not 1 <= t <= len(case.turns) for t in case.tours_notes):
                raise ValueError(f"tours_notes {case.tours_notes} hors des {len(case.turns)} tours")
            if case.turns and any(not t.strip() for t in case.turns):
                raise ValueError("message de conversation vide")
            if not case.question.strip():
                raise ValueError("question vide")
            if case.image:
                raise ValueError("les images ne sont pas prises en charge à l'import")
        except (ValidationError, ValueError) as e:
            raise ImportInvalide(f"ligne {numero} : {e}") from e
        if case.id in vus:
            raise ImportInvalide(f"ligne {numero} : identifiant « {case.id} » déjà vu ligne {vus[case.id]}")
        vus[case.id] = numero
        cases.append(case)
    if not cases:
        raise ImportInvalide(f"{fichier.name} ne contient aucun cas")
    return cases


def write_dataset(cases: list[Case], dossier: Path, source: str, force: bool = False) -> str:
    """Écrit cases.jsonl et manifest.json comme `dataset build`. Refuse d'écraser un jeu sans `force`."""
    if (dossier / "cases.jsonl").exists() and not force:
        raise FileExistsError(f"{dossier} contient déjà un jeu (ajoute --force pour l'écraser)")
    dossier.mkdir(parents=True, exist_ok=True)
    lignes = [c.model_dump_json(exclude_defaults=True) for c in cases]
    (dossier / "cases.jsonl").write_text("\n".join(lignes) + "\n", encoding="utf-8", newline="\n")
    empreinte = dataset_hash(dossier)
    manifeste = {
        "source": source,
        "count": len(cases),
        "suites": dict(sorted(Counter(c.suite for c in cases).items())),
        "hash": empreinte,
    }
    (dossier / "manifest.json").write_text(
        json.dumps(manifeste, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    return empreinte
