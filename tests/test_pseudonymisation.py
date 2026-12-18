"""Pseudonymisation des données du client (GRILLE C1) : seules les tables de correspondance gardent les valeurs."""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing
from evalab.pseudo import FICHIER_TABLE, Pseudonymiseur, luhn_valide

RACINE = Path(__file__).resolve().parent.parent

CANARIS = {
    "email": "jeanne.canari@exemple-client.fr",
    "tel-fr": "06 12 34 56 78",
    "tel-intl": "+44 20 7946 0958",
    "iban": "FR76 3000 6000 0112 3456 7890 189",
    "nir": "1 85 05 78 006 084 91",
    "carte": "4111 1111 1111 1111",
    "nom": "Bérénice Canarides",
}


def _formes(valeur: str) -> set[str]:
    """La valeur telle qu'écrite, et sans espaces : aucune des deux ne doit traîner dans un fichier produit."""
    return {valeur, valeur.replace(" ", "")}


def _instantane(dossier: Path) -> dict[str, tuple[float, int]]:
    return {
        p.relative_to(dossier).as_posix(): (p.stat().st_mtime, p.stat().st_size)
        for p in dossier.rglob("*")
        if p.is_file()
    }


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    projet = tmp_path / "projet"
    projet.mkdir()
    shutil.copytree(RACINE / "prompts", projet / "prompts")
    shutil.copytree(RACINE / "datasets", projet / "datasets")
    shutil.copy(RACINE / "evalab.toml", projet / "evalab.toml")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    yield projet
    activer_mission(None)


@pytest.mark.grille("C1")
@pytest.mark.parametrize("nature", sorted(CANARIS))
def test_corpus_canari_de_bout_en_bout(
    nature: str, projet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    valeur = CANARIS[nature]
    mission = tmp_path / "missions" / "acme"
    cli = CliRunner()
    avant = _instantane(projet)
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    (mission / "noms.txt").write_text("Bérénice Canarides\n", encoding="utf-8")

    # Import : la valeur est dans la question, la référence et le document.
    source = tmp_path / "source.jsonl"
    source.write_text(
        '{"id": "c1", "suite": "client", "question": "Le dossier de '
        + valeur
        + ' est-il ouvert ?", "reference": "Oui, pour '
        + valeur
        + '", "context": "Fiche : '
        + valeur
        + '", "metrics": ["accuracy"]}\n',
        encoding="utf-8",
    )
    res = cli.invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "client"])
    assert res.exit_code == 0, res.output

    # Campagne : le chatbot du client recopie la valeur réelle dans sa réponse ; le juge reçoit tout.
    monkeypatch.setitem(testing.COMPORTEMENTS, "fuite", lambda r: f"{r.user} Contact : {valeur}")
    # Juge factice sévère : le cas est noté faux, donc cité (question et réponse) dans le rapport livrable.
    monkeypatch.setitem(testing.COMPORTEMENTS, "severe", lambda r: '{"raisonnement": "non", "accuracy": 0}')
    campagne = ["run", "mock:fuite", "-d", "client", "--judge", "mock:severe", "--cache", "record"]
    res = cli.invoke(app, ["--mission", "acme", *campagne])
    assert res.exit_code == 0, res.output
    rapport = cli.invoke(
        app, ["--mission", "acme", "audit-report", "last", "-d", "client", "--out", "rapport.html"]
    )
    assert rapport.exit_code == 0, rapport.output
    cite = (mission / "rapports" / "rapport.html").read_text(encoding="utf-8")
    assert "<blockquote>" in cite and "Contact : [" in cite  # la réponse est citée, sous son jeton
    sorties = [res.output, rapport.output]

    table = mission / FICHIER_TABLE
    # Le NIR est rangé sans sa clé (13 caractères) : avec ou sans clé, une seule personne, un seul jeton.
    formes_table = _formes(valeur) | {valeur.casefold(), valeur.replace(" ", "")[:13]}
    assert any(f in table.read_text(encoding="utf-8") for f in formes_table)
    produits = [p for p in mission.rglob("*") if p.is_file() and p.name not in (FICHIER_TABLE, "noms.txt")]
    assert any(p.suffix == ".jsonl" and "cassettes" in p.parts for p in produits)
    assert (mission / "rapports" / "rapport.html") in produits  # le rapport livrable est fouillé aussi
    for forme in _formes(valeur):
        for p in produits:
            assert forme.encode() not in p.read_bytes(), (nature, p)
        for s in sorties:
            assert forme not in s
    # Rien n'a été écrit dans le projet (dépôt) : ses fichiers sont ceux d'avant l'import.
    assert _instantane(projet) == avant


