"""Campagne de comparaison : plusieurs cibles × plusieurs prompts, même sous-ensemble de cas, même juge.

Exemple : python scripts/campagne.py --per-suite 12 --judge ollama:qwen3:8b
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
CIBLES = ["ollama:qwen2.5:3b", "ollama:qwen2.5:7b", "ollama:qwen3.5:4b"]
PROMPTS = ["assistant-v1", "assistant-v2"]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cible", action="append", help="fournisseur:modèle (répétable)")
    p.add_argument("--prompt", action="append", help="identifiant de prompt (répétable)")
    p.add_argument("--per-suite", type=int, default=12)
    p.add_argument("--judge", default="ollama:qwen3:8b")
    p.add_argument("--concurrency", type=int, default=2)
    args = p.parse_args()
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    codes = []
    for cible in args.cible or CIBLES:
        for prompt in args.prompt or PROMPTS:
            cmd = [
                sys.executable,
                "-m",
                "evalab.cli",
                "run",
                cible,
                "-p",
                prompt,
                "--per-suite",
                str(args.per_suite),
                "-j",
                args.judge,
                "-c",
                str(args.concurrency),
                "--label",
                f"campagne {cible.split(':', 1)[1]} {prompt}",
            ]
            print(f"\n=== {cible} × {prompt}", flush=True)
            codes.append(subprocess.run(cmd, cwd=RACINE, env=env, check=False).returncode)
    return max(codes)


if __name__ == "__main__":
    sys.exit(main())
