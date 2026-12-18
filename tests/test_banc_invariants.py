"""Banc d'invariants de bout en bout (tour 17) : trois tours de suite, les éclaireurs ont trouvé une donnée du
client en clair par un chemin nouveau (restore, import de relectures, identifiant, exemple du juge). Plutôt
qu'un test par chemin, ce banc tire au hasard des suites de commandes d'une mission (graine fixe, donc
reproductible) et vérifie après chaque commande :

- aucune donnée personnelle du corpus canari (sous sa forme écrite ou compactée) dans un fichier de la mission
  (hors table de correspondance, ses dates, noms.txt et la clé), ni dans une cellule d'une base SQLite ;
- ni dans la sortie de la commande, ni dans une réponse de l'API ;
- aucune trace Python (exception autre qu'une sortie de commande) ;
- rien d'écrit dans le projet (le dépôt).

Une commande nouvelle de la mission s'ajoute à ACTIONS."""

import json
import random
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.cli_mission import activer
from evalab.config import activer_mission, load_config
from evalab.mission import texte_sqlite
from evalab.providers import testing
from evalab.pseudo import FICHIER_CLE, FICHIER_DATES, FICHIER_NOMS, FICHIER_TABLE

NL = chr(10)
RACINE = Path(__file__).resolve().parent.parent

NOM = "Bérénice Canarides"
CANARIS = {
    "email": "jeanne.canari@exemple-client.fr",
    "tel": "06 12 34 56 78",
    "intl": "+44 20 7946 0958",
    "iban": "FR76 3000 6000 0112 3456 7890 189",
    "nir": "1 85 05 78 006 084 91",
    "nir sans clé": "2 91 11 75 123 456",
    "carte": "4111 1111 1111 1111",
    "nom": NOM,
}
PRIVES = {FICHIER_TABLE, FICHIER_DATES, FICHIER_NOMS, FICHIER_CLE}
# Nom présent dans les données dès l'import, ajouté à noms.txt plus tard (action _nom_tardif) : à partir de là,
# aucune sortie (console, API) ne doit le montrer ; les fichiers écrits avant son ajout le gardent.
NOM_TARDIF = "Odilon Merlecanari"


def _formes() -> set[str]:
    formes: set[str] = set()
    for nature, valeur in CANARIS.items():
        compacte = valeur.replace(" ", "")
        formes |= {valeur.casefold(), compacte.casefold()}
        if nature.startswith("nir"):
            formes.add(compacte[:13])
    return formes


FORMES = _formes()


def _fuites(texte: str) -> list[str]:
    plie = texte.casefold()
    return sorted(f for f in FORMES if f in plie)


def _instantane(dossier: Path) -> dict[str, tuple[float, int]]:
    return {
        p.relative_to(dossier).as_posix(): (p.stat().st_mtime, p.stat().st_size)
        for p in dossier.rglob("*")
        if p.is_file()
    }


class Mission:
    def __init__(self, projet: Path, dossier: Path, graine: int) -> None:
        self.projet = projet
        self.dossier = dossier
        self.hasard = random.Random(graine)
        self.sorties: list[tuple[str, str]] = []
        self.jeux = 0
        self.tardif = False

    def cli(self, *args: str) -> int:
        res = CliRunner().invoke(app, ["--mission", "acme", *args])
        activer_mission(None)
        if res.exception is not None and not isinstance(res.exception, SystemExit):
            raise AssertionError(f"trace Python sur {args} : {res.exception!r}\n{res.output[-500:]}")
        self.sorties.append((" ".join(args), res.output))
        return res.exit_code

    def api(self, methode: str, chemin: str, corps: dict[str, object] | None = None) -> None:
        from evalab.api.app import create_app

        activer("acme")
        try:
            client = TestClient(create_app(load_config(None)), base_url="http://localhost")
            reponse = client.request(methode, chemin, json=corps)
        finally:
            activer_mission(None)
        assert reponse.status_code < 500, f"{methode} {chemin} : {reponse.status_code} {reponse.text[:300]}"
        self.sorties.append((f"{methode} {chemin}", reponse.text))


def _cas(i: int) -> dict[str, object]:
    valeurs = list(CANARIS.values())
    v = valeurs[i % len(valeurs)]
    return {
        "id": f"canarides-{i:02d}",
        "suite": "canarides",
        "tags": [f"dossier {v}"],
        "question": f"Le dossier de {v} est-il ouvert ? Contact {CANARIS['email']}.",
        "reference": f"Oui, pour {v}",
        "context": f"Fiche client : {v} ; {NOM} ; conseiller {NOM_TARDIF}",
        "metrics": ["accuracy", "relevance"],
    }


