"""Effets de bord du diff boucle/banc-invariants (relecture à contexte neuf)."""

import json
import os
import re
import stat
import time
from pathlib import Path

from aide_mission import CAS, campagne, importe
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.cli_mission import activer
from evalab.config import activer_mission, load_config
from evalab.pseudo import pour_mission


def _cli(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), repr(res.exception)
    return res.exit_code, res.output


def test_restore_accepte_une_base_legitime_dont_un_jeton_id_ressemble_a_un_telephone(
    projet_acme: Path, tmp_path: Path
) -> None:
    """Jeu du projet lu en mission : identifiants en jetons [ID-<10 hex>]. Un jeton fait de chiffres
    « 0612345678 » est pris pour un téléphone par contient_donnee : la sauvegarde de la mission est refusée."""
    pseudo = pour_mission(tmp_path / "missions" / "acme")
    cid = next(
        f"v1-{i}"
        for i in range(500_000)
        if re.fullmatch(r"\[ID-0[1-9]\d{8}\]", pseudo.identifiant(f"v1-{i}"))
    )
    jeu = projet_acme / "datasets" / "v1"
    cas = {"id": cid, "suite": "s", "question": "Q ?", "reference": "R", "expected": "answer"}
    (jeu / "cases.jsonl").write_text(json.dumps(cas | {"metrics": ["accuracy"]}) + "\n", encoding="utf-8")
    code, sortie = _cli("--mission", "acme", "run", "mock:echo", "-d", str(jeu), "--judge", "mock:juge")
    assert code == 0, sortie
    assert _cli("--mission", "acme", "backup", "b.db")[0] == 0
    code, sortie = _cli("--mission", "acme", "restore", "b.db", "--force")
    assert code == 0, sortie


def test_restore_par_son_nom_apres_ajout_du_nom_a_noms_txt(projet_acme: Path, tmp_path: Path) -> None:
    """Sauvegarde « dupont.db » écrite avant l'ajout de Dupont à noms.txt : « restore dupont.db » la retrouvait."""
    importe(tmp_path, "client", CAS)
    campagne("client")
    assert _cli("--mission", "acme", "backup", "dupont.db")[0] == 0
    assert (tmp_path / "missions" / "acme" / "sauvegardes" / "dupont.db").is_file()
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    code, sortie = _cli("--mission", "acme", "restore", "dupont.db", "--force")
    assert code == 0, sortie


def _lien_dossier(lien: Path, cible: Path) -> None:
    try:
        os.symlink(cible, lien, target_is_directory=True)
    except OSError:
        import _winapi  # Windows sans droit de lien symbolique : jonction

        _winapi.CreateJunction(str(cible), str(lien))


def test_echeance_ne_touche_pas_un_fichier_hors_mission_par_un_lien(
    projet_acme: Path, tmp_path: Path
) -> None:
    """Lien (ou jonction) rangé dans la mission vers un dossier extérieur : _rendre_inscriptibles suit le lien
    et retire la lecture seule d'un fichier qui n'appartient pas à la mission."""
    dehors = tmp_path / "dehors"
    dehors.mkdir()
    protege = dehors / "contrat-signe.pdf"
    protege.write_text("x", encoding="utf-8")
    protege.chmod(stat.S_IREAD)
    rapports = tmp_path / "missions" / "acme" / "rapports"
    rapports.mkdir(parents=True, exist_ok=True)
    _lien_dossier(rapports / "partage", dehors)
    assert _cli("--mission", "acme", "runs")[0] == 0
    try:
        assert not os.access(protege, os.W_OK), "lecture seule retirée hors de la mission"
    finally:
        protege.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_tableau_de_bord_ne_sert_plus_un_jeu_echu(projet_acme: Path, tmp_path: Path) -> None:
    """Le tableau de bord applique l'échéance (le fichier du jeu part), mais sert encore ses questions depuis
    son cache mémoire ; la CLI, elle, ne trouve plus le jeu."""
    from evalab.api.app import create_app

    importe(tmp_path, "client", CAS)
    campagne("client")
    activer("acme")
    try:
        client = TestClient(create_app(load_config(None)), base_url="http://localhost")
        rid = client.get("/api/runs").json()[0]["id"]
        assert "remboursement" in client.get(f"/api/runs/{rid}/cases").text
        jeu = tmp_path / "missions" / "acme" / "jeux" / "client"
        il_y_a = time.time() - 400 * 86400
        for f in jeu.rglob("*"):
            os.utime(f, (il_y_a, il_y_a))
        reponse = client.get(f"/api/runs/{rid}/cases")
        assert not any(f.is_file() for f in jeu.rglob("*")), "précondition : le jeu échu est effacé"
        assert "remboursement" not in reponse.text, "questions d'un jeu échu encore servies"
    finally:
        activer_mission(None)


def test_restore_refuse_une_carte_apres_d_autres_chiffres(projet_acme: Path, tmp_path: Path) -> None:
    """La pseudonymisation masque désormais « réf. 123 456 4111 1111 1111 1111 », mais le contrôle de restore
    (contient_donnee) n'utilise pas la fenêtre : une base remplie hors mission avec cette carte passe."""
    jeu = projet_acme / "datasets" / "carte"
    jeu.mkdir()
    cas = {"id": "c1", "suite": "s", "question": "Ma réf. 123 456 4111 1111 1111 1111", "reference": "R"}
    (jeu / "cases.jsonl").write_text(
        json.dumps(cas | {"expected": "answer", "metrics": ["accuracy"]}) + "\n", encoding="utf-8"
    )
    assert _cli("run", "mock:echo", "-d", str(jeu), "--judge", "mock:juge")[0] == 0
    hors = tmp_path / "hors.db"
    assert _cli("backup", str(hors))[0] == 0
    code, sortie = _cli("--mission", "acme", "restore", str(hors), "--force")
    assert code == 2, sortie


def test_purge_de_mission_n_efface_pas_un_fichier_hors_mission_par_un_lien(
    projet_acme: Path, tmp_path: Path
) -> None:
    """mission purge : un lien de la mission vers un dossier extérieur ne doit pas faire effacer ce dossier."""
    dehors = tmp_path / "dehors"
    dehors.mkdir()
    garde = dehors / "contrat-signe.pdf"
    garde.write_text("x", encoding="utf-8")
    garde.chmod(stat.S_IREAD)
    rapports = tmp_path / "missions" / "acme" / "rapports"
    rapports.mkdir(parents=True, exist_ok=True)
    _lien_dossier(rapports / "partage", dehors)
    _cli("mission", "purge", "acme", "--yes")
    assert garde.exists(), "fichier hors mission effacé par la purge"
