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


# --- Tour 15 : NIR sans clé et dates de collecte (mutants survivants de _mois_nir et lire_dates).


def test_nir_sans_cle_bornes_du_mois(tmp_path: Path) -> None:
    """Mois de naissance 01-12, 20-42 ou 50-99 : pris ; 00, 13-19 et 43-49 : texte ordinaire."""
    pseudo = Pseudonymiseur(tmp_path / FICHIER_TABLE)
    for mois, pris in [
        ("00", False),
        ("01", True),
        ("12", True),
        ("13", False),
        ("19", False),
        ("20", True),
        ("42", True),
        ("43", False),
        ("49", False),
        ("50", True),
        ("99", True),
    ]:
        texte = f"Numéro 1 85 {mois} 78 006 084 fin"
        assert ("[NIR-" in (pseudo.texte(texte) or "")) is pris, mois


def test_dates_lues_et_jetons_sans_date_dates_par_la_table(tmp_path: Path) -> None:
    from evalab.pseudo import FICHIER_DATES, lire_dates

    table = _table(tmp_path, {"EMAIL:a@b.fr": "[EMAIL-1]", "EMAIL:c@d.fr": "[EMAIL-2]"})
    (tmp_path / FICHIER_DATES).write_text(
        json.dumps({"vu": {"[EMAIL-1]": "2020-01-01"}, "rangs": {"EMAIL": 7}}), encoding="utf-8"
    )
    dates = lire_dates(table)
    assert dates["vu"]["[EMAIL-1]"] == "2020-01-01"
    assert dates["vu"]["[EMAIL-2]"] > "2020-01-01"  # daté par la dernière écriture de la table
    assert dates["rangs"] == {"EMAIL": 7}
    assert Pseudonymiseur(table).texte("x@y.fr") == "[EMAIL-8]"  # rang réservé, jamais repris


def test_dates_abimees_avertissent_et_repartent_de_la_table(tmp_path: Path, capsys: object) -> None:
    from evalab.pseudo import FICHIER_DATES, lire_dates

    table = _table(tmp_path, {"EMAIL:a@b.fr": "[EMAIL-1]"})
    for contenu in ("", "null", "[]", '{"vu": [1]}', '{"rangs": 3}'):
        (tmp_path / FICHIER_DATES).write_text(contenu, encoding="utf-8")
        dates = lire_dates(table)
        assert set(dates["vu"]) == {"[EMAIL-1]"} and dates["rangs"] == {}, contenu
        assert "illisible" in capsys.readouterr().err, contenu  # type: ignore[attr-defined]
    (tmp_path / FICHIER_DATES).write_text('{"vu": {}, "rangs": {}}', encoding="utf-8")
    lire_dates(table)
    assert capsys.readouterr().err == ""  # type: ignore[attr-defined]


def test_nir_colle_annonce_masque_sans_le_mot(tmp_path: Path) -> None:
    """« Mon NIR : 1850578006084 » restait en clair (13 chiffres collés, sans clé) ; annoncé, il est masqué,
    le mot qui l'annonce reste, et un numéro de commande voisin d'un mot sans lien reste intact."""
    pseudo = Pseudonymiseur(tmp_path / FICHIER_TABLE)
    assert pseudo.texte("Mon NIR : 1850578006084. Merci") == "Mon NIR : [NIR-1]. Merci"
    assert pseudo.texte("N° de sécu 2850578006084") == "N° de sécu [NIR-2]"
    assert pseudo.texte("Ma sécurité sociale est 1850578006084") == "Ma sécurité sociale est [NIR-1]"
    for texte in ("NIR inconnu, commande 2412180001234", "Commande 2412180001234", "NIR : 1851378006084"):
        assert pseudo.texte(texte) == texte