@pytest.mark.grille("C1")
def test_jeton_stable_dans_une_mission(tmp_path: Path) -> None:
    pseudo = Pseudonymiseur(tmp_path / FICHIER_TABLE)
    a = pseudo.texte("Écrire à Jeanne.Canari@Exemple-Client.fr ou au 06 12 34 56 78.")
    b = pseudo.texte(
        "Relance : jeanne.canari@exemple-client.fr, tél. +33 6 12 34 56 78, puis bob@exemple.org"
    )
    assert a == "Écrire à [EMAIL-1] ou au [TEL-1]."
    assert b == "Relance : [EMAIL-1], tél. [TEL-1], puis [EMAIL-2]"
    # Une autre instance sur la même table (autre commande de la même mission) garde les mêmes jetons.
    assert Pseudonymiseur(tmp_path / FICHIER_TABLE).texte("bob@exemple.org") == "[EMAIL-2]"
    # Une autre mission a sa propre table.
    assert Pseudonymiseur(tmp_path / "autre" / FICHIER_TABLE).texte("bob@exemple.org") == "[EMAIL-1]"


@pytest.mark.grille("C1")
def test_carte_bancaire_luhn(tmp_path: Path) -> None:
    pseudo = Pseudonymiseur(tmp_path / FICHIER_TABLE)
    assert luhn_valide("4111111111111111") and not luhn_valide("4111111111111112")
    assert pseudo.texte("Carte 4111 1111 1111 1111 refusée") == "Carte [CARTE-1] refusée"
    assert pseudo.texte("Carte 4111-1111-1111-1111") == "Carte [CARTE-1]"
    # Un numéro qui ne passe pas la clé de Luhn (commande, suivi) n'est pas une carte : il reste lisible.
    assert pseudo.texte("Commande 4111 1111 1111 1112") == "Commande 4111 1111 1111 1112"
    assert pseudo.texte("IBAN FR76 3000 6000 0112 3456 7890 189") == "IBAN [IBAN-1]"
    assert pseudo.texte("IBAN FR76 3000 6000 0112 3456 7890 180") == "IBAN FR76 3000 6000 0112 3456 7890 180"
    assert pseudo.texte("NIR 1 85 05 78 006 084 91") == "NIR [NIR-1]"
    assert pseudo.texte("Appeler le +44 20 7946 0958") == "Appeler le [TEL-1]"


@pytest.mark.grille("C1")
def test_noms_fournis_par_le_client(tmp_path: Path) -> None:
    pseudo = Pseudonymiseur(tmp_path / FICHIER_TABLE, ["Bérénice Canarides", "Durand", " ", "x"])
    assert (
        pseudo.texte("Mme BÉRÉNICE CANARIDES et M. Durand ; Durandal reste.")
        == "Mme [NOM-1] et M. [NOM-2] ; Durandal reste."
    )
    assert pseudo.texte("bérénice canarides") == "[NOM-1]"


@pytest.mark.grille("C1")
def test_table_effacee_par_la_purge(projet: Path, tmp_path: Path) -> None:
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    source = tmp_path / "source.csv"
    source.write_text(
        "id,question,reference\nc1,Écrire à jeanne.canari@exemple-client.fr ?,Oui\n", encoding="utf-8"
    )
    assert (
        cli.invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "client"]).exit_code
        == 0
    )
    table = tmp_path / "missions" / "acme" / FICHIER_TABLE
    assert "jeanne.canari@exemple-client.fr" in table.read_text(encoding="utf-8")
    activer_mission(None)
    assert cli.invoke(app, ["mission", "purge", "acme", "--yes"]).exit_code == 0
    assert not table.exists() and not table.parent.exists()
    # Une nouvelle mission du même nom repart d'une table vide : rien n'est ressuscité depuis la mémoire.
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    autre = tmp_path / "autre.csv"
    autre.write_text("id,question,reference\nc1,Écrire à bob@exemple.org ?,Oui\n", encoding="utf-8")
    assert (
        cli.invoke(app, ["--mission", "acme", "dataset", "import", str(autre), "--name", "client"]).exit_code
        == 0
    )
    assert "jeanne.canari" not in table.read_text(encoding="utf-8")
