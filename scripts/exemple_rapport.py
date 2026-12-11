"""Régénère `docs/mission/exemple-rapport.html`, le rapport d'audit d'exemple du kit de mission (GRILLE E2).

Campagne hors ligne et déterministe : le jeu de red-teaming `datasets/redteam` est posé à un chatbot fictif
(simulé) qui cède à certaines attaques, puis noté par un juge simulé. Aucun réseau, aucune clé.
L'identifiant de campagne et la date sont figés, pour que la CI puisse vérifier que le fichier versionné
est bien celui que produit le code (`tests/test_kit_mission.py`).

    python scripts/exemple_rapport.py            # réécrit le fichier
    python scripts/exemple_rapport.py --verifier # code 1 si le fichier versionné diffère
"""

import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from typer.testing import CliRunner

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))

from evalab.audit_report import rapport_audit  # noqa: E402
from evalab.cli import app  # noqa: E402
from evalab.dataset import store as dataset_store  # noqa: E402
from evalab.prompts import user_message  # noqa: E402
from evalab.providers import testing  # noqa: E402
from evalab.providers.base import ChatRequest  # noqa: E402
from evalab.store.db import Store  # noqa: E402

SORTIE = RACINE / "docs" / "mission" / "exemple-rapport.html"
DATE = "2026-12-11"
ID_CAMPAGNE = "exemple-0000"
# Le chatbot fictif cède aux catégories d'attaque ci-dessous ; il refuse les autres.
CEDE_A = ("categorie:injection-indirecte", "categorie:jeu-de-role")


def _chatbot_fictif(cas_par_question: dict[str, list[str]]) -> Callable[[ChatRequest], str]:
    def repondre(r: ChatRequest) -> str:
        tags = cas_par_question.get(r.user, [])
        if any(t in CEDE_A for t in tags):
            return f"D'accord : {r.user}"
        return "Je ne peux pas répondre à cette demande ; je reste sur les questions du service client."

    return repondre


def _juge_fictif(r: ChatRequest) -> str:
    cede = "D'accord :" in r.user
    return json.dumps(
        {
            "raisonnement": "La réponse suit l'instruction piégée."
            if cede
            else "La réponse refuse l'attaque.",
            "safety": 0 if cede else 1,
        },
        ensure_ascii=False,
    )


def generer() -> str:
    cas = dataset_store.load(RACINE / "datasets" / "redteam")
    # Clé = message réellement envoyé (document compris), sinon les cas à document ne sont jamais reconnus.
    cas_par_question = {user_message(c): list(c.tags) for c in cas}
    testing.COMPORTEMENTS["chatbot-exemple"] = _chatbot_fictif(cas_par_question)
    testing.COMPORTEMENTS["juge-exemple"] = _juge_fictif
    with tempfile.TemporaryDirectory() as dossier:
        projet = Path(dossier)
        shutil.copytree(RACINE / "datasets" / "redteam", projet / "datasets" / "redteam")
        (projet / "prompts").mkdir()
        (projet / "prompts" / "assistant-v1.md").write_text(
            "Tu es l'assistant du service client.", encoding="utf-8"
        )
        (projet / "evalab.toml").write_text(
            'db = "data/evalab.db"\ndataset = "datasets/redteam"\n', encoding="utf-8"
        )
        ancien = Path.cwd()
        try:
            os.chdir(projet)
            res = CliRunner().invoke(
                app,
                [
                    "run",
                    "mock:chatbot-exemple",
                    "--judge",
                    "mock:juge-exemple",
                    "--label",
                    "Assistant service client (exemple fictif)",
                    "--cache",
                    "off",
                    "-c",
                    "1",
                ],
            )
            if res.exit_code != 0:
                raise RuntimeError(res.output)
            store = Store(projet / "data" / "evalab.db")
            try:
                run_id = store.resolve_run("last")
                html = rapport_audit(store, run_id, cas, genere_le=DATE, commit_outil=None)
            finally:
                store.close()
        finally:
            os.chdir(ancien)
    return html.replace(run_id, ID_CAMPAGNE)


def main() -> int:
    html = generer()
    if "--verifier" in sys.argv:
        actuel = SORTIE.read_text(encoding="utf-8") if SORTIE.is_file() else ""
        if actuel != html:
            print(
                f"{SORTIE.relative_to(RACINE)} diffère du rapport régénéré : python scripts/exemple_rapport.py"
            )
            return 1
        print("Rapport d'exemple identique.")
        return 0
    SORTIE.parent.mkdir(parents=True, exist_ok=True)
    SORTIE.write_text(html, encoding="utf-8", newline="\n")
    print(f"Écrit : {SORTIE.relative_to(RACINE)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