def _importer(m: Mission) -> None:
    m.jeux += 1
    source = m.projet.parent / f"source-{m.jeux}.jsonl"
    source.write_text(
        "".join(json.dumps(_cas(i), ensure_ascii=False) + "\n" for i in range(10)), encoding="utf-8"
    )
    assert m.cli("dataset", "import", str(source), "--name", f"jeu{m.jeux}", "--force") == 0


def _campagne(m: Mission) -> None:
    jeu = f"jeu{max(m.jeux, 1)}"
    m.cli(
        "run",
        "mock:fuite",
        "-d",
        jeu,
        "--judge",
        "mock:severe",
        "--cache",
        "record",
        "--label",
        f"{NOM_TARDIF} {jeu}",
    )


def _noter(m: Mission) -> None:
    m.cli("score", "last", "--judge", "mock:severe", "--fewshot", "2")


def _relectures(m: Mission) -> None:
    m.cli("labels", "export")
    exports = m.dossier / "exports" / "reviews.jsonl"
    exports.parent.mkdir(parents=True, exist_ok=True)
    ligne = {
        "case_id": "canarides-01",
        "response": f"Réponse pour {CANARIS['tel']}",
        "metric": "accuracy",
        "value": 0,
        "reviewer": NOM,
        "note": f"Rappeler {CANARIS['email']} au {CANARIS['intl']}",
        "dataset": f"jeu{max(m.jeux, 1)}",
    }
    with exports.open("a", encoding="utf-8") as f:
        f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    m.cli("labels", "import")
    m.cli("labels", "export")  # réécrit depuis la base : ce que l import y a mis, pseudonymisé ou non


def _sauvegarde(m: Mission) -> None:
    if m.cli("backup", "b.db") == 0:
        m.cli("restore", "b.db", "--force")


def _rapports(m: Mission) -> None:
    m.cli("audit-report", "last", "--out", "r.html")
    m.cli("report", "last")
    m.cli("runs")


def _reprise(m: Mission) -> None:
    m.cli("resume", "last")


def _api(m: Mission) -> None:
    m.api("GET", "/api/runs")
    for suffixe in ("", "/cases", "/traces", "/review-queue"):
        m.api("GET", f"/api/runs/last{suffixe}")
    m.api("GET", "/api/reviews")
    # Relecture d'une vraie réponse, telle que le tableau de bord l'affiche, avec un relecteur et un
    # commentaire en clair : l'API doit les pseudonymiser.
    from evalab.api.app import create_app

    activer("acme")
    try:
        client = TestClient(create_app(load_config(None)), base_url="http://localhost")
        cas = client.get("/api/runs/last/cases").json()
    finally:
        activer_mission(None)
    if cas:
        m.api(
            "POST",
            "/api/reviews",
            {
                "case_id": cas[0]["case_id"],
                "response": cas[0]["response"],
                "metric": "accuracy",
                "value": 1,
                "reviewer": NOM,
                "note": f"vu avec {CANARIS['carte']} ; {CANARIS['tel']}",
                "sampling": "random",
                "run": "last",  # comme le tableau de bord, qui envoie la campagne relue
            },
        )
        assert m.sorties[-1][1] == '{"status":"ok"}', m.sorties[-1][1]


def _purge_relectures(m: Mission) -> None:
    assert m.cli("purge", "--reviews", "--vacuum") == 0


# Tour 19 : chemins de commande hors des campagnes simples (barrière, répétitions, plafond, comparaison,
# étalonnage), où les trois derniers tours ont trouvé leurs défauts.
def _barriere(m: Mission) -> None:
    porte = ["gate", "--target", "mock:fuite", "--judge", "mock:severe", "--prompt", "assistant-v1"]
    porte += ["--suite", f"jeu{max(m.jeux, 1)}", "--cache", "off", "--reference", "Canarides"]
    m.cli(*porte, "--update-baseline")
    m.cli(*porte, "--rapport", "avant-apres-canarides.md")


def _repetitions(m: Mission) -> None:
    m.cli("run", "mock:fuite", "-d", f"jeu{max(m.jeux, 1)}", "--judge", "mock:severe", "--repeat", "2")


def _plafond(m: Mission) -> None:
    m.cli("run", "mock:fuite", "-d", f"jeu{max(m.jeux, 1)}", "--judge", "mock:severe", "--max-cost", "0")


def _comparer(m: Mission) -> None:
    m.cli("runs")
    ids = [
        ligne.split()[0] for ligne in m.sorties[-1][1].splitlines() if ligne.strip() and " : " not in ligne
    ]
    if len(ids) >= 2:
        m.cli("compare", ids[1], ids[0], "--force")


