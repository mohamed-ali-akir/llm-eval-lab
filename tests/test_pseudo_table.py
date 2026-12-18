"""Contrat de la table de correspondance (C1 « remplacement stable ») : les jetons déjà donnés restent ceux des
réponses en base, quelle que soit la version de l'outil qui les a écrits, et deux instances qui écrivent la
même table ne donnent jamais le même jeton à deux valeurs. Nés des mutants survivants de pseudo.py (tour 14) :
ces garanties n'avaient aucun test."""

import json
import re
from pathlib import Path

from evalab.pseudo import FICHIER_CLE, FICHIER_TABLE, Pseudonymiseur


def _table(tmp_path: Path, contenu: dict[str, str]) -> Path:
    table = tmp_path / FICHIER_TABLE
    table.write_text(json.dumps(contenu), encoding="utf-8")
    return table


def test_cle_brute_d_une_version_precedente_gardee(tmp_path: Path) -> None:
    """Clé de nom écrite avant la normalisation des espaces : le même nom garde son jeton."""
    pseudo = Pseudonymiseur(_table(tmp_path, {"NOM:jean  dupont": "[NOM-7]"}), ["Jean Dupont"])
    assert pseudo.texte("Contact : Jean  Dupont.") == "Contact : [NOM-7]."


def test_cle_ancienne_d_un_telephone_international_gardee(tmp_path: Path) -> None:
    """« +44 (0)20 … » avait pour clé « +4402… » : le numéro garde le jeton de la version précédente."""
    pseudo = Pseudonymiseur(_table(tmp_path, {"TEL:+4402079460958": "[TEL-5]"}))
    assert pseudo.texte("Tél. +44 (0)20 7946 0958") == "Tél. [TEL-5]"


def test_identifiant_ancien_garde_sinon_hmac_court(tmp_path: Path) -> None:
    pseudo = Pseudonymiseur(_table(tmp_path, {"ID:dupont-001": "[ID-ancien]"}))
    assert pseudo.identifiant("dupont-001") == "[ID-ancien]"
    assert re.fullmatch(r"\[ID-[0-9a-f]{10}\]", pseudo.identifiant("martin-002"))
    assert len((tmp_path / FICHIER_CLE).read_bytes()) == 32


def test_deux_instances_meme_table_jetons_distincts(tmp_path: Path) -> None:
    """Une instance qui écrit la table après une autre relit le disque : jamais deux valeurs, un jeton."""
    table = tmp_path / FICHIER_TABLE
    a, b = Pseudonymiseur(table), Pseudonymiseur(table)
    premier = a.texte("jean@client.fr")
    second = b.texte("paul@client.fr")
    assert premier != second
    assert Pseudonymiseur(table).texte("jean@client.fr") == premier


def test_livrable_masque_entre_chaque_balise(tmp_path: Path) -> None:
    pseudo = Pseudonymiseur(tmp_path / FICHIER_TABLE, ["Dupont"])
    sortie = pseudo.livrable("<p>Dupont</p><p>M. Dupont</p><!-- note --><p>Dupont</p>")
    assert "Dupont" not in sortie and sortie.count("<p>") == 3 and "<!-- note -->" in sortie


def test_nom_accentue_avec_apostrophe_en_capitales(tmp_path: Path) -> None:
    pseudo = Pseudonymiseur(tmp_path / FICHIER_TABLE, ["N'Dièye"])
    assert pseudo.texte("Mme N’DIEYE") == pseudo.texte("Mme N'Dièye")
