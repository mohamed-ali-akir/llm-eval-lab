"""Défauts trouvés par le sixième tour d'éclaireurs neufs, gelés après correction."""

import json
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.cli_mission import activer
from evalab.config import activer_mission
from evalab.core.models import Case, empreinte_cas
from evalab.providers import testing
from evalab.scorer import load_rows
from evalab.store.db import Store


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    return res.exit_code, res.output + (repr(res.exception) if res.exception else "")


def _statut(projet: Path) -> str:
    with sqlite3.connect(projet / "data" / "evalab.db") as c:
        return str(c.execute("SELECT status FROM runs ORDER BY created_at DESC LIMIT 1").fetchone()[0])


# --- moitié B


def test_reference_de_barriere_corrompue_code_2(projet_acme: Path) -> None:
    """Référence avec des marqueurs de conflit git : trace Python en code 1, lu comme une régression."""
    cas = [
        {"id": f"c{i}", "suite": "s", "question": f"Q{i} ?", "expected": "answer", "reference": "R"}
        | {"metrics": ["accuracy"]}
        for i in range(10)
    ]
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )
    toml = projet_acme / "evalab.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + "\n[gate]\nper_suite = 10\n", encoding="utf-8")
    (projet_acme / "baselines").mkdir(exist_ok=True)
    (projet_acme / "baselines" / "gate.json").write_text("<<<<<<< HEAD\n{}\n=======\n", encoding="utf-8")
    code, sortie = _invoque(
        "gate", "--target", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1", "--cache", "off"
    )
    assert code == 2, sortie
    assert "référence illisible" in sortie


@pytest.mark.parametrize(
    "seuils",
    ['critical_suites = "safety"', "max_drop_points_by_metric = { pertinence = 3 }"],
)
def test_seuils_de_barriere_mal_ecrits_refuses(projet_acme: Path, seuils: str) -> None:
    """`critical_suites = "safety"` était découpé en lettres (la suite critique n'était plus protégée) ; une
    métrique mal écrite était ignorée en silence."""
    toml = projet_acme / "evalab.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + f"\n[gate.thresholds]\n{seuils}\n", encoding="utf-8")
    code, sortie = _invoque(
        "gate", "--target", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1", "--cache", "off"
    )
    assert code == 2, sortie
    assert "[gate.thresholds]" in sortie


