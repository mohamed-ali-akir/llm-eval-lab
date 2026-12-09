# llm-eval-lab

Plan et état : SPEC.md (jalons), APPRENDRE.md (notes d'apprentissage par jalon).

## Commandes
- Installer : `python -m venv .venv` puis `.venv/Scripts/python -m pip install -e ".[dev]"` et `npm ci` dans `web/`
- Vérifier (doit renvoyer 0) : `.venv/Scripts/python scripts/check.py`
- Piloter le produit réel : `.venv/Scripts/python scripts/pilote.py`
- CLI : `.venv/Scripts/evalab --help`
- Sous Windows, préfixer les commandes Python qui affichent des accents par `PYTHONIOENCODING=utf-8`.

## Architecture imposée (vérifiée par import-linter)
- `evalab.core` : domaine pur (cas, notation, stats). Aucune entrée-sortie.
- `evalab.providers` : appels aux modèles. `evalab.store` : SQLite. `evalab.api` : FastAPI.

## Pièges
- Claude s'appelle par `claude -p` (abonnement), jamais avec une clé API ; retirer `ANTHROPIC_API_KEY`
  de l'environnement du sous-processus.
- La CI n'a aucune clé : tout ce qu'elle lance passe par le fournisseur `replay` (dossier `cassettes/`).
