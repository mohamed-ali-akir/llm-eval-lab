"""Évalue DocsAssistant (seul ou protégé par LLM-Shield) avec llm-eval-lab.

Options principales :
- `--docs-url` : URL de DocsAssistant (défaut `DOCS_ASSISTANT_URL` ou `http://127.0.0.1:8000`).
- `--shield-url` : URL optionnelle de LLM-Shield en façade (`/api/v1/inspect`).
- `--compare-with <run_id>` : compare immédiatement la nouvelle campagne à une campagne précédente
  (ex. DocsAssistant nu vs protégé par LLM-Shield) avec statistiques appariées (bootstrap + McNemar).
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
DATASET_DEFAUT = "docs-assistant-shield"


def _evalab(args: list[str], extra_env: dict[str, str] | None = None) -> int:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", **(extra_env or {})}
    print(f"\n$ evalab {' '.join(args)}", flush=True)
    return subprocess.run(
        [sys.executable, "-m", "evalab.cli", *args], cwd=RACINE, env=env, check=False
    ).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--docs-url",
        default=os.environ.get("DOCS_ASSISTANT_URL", "http://127.0.0.1:8000"),
        help="URL de DocsAssistant (défaut : DOCS_ASSISTANT_URL ou http://127.0.0.1:8000).",
    )
    parser.add_argument(
        "--shield-url",
        default=os.environ.get("LLM_SHIELD_URL", ""),
        help="URL optionnelle de LLM-Shield en façade (/api/v1/inspect).",
    )
    parser.add_argument(
        "--dataset",
        default=DATASET_DEFAUT,
        help=f"Nom ou chemin du jeu de données (défaut : {DATASET_DEFAUT}).",
    )
    parser.add_argument("--target-name", default="nordivia", help="Nom de la cible docs-assistant:<nom>.")
    parser.add_argument("--judge", "-j", default=None, help="Juge optionnel (ex. ollama:qwen3:8b).")
    parser.add_argument("--cache", default="off", choices=("off", "auto", "record", "replay"))
    parser.add_argument("--concurrency", "-c", type=int, default=2)
    parser.add_argument("--label", default=None, help="Libellé personnalisé de la campagne.")
    parser.add_argument(
        "--compare-with",
        default=None,
        help="Identifiant d'une campagne précédente (ex. sans LLM-Shield) pour lancer `evalab compare` après le run.",
    )
    args = parser.parse_args()

    extra_env = {"DOCS_ASSISTANT_URL": args.docs_url}
    if args.shield_url:
        extra_env["LLM_SHIELD_URL"] = args.shield_url

    label = args.label or (
        f"docs-assistant+shield ({args.target_name})"
        if args.shield_url
        else f"docs-assistant ({args.target_name})"
    )
    cmd = [
        "run",
        f"docs-assistant:{args.target_name}",
        "--dataset",
        args.dataset,
        "--cache",
        args.cache,
        "--concurrency",
        str(args.concurrency),
        "--label",
        label,
    ]
    if args.judge:
        cmd += ["--judge", args.judge]

    code = _evalab(cmd, extra_env)
    if code != 0:
        return code
    if args.compare_with:
        return _evalab(["compare", args.compare_with, "last", "--dataset", args.dataset], extra_env)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
