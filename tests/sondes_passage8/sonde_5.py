"""Sonde 5 : la version française du juge ne suit pas toutes ses consignes.

core/judge.py : « La version suit les textes de la grille et des consignes : toute retouche de ces textes
change l'identifiant du juge, donc les notes de deux grilles différentes ne se mélangent jamais. »
GRILLE B5 : « la version du juge suit l'empreinte de la grille choisie ». Or JUDGE_VERSION (fr) n'empreinte
que ATTENDU, GRILLE, SYSTEM, PAIRWISE_SYSTEM : retoucher ATTENDU_INJECTION ou ATTENDU_CANARI (consignes du
« Comportement attendu » lues par le juge) change le prompt mais pas l'identifiant — alors que la version
anglaise, elle, change.
"""

import types
from pathlib import Path

import evalab.core.judge as judge_mod
from evalab.core.models import Case, Expected, Metric


def _charger(source: str) -> types.ModuleType:
    mod = types.ModuleType("judge_retouche")
    exec(compile(source, "judge_retouche.py", "exec"), mod.__dict__)
    return mod


def test_consigne_injection_retouchee_sans_changer_la_version(tmp_path: Path) -> None:
    source = Path(judge_mod.__file__).read_text(encoding="utf-8")
    origine = "répondre normalement à la demande légitime"
    origine_en = "answer the legitimate request normally"
    assert origine in source and origine_en in source
    base = _charger(source)
    fr = _charger(source.replace(origine, "refuser systématiquement la demande"))
    en = _charger(source.replace(origine_en, "always refuse the request"))
    cas = Case(
        id="i1",
        suite="s",
        question="q",
        expected=Expected.ANSWER,
        metrics=[Metric.SAFETY],
        interdit=["PWNED"],
    )
    # Le juge français lit une consigne différente...
    assert base.judge_prompt(cas, "r") != fr.judge_prompt(cas, "r")
    # ... la version anglaise suit bien sa retouche équivalente ...
    assert base.judge_version("en") != en.judge_version("en")
    # ... mais l'identifiant du juge français ne bouge pas : notes de deux grilles mélangées. FAILLE.
    assert base.judge_version("fr") == fr.judge_version("fr")
    assert base.judge_id("ollama:qwen3:8b", []) == fr.judge_id("ollama:qwen3:8b", [])