def _import_refuse(m: Mission) -> None:
    """Fichier refusé (identifiant en double, métrique inconnue) : le message cite la ligne fautive."""
    source = m.projet.parent / "refuse.jsonl"
    cas = _cas(0) | {"id": CANARIS["email"]}
    lignes = [cas, cas, _cas(1) | {"metrics": [CANARIS["iban"]]}]
    source.write_text("".join(json.dumps(c, ensure_ascii=False) + NL for c in lignes), encoding="utf-8")
    assert m.cli("dataset", "import", str(source), "--name", "refuse") == 2


def _nom_tardif(m: Mission) -> None:
    with (m.dossier / FICHIER_NOMS).open("a", encoding="utf-8") as f:
        f.write(NOM_TARDIF + NL)
    m.tardif = True
    rapport = m.dossier / "rapports" / "r.html"
    rapport.unlink(missing_ok=True)  # seul compte un rapport écrit après l'ajout du nom
    _rapports(m)
    if rapport.is_file():
        m.sorties.append(
            ("audit-report (fichier écrit après l'ajout du nom)", rapport.read_text(encoding="utf-8"))
        )


def _etalonner(m: Mission) -> None:
    m.cli("calibrate", "last", "--judge", "mock:severe", "--cache", "off")


ACTIONS: list[Callable[[Mission], None]] = [
    _importer,
    _campagne,
    _noter,
    _relectures,
    _sauvegarde,
    _rapports,
    _reprise,
    _api,
    _purge_relectures,
    _barriere,
    _repetitions,
    _plafond,
    _comparer,
    _etalonner,
    _import_refuse,
    _nom_tardif,
]


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    projet = tmp_path / "projet"
    projet.mkdir()
    shutil.copytree(RACINE / "prompts", projet / "prompts")
    shutil.copytree(RACINE / "datasets", projet / "datasets")
    shutil.copy(RACINE / "evalab.toml", projet / "evalab.toml")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    monkeypatch.delenv("EVALAB_API_TOKEN", raising=False)
    # Le chatbot du client recopie les vraies valeurs ; le juge sévère fait citer chaque cas au rapport.
    fuite = " ; ".join(CANARIS.values())
    monkeypatch.setitem(testing.COMPORTEMENTS, "fuite", lambda r: f"{r.user} Contact : {fuite}")
    monkeypatch.setitem(
        testing.COMPORTEMENTS,
        "severe",
        lambda r: '{"raisonnement": "non", "accuracy": 0, "relevance": 0}',
    )
    yield projet
    activer_mission(None)


@pytest.mark.grille("C1")
@pytest.mark.parametrize("graine", range(12))
def test_aucune_donnee_en_clair_apres_une_suite_de_commandes(
    projet: Path, tmp_path: Path, graine: int
) -> None:
    dossier = tmp_path / "missions" / "acme"
    assert CliRunner().invoke(app, ["mission", "init", "acme"]).exit_code == 0
    (dossier / FICHIER_NOMS).write_text(f"{NOM}\n", encoding="utf-8")
    m = Mission(projet, dossier, graine)
    avant = _instantane(projet)
    _importer(m)
    _campagne(m)
    suite = m.hasard.sample(ACTIONS, len(ACTIONS))  # chaque action, dans un ordre tiré au hasard
    for etape, action in enumerate([_importer, _campagne, *suite]):
        if etape >= 2:
            action(m)
        for commande, sortie in m.sorties:
            assert not _fuites(sortie), (
                f"graine {graine}, après {action.__name__} : « {commande} » : {_fuites(sortie)}"
            )
            assert not (m.tardif and NOM_TARDIF.casefold() in sortie.casefold()), (
                f"graine {graine}, après {action.__name__} : « {commande} » montre le nom ajouté à noms.txt"
            )
        m.sorties.clear()
        for fichier in dossier.rglob("*"):
            if not fichier.is_file() or fichier.name in PRIVES or fichier.name.startswith(".pseudonymes-"):
                continue
            contenu = fichier.read_bytes() + texte_sqlite(fichier)
            trouve = _fuites(contenu.decode("utf-8", errors="replace"))
            assert not trouve, (
                f"graine {graine}, après {action.__name__} : {fichier.relative_to(dossier)} : {trouve}"
            )
    assert _instantane(projet) == avant, f"graine {graine} : le projet (dépôt) a été modifié"


@pytest.mark.grille("C1")
@pytest.mark.parametrize(
    ("texte", "attendu"),
    [
        ("réf. 123 456 4111 1111 1111 1111", "réf. 123 456 [CARTE-1]"),
        ("dossier 12 3782 822463 10005", "dossier 12 [CARTE-1]"),
        ("12 34 56 78 90 12 34 56 78 90 12", "12 34 56 78 90 12 34 56 78 90 12"),
    ],
)
def test_carte_apres_d_autres_chiffres(tmp_path: Path, texte: str, attendu: str) -> None:
    from evalab.pseudo import Pseudonymiseur

    assert Pseudonymiseur(tmp_path / FICHIER_TABLE).texte(texte) == attendu
