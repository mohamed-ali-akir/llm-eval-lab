"""Lecture de evalab.toml."""

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Config:
    root: Path
    db: Path
    dataset: Path
    prompts: Path
    cassettes: Path
    raw: dict[str, Any] = field(default_factory=dict)
    mission: str | None = None  # mission active : base et cassettes sont alors les siennes


@dataclass(frozen=True)
class EspaceMission:
    nom: str
    db: Path
    cassettes: Path


_espace: EspaceMission | None = None


def activer_mission(espace: EspaceMission | None) -> None:
    """Toute configuration chargée ensuite lit et écrit dans l'espace de la mission (None : le projet)."""
    global _espace
    _espace = espace


def load_config(root: Path | None = None) -> Config:
    root = (root or Path.cwd()).resolve()
    fichier = root / "evalab.toml"
    raw = tomllib.loads(fichier.read_text(encoding="utf-8")) if fichier.exists() else {}

    def chemin(cle: str, defaut: str) -> Path:
        return root / str(raw.get(cle, defaut))

    if _espace is not None:
        return Config(
            root,
            _espace.db,
            chemin("dataset", "datasets/v1"),
            chemin("prompts", "prompts"),
            _espace.cassettes,
            raw,
            _espace.nom,
        )
    return Config(
        root,
        chemin("db", "data/evalab.db"),
        chemin("dataset", "datasets/v1"),
        chemin("prompts", "prompts"),
        chemin("cassettes", "cassettes"),
        raw,
    )


def resolve_dataset(cfg: Config, dataset: str | None) -> Path:
    """Résout un nom de jeu (`datasets/<nom>`) ou un chemin vers un dossier de jeu de données."""
    if not dataset:
        return cfg.dataset
    par_nom = cfg.root / "datasets" / dataset
    if (par_nom / "cases.jsonl").is_file():
        return par_nom
    chemin = Path(dataset)
    if not chemin.is_absolute():
        chemin = (cfg.root / chemin).resolve()
    if (chemin / "cases.jsonl").is_file():
        return chemin
    raise FileNotFoundError(
        f"jeu de données introuvable : « {dataset} » (ni dans {par_nom}, ni dans {chemin})"
    )
