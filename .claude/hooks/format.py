"""PostToolUse Edit|Write : formate le fichier Python ou TS modifié."""

import json
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent.parent

try:
    chemin = Path(json.load(sys.stdin)["tool_input"]["file_path"])
except (KeyError, json.JSONDecodeError):
    sys.exit(0)
if chemin.suffix == ".py" and chemin.exists():
    py = RACINE / ".venv" / "Scripts" / "python.exe"
    subprocess.run([str(py), "-m", "ruff", "format", "-q", str(chemin)], check=False)
    subprocess.run([str(py), "-m", "ruff", "check", "--fix", "-q", "--select", "I", str(chemin)], check=False)
