"""Lecture de evalab.toml."""

import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evalab.core.erreurs import FauteUtilisateur
from evalab.core.langue import LANGUE_DEFAUT, Langue
from evalab.core.models import Case
from evalab.dataset import store as dataset_store
from evalab.pseudo import Pseudonymiseur, pour_mission, pseudonymiser_cas


class JeuAbsent(FauteUtilisateur, FileNotFoundError):
    """`-d <nom>` ne désigne aucun jeu (ni dans la mission, ni dans datasets/, ni un chemin)."""


class ConfigInvalide(FauteUtilisateur, ValueError):
    """evalab.toml illisible ou mal formé."""


class JeuIntrouvable(FauteUtilisateur, ValueError):
    """Le jeu enregistré par une campagne n'existe plus : relire un autre jeu donnerait un rapport faux."""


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

    def nom_de_fichier(self, nom: str) -> str:
        """En mission, un nom de fichier choisi par l'auditeur (« rapport-dupont.html ») est pseudonymisé comme
        un texte : le nom d'un client ne s'écrit ni dans l'espace ni dans la console."""
        pseudo = self.pseudonymiseur()
        return pseudo.texte(nom) if pseudo is not None else nom

    def console(self, texte: str) -> str:
        """En mission, une donnée affichée dans la console (libellé, identifiant de cas, suite) passe par le
        filtre final des livrables : un nom ajouté à noms.txt après l'enregistrement n'y sort pas en clair.
        Réservé aux données : une commande à recopier, une cible ou un chemin ne passent pas par ici."""
        pseudo = self.pseudonymiseur()
        return pseudo.livrable(texte, balisage=False) if pseudo is not None else texte

    def charger_jeu(self, dossier: Path) -> "list[Case]":
        """Cas d'un jeu ; en mission, pseudonymisés comme les réponses (jeu du projet passé par -d compris)."""
        self.exiger_hors_autre_mission(dossier)
        cases = dataset_store.load(dossier)
        pseudo = self.pseudonymiseur()
        if pseudo is None:
            return cases
        # Un jeu importé dans la mission garde ses identifiants lisibles (déjà pseudonymisés à l'import) ; un
        # jeu lu ailleurs (-d hors mission) ne l'a jamais été : ses identifiants deviennent des jetons.
        importe = dossier.resolve().parent == self.dossier_jeux.resolve()
        return pseudonymiser_cas(cases, pseudo, identifiants="fige" if importe else "jeton")

    @property
    def cibles_http(self) -> Path:
        """Description des chatbots `http:<nom>` : celle de la mission si elle est active."""
        return (self.jeux.parent if self.mission and self.jeux else self.root) / "cibles-http.toml"

    def nom_de_jeu(self, dossier: Path) -> str:
        """Ce qu'une campagne enregistre de son jeu : son nom s'il est rangé dans les jeux (mission ou projet)
        ou s'il est le jeu configuré, sinon son chemin absolu, pour que les rapports relisent le même jeu."""
        if dossier.resolve() == self.dataset.resolve() or any(
            dossier.resolve() == (racine / dossier.name).resolve()
            for racine in (self.dossier_jeux, self.root / "datasets")
        ):
            nom = dossier.name
        else:
            nom = str(dossier.resolve())
        deja_range = (
            self.dossier_jeux is not None
            and (self.dossier_jeux / dossier.name).resolve() == dossier.resolve()
        )
        if (pseudo := self.pseudonymiseur()) is not None and pseudo.texte(nom) != nom and not deja_range:
            raise JeuIntrouvable(
                f"le nom du jeu « {pseudo.texte(nom)} » contient une donnée du client (noms.txt) : il serait "
                "enregistré en clair dans la base. Renomme le dossier du jeu avec un nom neutre."
            )
        return nom

    def nom_enregistre(self, nom: str) -> str:
        """Nom sous lequel un jeu est rangé : en mission, pseudonymisé (un « --name dupont-faq » devient le
        dossier « [NOM-1]-faq ») ; le client peut continuer à l'appeler par son nom."""
        pseudo = self.pseudonymiseur()
        return pseudo.texte(nom) if pseudo is not None else nom

    def exiger_hors_autre_mission(self, dossier: Path) -> None:
        """En mission, un jeu rangé dans une AUTRE mission est refusé : ses jetons viennent d'une autre table
        et sa purge l'ignorerait ici. Un jeu du projet ou d'ailleurs reste utilisable."""
        mission = self.dossier_mission
        if mission is None:
            from evalab.mission import dossier_missions

            missions = dossier_missions()
            cible = dossier.resolve()
            if cible.is_relative_to(missions) and cible != missions:
                espace = missions / cible.relative_to(missions).parts[0]
                if (espace / ".evalab-mission").is_file():
                    raise JeuAbsent(
                        f"« {dossier.name} » est rangé dans la mission {espace.name} : ses données ne se lisent qu'en "
                        f"mission (--mission {espace.name}), sinon elles sortiraient de son espace et de sa purge"
                    )
            return
        cible, ici = dossier.resolve(), mission.resolve()
        if not cible.is_relative_to(ici.parent) or cible.is_relative_to(ici):
            return
        voisine = ici.parent / cible.relative_to(ici.parent).parts[0]
        if (voisine / ".evalab-mission").is_file():
            raise JeuAbsent(
                f"« {dossier.name} » est un jeu d'une autre mission : en mission {mission.name}, seuls ses jeux, "
                "ceux du projet ou un dossier hors des missions sont lus"
            )

    def jeu_de_la_campagne(self, nom: object, empreinte: object = None) -> Path:
        """Comme `jeu_de_campagne`, pour la ligne de commande : un jeu introuvable arrête en code 2."""
        try:
            return self.jeu_de_campagne(nom, empreinte)
        except JeuIntrouvable as e:
            sys.stderr.write(f"ERREUR : {e}\n")
            raise SystemExit(2) from e

    def jeu_de_campagne(self, nom: object, empreinte: object = None) -> Path:
        """Dossier du jeu enregistré par une campagne (voir `nom_de_jeu`) ; le jeu configuré si la campagne
        n'en a pas enregistré. Un jeu enregistré mais introuvable est une erreur, jamais un autre jeu.

        Deux jeux du même nom (un jeu du projet, un jeu importé ensuite dans la mission) : celui dont le contenu
        a l'empreinte enregistrée par la campagne (`dataset_hash`) est le sien."""
        if not isinstance(nom, str) or not nom:
            return self.dataset
        candidats = [
            c
            for c in (
                self.dossier_jeux / nom,
                self.dossier_jeux / self.nom_enregistre(nom),
                self.root / "datasets" / nom,
                Path(nom),
            )
            if (c / "cases.jsonl").is_file()
        ]
        if len(candidats) > 1 and isinstance(empreinte, str) and empreinte:
            from evalab.dataset.store import dataset_hash

            for candidat in candidats:
                if dataset_hash(candidat) == empreinte:
                    return candidat
        if candidats:
            return candidats[0]
        if nom == self.dataset.name:
            return self.dataset
        raise JeuIntrouvable(
            f"jeu « {nom} » de la campagne introuvable ; --dataset pour indiquer où il se trouve"
        )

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
    try:
        raw = tomllib.loads(fichier.read_text(encoding="utf-8")) if fichier.exists() else {}
    except UnicodeDecodeError as e:
        raise ConfigInvalide(
            f"{fichier.name} n'est pas en UTF-8 ({e.reason}) : réenregistre-le en UTF-8"
        ) from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigInvalide(
            f"{fichier.name} illisible ({e}) : marqueurs de conflit git, guillemet manquant ?"
        ) from e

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
        cfg.exiger_hors_autre_mission(cfg.dataset)
        return cfg.dataset
    candidats = [
        cfg.dossier_jeux / dataset,
        cfg.dossier_jeux / cfg.nom_enregistre(dataset),
        cfg.root / "datasets" / dataset,
    ]
    chemin = Path(dataset)
    if not chemin.is_absolute():
        chemin = (cfg.root / chemin).resolve()
    for trouve in (*candidats, chemin):
        if (trouve / "cases.jsonl").is_file():
            cfg.exiger_hors_autre_mission(trouve)
            return trouve
    raise JeuAbsent(f"jeu de données introuvable : « {dataset} » (ni dans {candidats[0]}, ni dans {chemin})")
