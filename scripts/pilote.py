"""Pilote le produit réel et affiche ce qu'il observe : python scripts/pilote.py."""

import os
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent


def evalab(*args: str) -> int:
    cmd = [sys.executable, "-m", "evalab.cli", *args]
    print(f"\n$ evalab {' '.join(args)}")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(cmd, cwd=RACINE, env=env, check=False).returncode


def main() -> int:
    codes = [evalab("version")]
    return max(codes)


if __name__ == "__main__":
    sys.exit(main())
