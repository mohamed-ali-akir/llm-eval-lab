# Politique de sécurité — llm-eval-lab

## Signaler une vulnérabilité

Si vous découvrez une faille de sécurité (fuite de secret, injection de prompt non encadrée, traversée de chemin, contournement d'authentification), merci de **ne pas ouvrir d'issue publique** avec un exploit fonctionnel. Signalez-la en privé au mainteneur via les GitHub Security Advisories du dépôt.

## Modèle de menaces et protections en place

- **Injection de prompt contre le LLM juge** : la réponse évaluée, les documents de contexte et les commentaires humains sont encadrés par des balises dérivées de l'empreinte SHA-256 de leur contenu (`<<<NATURE-jeton>>>` / `<<<FIN-NATURE-jeton>>>`), dans `judge_prompt` et `pairwise_prompt`. Cette défense réduit fortement le risque mais ne remplace pas la validation humaine sur des cas critiques.
- **Authentification de l'API** :
  - Par défaut, `evalab serve` écoute sur `127.0.0.1` uniquement, protégé contre le DNS rebinding par `TrustedHostMiddleware` (`localhost`, `127.0.0.1`, configurable dans `evalab.toml`).
  - Définir `EVALAB_API_TOKEN` active l'authentification Bearer (comparaison en temps constant `hmac.compare_digest`) sur toutes les écritures (`POST`, `PUT`, `PATCH`, `DELETE`).
  - Définir `EVALAB_API_READ_AUTH=1` (avec `EVALAB_API_TOKEN`) étend cette authentification à toutes les routes `/api/*` en lecture (hors `/api/health`).
- **En-têtes HTTP et limite de corps** : toutes les réponses incluent `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` et une `Content-Security-Policy` stricte (`default-src 'self'`). Les requêtes API dépassant 10 Mio sont rejetées en `413` avant mise en mémoire complète.
- **Gestion des secrets** :
  - Aucune clé API n'est stockée dans le dépôt, les cassettes ou la base SQLite.
  - Les clés `OPENAI_API_KEY`, `GEMINI_API_KEY`, `OLLAMA_API_KEY`, `DOCS_ASSISTANT_API_KEY` et `LLM_SHIELD_API_KEY` sont masquées si un serveur distant les recopie dans un message d'erreur.
  - Le sous-processus `claude -p` filtre les variables de facturation API et les secrets d'autres fournisseurs (`subscription_env`).
  - Les schémas d'URL distantes sont limités à `http://` et `https://`, et les redirections automatiques sont désactivées (`follow_redirects=False`).
- **Conformité et conservation des données (RGPD)** :
  - `evalab purge --run <id> | --before YYYY-MM-DD | --reviews [--vacuum]` permet d'effacer campagnes, réponses, traces et relectures de la base SQLite.
  - Les données d'un client vivent dans un espace de mission hors du dépôt (`evalab mission init <client>`, puis `evalab --mission <client> …`) : création refusée dans un dépôt git, durée de conservation appliquée à chaque commande, `evalab mission purge <client> --yes` pour tout effacer.
  - `scripts/check.py` échoue si un fichier suivi sous `cassettes/`, `datasets/` ou `baselines/` est absent de `donnees-autorisees.txt` ou modifié : une cassette client ne peut pas être committée par mégarde.
- **Chaîne CI** : permissions minimales (`contents: read`), GitHub Actions épinglées par SHA de commit, dépendances Python figées dans `requirements.lock` et npm figées dans `web/package-lock.json`.

## Recommandations pour un déploiement réseau

1. Placez `evalab serve` derrière un reverse proxy HTTPS (TLS + rate limiting).
2. Configurez `EVALAB_API_TOKEN` (aléatoire ≥ 32 octets) et `EVALAB_API_READ_AUTH=1`.
3. Restreignez `[api] allowed_hosts` dans `evalab.toml` au domaine exact de votre instance.
4. Planifiez des sauvegardes (`evalab backup`) et une politique de purge (`evalab purge --before ... --vacuum`).
