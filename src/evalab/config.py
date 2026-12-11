"""Lecture de evalab.toml."""

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evalab.core.langue import LANGUE_DEFAUT, Langue
from evalab.pseudo import Pseudonymiseur, pour_mission


@dataclass(frozen=True)
class Config:
    root: Path
    db: Path
    dataset: Path
    prompts: Path
    cassettes: Path
    raw: dict[str, Any] = field(default_factory=dict)
    mission: str | None = None  # mission active : tout ce qui s'écrit va dans son espace
    jeux: Path | None = None  # où `dataset import` écrit (défaut : <root>/datasets)
    baselines: Path | None = None  # références de la barrière (défaut : <root>/baselines)
    exports: Path | None = None  # fichiers exportés, ex. relectures (défaut : <root>/data)
    langue: Langue = LANGUE_DEFAUT  # du juge et du rapport : celle de la mission active

    @property
    def dossier_mission(self) -> Path | None:
        return self.jeux.parent if self.mission and self.jeux else None

    def pseudonymiseur(self) -> Pseudonymiseur | None:
        """En mission, toute donnée du client est pseudonymisée avant stockage (GRILLE C1)."""
        dossier = self.dossier_mission
        return pour_mission(dossier) if dossier else None

    @property
    def cibles_http(self) -> Path:
        """Description des chatbots `http:<nom>` : celle de la mission si elle est active."""
        return (self.jeux.parent if self.mission and self.jeux else self.root) / "cibles-http.toml"

    def jeu_de_campagne(self, nom: object) -> Path:
        """Dossier du jeu enregistré par une campagne : jeux de la mission ou du projet, sinon le jeu configuré."""
        if isinstance(nom, str) and nom:
            for racine in (self.dossier_jeux, self.root / "datasets"):
                if (racine / nom / "cases.jsonl").is_file():
                    return racine / nom
        return self.dataset

    @property
    def dossier_jeux(self) -> Path:
        return self.jeux or self.root / "datasets"

    @property
    def dossier_baselines(self) -> Path:
        return self.baselines or self.root / "baselines"

    @property
    def dossier_exports(self) -> Path:
        return self.exports or self.root / "data"


@dataclass(frozen=True)
class EspaceMission:
    nom: str
    db: Path
    cassettes: Path
    jeux: Path
    baselines: Path
    exports: Path
    langue: Langue = LANGUE_DEFAUT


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
            _espace.jeux,
            _espace.baselines,
            _espace.exports,
            _espace.langue,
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
    """Résout un nom de jeu (jeux de la mission, puis `datasets/<nom>` du projet) ou un chemin."""
    if not dataset:
        return cfg.dataset
    candidats = [cfg.dossier_jeux / dataset, cfg.root / "datasets" / dataset]
    for par_nom in candidats:
        if (par_nom / "cases.jsonl").is_file():
            return par_nom
    chemin = Path(dataset)
    if not chemin.is_absolute():
        chemin = (cfg.root / chemin).resolve()
    if (chemin / "cases.jsonl").is_file():
        return chemin
    raise FileNotFoundError(
        f"jeu de données introuvable : « {dataset} » (ni dans {candidats[0]}, ni dans {chemin})"
    )
