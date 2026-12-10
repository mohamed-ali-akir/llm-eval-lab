"""Pilote le produit réel et affiche ce qu'il observe : python scripts/pilote.py [--reel].

Sans option : parcours hors ligne sur une copie du projet (fournisseur mock, rejeu, API en mémoire).
Avec --reel : courte campagne sur Ollama (qwen2.5:7b, Apache 2.0), notée par le juge qwen3:8b local, dans la vraie base.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent


def evalab(cwd: Path, *args: str) -> int:
    print(f"\n$ evalab {' '.join(args)}", flush=True)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-m", "evalab.cli", *args], cwd=cwd, env=env, check=False
    ).returncode


def api(cwd: Path) -> None:
    from fastapi.testclient import TestClient

    from evalab.api.app import create_app
    from evalab.config import load_config

    client = TestClient(create_app(load_config(cwd)), base_url="http://localhost")
    run = client.get("/api/runs/last").json()
    print(
        f"\nGET /api/runs/last -> {run['label']} : "
        + ", ".join(f"{m['metric']} {m['mean']:.0%}" for m in run["metriques"])
    )
    traces = client.get("/api/runs/last/traces").json()
    print(f"GET /api/runs/last/traces -> {[(t['kind'], t['appels'], t['erreurs']) for t in traces]}")
    file = client.get("/api/runs/last/review-queue").json()
    print(f"GET /api/runs/last/review-queue -> {len(file)} réponses à relire")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reel", action="store_true", help="appeler les vrais modèles locaux")
    args = p.parse_args()
    if args.reel:
        codes = [
            evalab(
                RACINE,
                "run",
                "ollama:qwen2.5:7b",
                "-p",
                "assistant-v2",
                "--per-suite",
                "1",
                "-j",
                "ollama:qwen3:8b",
                "--label",
                "pilote réel",
            ),
            evalab(RACINE, "calibrate", "last", "-j", "ollama:qwen3:8b", "--perturb", "2"),
        ]
        api(RACINE)
        return max(codes)
    # La base SQLite reste ouverte par l'API en mémoire : sous Windows, le fichier ne peut pas être effacé.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        copie = Path(tmp)
        for dossier in ("datasets", "prompts", "cassettes", "baselines"):
            if (RACINE / dossier).exists():
                shutil.copytree(RACINE / dossier, copie / dossier)
        shutil.copy(RACINE / "evalab.toml", copie / "evalab.toml")
        codes = [
            evalab(copie, "dataset", "stats"),
            evalab(
                copie,
                "run",
                "mock:ignorant",
                "--per-suite",
                "2",
                "--cache",
                "record",
                "--label",
                "pilote hors ligne",
            ),
            evalab(
                copie,
                "run",
                "mock:ignorant",
                "--per-suite",
                "2",
                "--cache",
                "replay",
                "--label",
                "pilote rejeu",
            ),
        ]
        api(copie)
    return max(codes)


if __name__ == "__main__":
    sys.exit(main())
