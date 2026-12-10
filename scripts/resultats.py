"""Écrit docs/resultats.md à partir des runs « campagne … » de la base (voir scripts/campagne.py).

Exemple : python scripts/resultats.py
"""

import argparse
from pathlib import Path

from evalab.config import load_config
from evalab.dataset import store as dataset_store
from evalab.resultats import rapport
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parent.parent


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prefixe", default="campagne", help="début du libellé des runs à inclure")
    p.add_argument("--out", type=Path, default=RACINE / "docs" / "resultats.md")
    args = p.parse_args()
    cfg = load_config(RACINE)
    texte = rapport(Store(cfg.db), dataset_store.load(cfg.dataset), args.prefixe)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(texte, encoding="utf-8", newline="\n")
    print(f"écrit : {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
