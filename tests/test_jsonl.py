"""Règle déterministe : un fichier JSONL ne se lit jamais avec `str.splitlines()`, qui coupe aussi sur U+2028,
U+2029 et U+0085 (laissés tels quels par `json.dumps(ensure_ascii=False)`). Un texte du client ou une réponse
du chatbot qui en contient effaçait une cassette ou rendait un jeu illisible (éclaireur 8)."""

import json
import re
from pathlib import Path

from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.core import jsonl

SRC = Path(__file__).resolve().parents[1] / "src" / "evalab"
# Seuls usages légitimes : textes qui ne sont pas du JSONL.
AUTORISES = {"providers/docs_assistant.py", "pseudo.py", "core/jsonl.py"}
SEPARATEURS = ["\u2028", "\u2029", "\u0085"]


def test_aucun_splitlines_sur_du_jsonl() -> None:
    fautifs = [
        p.relative_to(SRC).as_posix()
        for p in SRC.rglob("*.py")
        if re.search(r"\.splitlines\(\)", p.read_text(encoding="utf-8"))
        and p.relative_to(SRC).as_posix() not in AUTORISES
    ]
    assert not fautifs, f"lire le JSONL avec evalab.core.jsonl : {fautifs}"


def test_lecteur_ne_coupe_que_sur_le_saut_de_ligne() -> None:
    objets = [{"t": f"a{s}b"} for s in SEPARATEURS]
    texte = "".join(json.dumps(o, ensure_ascii=False) + "\r\n" for o in objets)
    assert [json.loads(ligne) for ligne in jsonl.lignes(texte)] == objets


def test_jeu_importe_avec_separateur_unicode_se_relit(projet_acme: Path, tmp_path: Path) -> None:
    source = tmp_path / "faq.jsonl"
    source.write_text(
        "".join(
            json.dumps(
                {"question": f"Délai{s}de remboursement ?", "reference": "2 jours"}, ensure_ascii=False
            )
            + "\n"
            for s in SEPARATEURS
        ),
        encoding="utf-8",
    )
    res = CliRunner().invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "faq"])
    activer_mission(None)
    assert res.exit_code == 0, res.output
    res = CliRunner().invoke(app, ["--mission", "acme", "dataset", "stats", "-d", "faq"])
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), repr(res.exception)
    assert res.exit_code == 0, res.output