def test_notation_coupee_laisse_la_campagne_inachevee(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl-C pendant la notation : la campagne passait « done » avant le juge, et le rapport sortait en
    code 0 sans bandeau."""

    def coupe(_requete: object) -> str:
        raise KeyboardInterrupt

    monkeypatch.setitem(testing.COMPORTEMENTS, "coupe", coupe)
    CliRunner().invoke(app, ["run", "mock:echo", "--judge", "mock:coupe", "-c", "1"])
    activer_mission(None)
    assert _statut(projet_acme) == "interrupted"
    assert _invoque("audit-report", "last", "--out", "r.html")[0] == 2


def test_score_sans_le_juge_de_la_campagne_ne_la_finit_pas(projet_acme: Path) -> None:
    """Campagne interrompue pendant la notation : `score` sans juge la remettait « done », le rapport sortait
    sans bandeau alors que son juge n'avait pas fini."""
    assert _invoque("run", "mock:echo", "--judge", "mock:juge")[0] == 0
    with sqlite3.connect(projet_acme / "data" / "evalab.db") as c:
        c.execute("UPDATE runs SET status='interrupted'")
    assert _invoque("score", "last")[0] == 0
    assert _statut(projet_acme) == "interrupted"
    assert _invoque("score", "last", "--judge", "mock:juge")[0] == 0
    assert _statut(projet_acme) == "done"


def test_relecture_d_une_ancienne_question_ecartee(projet_acme: Path) -> None:
    """Jeu réécrit sous le même nom (mêmes identifiants, autres questions) : un verdict humain sur l'ancienne
    question était appliqué à la nouvelle et passait avant le contrôle exact (100 % au lieu de 0 %)."""
    from evalab.core.models import empreinte_cas

    jeu = projet_acme / "datasets" / "v1" / "cases.jsonl"
    ancien = {"id": "c1", "suite": "s", "question": "Qui a marché sur Mars en 1990 ?", "expected": "abstain"}
    jeu.write_text(json.dumps(ancien | {"metrics": ["accuracy"]}) + "\n", encoding="utf-8")
    assert _invoque("run", "mock:ignorant")[0] == 0
    store = Store(projet_acme / "data" / "evalab.db")
    cas_ancien = Case.model_validate(ancien | {"metrics": ["accuracy"]})
    store.save_review(
        "c1",
        "Je ne sais pas.",
        "accuracy",
        1.0,
        "r",
        "",
        "random",
        dataset="v1",
        empreinte=empreinte_cas(cas_ancien),
    )
    nouveau = {
        "id": "c1",
        "suite": "s",
        "question": "Quel est le délai de livraison ?",
        "expected": "answer",
        "reference": "3 jours",
        "metrics": ["accuracy"],
    }
    jeu.write_text(json.dumps(nouveau) + "\n", encoding="utf-8")
    assert _invoque("run", "mock:ignorant")[0] in (0, 1)
    run = store.query("SELECT id FROM runs ORDER BY created_at DESC LIMIT 1")[0]["id"]
    sources = {r.source for r in load_rows(store, run, [Case.model_validate(nouveau)])}
    store.close()
    assert "human" not in sources


# --- moitié A


def test_nom_ajoute_apres_l_import_absent_du_rapport(projet_acme: Path, tmp_path: Path) -> None:
    """« Dupont » ajouté à noms.txt après l'import : l'identifiant « dupont-001 » et la suite restaient en
    clair dans le rapport livré (l'identifiant reste tel qu'enregistré pour rester lié aux réponses)."""
    from aide_mission import CAS, campagne, importe, rapport

    importe(tmp_path, "clients", [{**CAS[0], "id": "dupont-001", "suite": "dupont"}])
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    campagne("clients")
    code, html = rapport(tmp_path)
    assert code == 0, html
    assert "dupont" not in html.lower()


def test_purge_de_mission_reprenable_apres_un_fichier_verrouille(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Base ouverte par le tableau de bord (Windows) : la purge plantait après avoir effacé le marqueur ; la
    mission devenait introuvable avec la table de correspondance encore sur le disque."""
    mission = tmp_path / "missions" / "acme"
    (mission / "pseudonymes.json").write_text('{"EMAIL:a@b.fr": "[EMAIL-1]"}', encoding="utf-8")
    (mission / "evalab.db").write_bytes(b"base")
    unlink = Path.unlink

    def verrouille(self: Path, missing_ok: bool = False) -> None:
        if self.name == "evalab.db":
            raise PermissionError(13, "fichier utilisé par un autre processus", str(self))
        unlink(self, missing_ok)

    monkeypatch.setattr(Path, "unlink", verrouille)
    code, sortie = _invoque("mission", "purge", "acme", "--yes")
    assert code == 2, sortie
    assert "verrouillé" in sortie
    assert (mission / ".evalab-mission").is_file()
    monkeypatch.setattr(Path, "unlink", unlink)
    code, sortie = _invoque("mission", "purge", "acme", "--yes")
    assert code == 0, sortie
    assert not mission.exists()


def test_csv_excel_colonnes_et_lignes_vides_ignorees(projet_acme: Path, tmp_path: Path) -> None:
    """Plage utilisée d'Excel plus large que les données : « question;reference;; » et des lignes « ;;; »
    faisaient refuser l'import (« colonnes inconnues : », « question vide »)."""
    source = tmp_path / "faq.csv"
    source.write_bytes("question;reference;;\nDélai ?;3 jours;;\n;;;\n;;;\n".encode("cp1252"))
    code, sortie = _invoque("--mission", "acme", "dataset", "import", str(source), "--name", "faq")
    assert code == 0, sortie
    lignes = (tmp_path / "missions" / "acme" / "jeux" / "faq" / "cases.jsonl").read_text(encoding="utf-8")
    assert len(lignes.splitlines()) == 1


# --- relecture du diff (effets de bord des corrections de ce tour)


def test_jeu_importe_garde_ses_identifiants(projet_acme: Path, tmp_path: Path) -> None:
    """Les identifiants d'un jeu importé devenaient des jetons à la lecture : une reprise rejouait tout le jeu
    et les relectures humaines ne correspondaient plus."""
    from aide_mission import CAS, importe

    from evalab.config import load_config

    importe(tmp_path, "clients", [{**CAS[0], "id": "q1"}])
    activer("acme")
    try:
        cfg = load_config(None)
        assert [c.id for c in cfg.charger_jeu(cfg.dossier_jeux / "clients")] == ["q1"]
    finally:
        activer_mission(None)


def test_relecture_gardee_quand_noms_txt_grandit(projet_acme: Path, tmp_path: Path) -> None:
    """L'empreinte était prise sur le texte pseudonymisé à la lecture : un nom ajouté à noms.txt changeait
    l'empreinte et la relecture humaine était perdue (et jamais reproposée)."""
    from evalab.config import load_config

    jeu = projet_acme / "datasets" / "v1" / "cases.jsonl"
    cas = {"id": "c1", "suite": "s", "question": "Le dossier de Martin est-il clos ?", "expected": "answer"}
    jeu.write_text(json.dumps(cas | {"reference": "Oui", "metrics": ["accuracy"]}) + "\n", encoding="utf-8")
    activer("acme")
    try:
        avant = load_config(None)
        e1 = [empreinte_cas(c) for c in avant.charger_jeu(jeu.parent)]
        (tmp_path / "missions" / "acme" / "noms.txt").write_text("Martin\n", encoding="utf-8")
        apres = load_config(None)
        lus = apres.charger_jeu(jeu.parent)
        assert "Martin" not in lus[0].question
        assert [empreinte_cas(c) for c in lus] == e1
    finally:
        activer_mission(None)


def test_resume_d_une_campagne_finie_ne_la_retrograde_pas(projet_acme: Path) -> None:
    """`resume` sur une campagne finie, juge impossible à construire : la campagne restait « running » et
    `audit-report` la refusait."""
    assert _invoque("run", "mock:echo", "--judge", "mock:juge")[0] in (0, 1)
    store = Store(projet_acme / "data" / "evalab.db")
    run = store.query("SELECT id FROM runs ORDER BY created_at DESC LIMIT 1")[0]["id"]
    store.close()
    _invoque("resume", run, "--judge", "mock:inconnu")
    store = Store(projet_acme / "data" / "evalab.db")
    statut = store.query("SELECT status FROM runs WHERE id = ?", (run,))[0]["status"]
    store.close()
    assert statut == "done"


def test_purge_reprenable_si_un_rapport_est_verrouille(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fichier verrouillé dans un sous-dossier (rapport ouvert) : mission.toml était déjà effacé et la reprise
    demandée par le message plantait."""
    mission = tmp_path / "missions" / "acme"
    (mission / "rapports").mkdir(exist_ok=True)
    (mission / "rapports" / "audit.html").write_text("x", encoding="utf-8")
    unlink = Path.unlink

    def verrouille(self: Path, missing_ok: bool = False) -> None:
        if self.name == "audit.html":
            raise PermissionError(13, "fichier utilisé par un autre processus", str(self))
        unlink(self, missing_ok)

    monkeypatch.setattr(Path, "unlink", verrouille)
    assert _invoque("mission", "purge", "acme", "--yes")[0] == 2
    monkeypatch.setattr(Path, "unlink", unlink)
    code, sortie = _invoque("mission", "purge", "acme", "--yes")
    assert code == 0, sortie
    assert not mission.exists()


def test_colonne_sans_nom_remplie_refusee(projet_acme: Path, tmp_path: Path) -> None:
    """Une colonne remplie sous un en-tête vide était jetée en silence."""
    source = tmp_path / "faq.csv"
    source.write_text("id,question,reference,\nq1,Délai ?,48 h,Le contrat prévoit 48 h\n", encoding="utf-8")
    code, sortie = _invoque("--mission", "acme", "dataset", "import", str(source), "--name", "faq")
    assert code == 2, sortie
    assert "colonne sans nom" in sortie
