"""Effets de bord du quatorzième tour, trouvés par la relecture neuve du diff et gelés : purge --run d'un
préfixe ambigu n'efface rien ; accents ignorés seulement en capitales, même jeton ; tiret de plage gardé ;
chaque --suite doit exister."""

import sqlite3
from pathlib import Path

import pytest
from aide_mission import importe
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.pseudo import Pseudonymiseur


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace : {res.exception!r}"
    return res.exit_code, res.output


def test_purge_run_prefixe_ambigu_n_efface_pas_les_rapports(projet_acme: Path, tmp_path: Path) -> None:
    """Deux campagnes du jour, préfixe ambigu (la date) : avant, « préfixe ambigu », code 2. Désormais le
    préfixe est cherché comme sous-chaîne dans les rapports : tout rapport qui contient la date est effacé."""
    importe(tmp_path, "client", [{"id": "c1", "suite": "s", "question": "Q ?", "reference": "R"}])
    for _ in range(2):
        assert _invoque("--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge")[
            0
        ] in (
            0,
            1,
        )
    mission = tmp_path / "missions" / "acme"
    with sqlite3.connect(mission / "evalab.db") as c:
        ids = [r[0] for r in c.execute("SELECT id FROM runs ORDER BY created_at")]
    assert len(ids) == 2
    for i, rid in enumerate(ids):
        assert _invoque("--mission", "acme", "audit-report", rid, "--out", f"r{i}.html")[0] == 0
    prefixe = ids[0][:8]  # AAAAMMJJ, commun aux deux campagnes
    code, sortie = _invoque("--mission", "acme", "purge", "--run", prefixe)
    assert code == 2, sortie
    assert (mission / "rapports" / "r0.html").exists() and (mission / "rapports" / "r1.html").exists()


def test_meme_nom_avec_ou_sans_accent_meme_jeton(tmp_path: Path) -> None:
    """C1 : « même valeur → même jeton ». Le motif ignore désormais les accents, mais la clé du jeton les garde :
    la même personne reçoit deux jetons, et la réponse « HELENE LEFEVRE » ne vaut plus la référence."""
    pseudo = Pseudonymiseur(tmp_path / "t.json", ["Hélène Lefèvre"])
    a = pseudo.texte("Hélène Lefèvre")
    b = pseudo.texte("HELENE LEFEVRE")
    assert a == b


@pytest.mark.parametrize(
    "nom, texte, mot",
    [
        ("Aimé", "Je n'aime pas attendre.", "aime"),
        ("Marie", "Il est marié depuis deux ans.", "marié"),
        ("Côte", "La cote de ce produit monte.", "cote"),
    ],
)
def test_nom_accentue_ne_masque_pas_un_mot_ordinaire(tmp_path: Path, nom: str, texte: str, mot: str) -> None:
    """Un nom de noms.txt masque désormais aussi le mot ordinaire qui ne s'en distingue que par l'accent."""
    pseudo = Pseudonymiseur(tmp_path / "t.json", [nom])
    assert mot in pseudo.texte(texte)


@pytest.mark.parametrize(
    "texte, garde",
    [
        ("Budget estimé : 2 200 000–4 000 000 €.", "2 200 000–4 000 000"),
        ("Période du 05.01.2024–12.01.2024.", "05.01.2024–12"),
    ],
)
def test_tiret_demi_cadratin_d_une_plage_n_est_pas_un_separateur(
    tmp_path: Path, texte: str, garde: str
) -> None:
    """U+2013 est le tiret des plages (« 2019–2024 ») : entré dans SEP, il soude deux nombres en un faux
    numéro de carte (Luhn) ou de téléphone."""
    pseudo = Pseudonymiseur(tmp_path / "t.json")
    assert garde in pseudo.texte(texte)


def test_suite_inconnue_parmi_plusieurs_refusee(projet_acme: Path) -> None:
    """`--suite factual --suite fatcual` : la faute de frappe est ignorée sans un mot (seule une liste
    entièrement inconnue est refusée)."""
    code, sortie = _invoque(
        "run", "mock:echo", "--prompt", "assistant-v1", "--suite", "factual", "--suite", "fatcual"
    )
    assert code == 2, sortie
