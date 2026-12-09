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


def load_config(root: Path | None = None) -> Config:
    root = (root or Path.cwd()).resolve()
    fichier = root / "evalab.toml"
    raw = tomllib.loads(fichier.read_text(encoding="utf-8")) if fichier.exists() else {}

    def chemin(cle: str, defaut: str) -> Path:
        return root / str(raw.get(cle, defaut))

    return Config(
        root,
        chemin("db", "data/evalab.db"),
        chemin("dataset", "datasets/v1"),
        chemin("prompts", "prompts"),
        chemin("cassettes", "cassettes"),
        raw,
    )
