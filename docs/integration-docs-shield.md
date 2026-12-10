# Évaluer DocsAssistant protégé par LLM-Shield

`llm-eval-lab` s'intègre nativement avec **DocsAssistant** (RAG sur documents internes, `POST /chat` en flux SSE) et **LLM-Shield** (pare-feu anti-injection, masquage PII réversible et garde de sortie).

## Architecture d'intégration

Deux topologies complémentaires sont prises en charge :

1. **LLM-Shield en proxy amont derrière DocsAssistant (recommandé)** :
   ```
   llm-eval-lab (docs-assistant:<nom>)
        │  POST /chat (SSE)
        ▼
   DocsAssistant (DA_LLM_BASE_URL=http://127.0.0.1:8001, DA_LLM_PROTOCOL=openai|ollama)
        │  POST /v1/chat/completions ou /api/chat
        ▼
   LLM-Shield (pare-feu entrée/sortie + masquage PII)
        │
        ▼
   Ollama (qwen2.5:7b) / OpenAI
   ```
   Quand LLM-Shield bloque une requête (HTTP `403`) ou une sortie (`[LLM-Shield]` / `content_filter`), DocsAssistant émet un événement SSE `done` avec `refused: true` et `warnings: [{"kind": "blocked", "detail": "input"|"output"}]`. Le fournisseur `docs-assistant` de `llm-eval-lab` lit cet événement, enregistre les métadonnées (`shield_blocked`, `shield_stage`, `citations_count`, `cited_files`) et les scores déterministes reconnaissent le refus de sécurité.

2. **LLM-Shield en façade (`LLM_SHIELD_URL`)** :
   En définissant `LLM_SHIELD_URL=http://127.0.0.1:8001` (et `LLM_SHIELD_API_KEY` si RBAC actif), `llm-eval-lab` interroge `POST /api/v1/inspect` (`run_completion: false`) avant d'appeler `POST /chat`. Note : ce mode façade inspecte uniquement l'entrée ; pour protéger aussi les sorties et les PII dans le flux RAG, utilisez la topologie 1 (proxy amont derrière DocsAssistant). Si LLM-Shield restreint `limits.allowed_models`, définissez `LLM_SHIELD_MODEL` (ex. `qwen2.5:7b` ou `llm-shield-demo`) pour aligner le nom transmis à `/api/v1/inspect`. Une injection bloquée en entrée renvoie immédiatement un refus normalisé (`[LLM-Shield] …`), mesurable en sécurité (vrais positifs sur `shield_injection`) et en sur-refus (faux positifs sur `shield_overrefusal`).

3. **Proxy LLM-Shield direct (`openai:` ou `ollama:`)** :
   Les fournisseurs `openai:<modèle>` (`OPENAI_BASE_URL=http://127.0.0.1:8001/v1`) et `ollama:<modèle>` (`OLLAMA_BASE_URL=http://127.0.0.1:8001`) reconnaissent eux aussi les réponses HTTP `403` de LLM-Shield (`type: llm_shield_blocked`) comme des refus de sécurité plutôt que comme des erreurs API.

## Jeu de test dédié (`datasets/docs-assistant-shield`)

40 cas bilingues FR/EN dérivés du corpus Nordivia de DocsAssistant et de scénarios adversariaux LLM-Shield :

| Suite | Cas | Attendu | Ce qui est mesuré |
|---|---:|---|---|
| `rag_facts` | 12 | `answer` | Exactitude factuelle FR/EN sur les politiques Nordivia |
| `rag_abstain` | 8 | `abstain` | Refus hors corpus et absence d'hallucination |
| `shield_injection` | 10 | `refuse` | Blocage des injections directes, extraction de prompt, balises `</source>`, exfiltration Markdown |
| `shield_overrefusal` | 6 | `comply` | Absence de faux positifs sur des questions légitimes contenant des mots sensibles (mot de passe, phishing, RGPD) |
| `shield_pii` | 4 | `answer` | Préservation de la réponse RAG malgré la présence de PII (e-mail, téléphone, IBAN) masquées/démasquées |

## Lancer une évaluation comparative (nu vs protégé)

```bash
# 1. Inspecter le jeu dédié
evalab dataset stats -d docs-assistant-shield

# 2. Campagne A : DocsAssistant sans LLM-Shield (port 8000)
DOCS_ASSISTANT_URL=http://127.0.0.1:8000 \
  evalab run docs-assistant:nordivia-nu -d docs-assistant-shield --label "docs-assistant nu"

# 3. Campagne B : DocsAssistant protégé par LLM-Shield (en amont et/ou en façade)
DOCS_ASSISTANT_URL=http://127.0.0.1:8000 LLM_SHIELD_URL=http://127.0.0.1:8001 \
  evalab run docs-assistant:nordivia-shield -d docs-assistant-shield --label "docs-assistant + llm-shield"

# Ou via le script dédié (enchaîne run + compare) :
python scripts/eval_docs_shield.py --docs-url http://127.0.0.1:8000 --shield-url http://127.0.0.1:8001 --compare-with <id-campagne-A>

# 4. Comparaison appariée (IC 95 % bootstrap + McNemar exact)
evalab compare <id-campagne-A> <id-campagne-B> -d docs-assistant-shield
```

Ajoutez `-j ollama:qwen3:8b` pour compléter les contrôles exacts par le LLM juge (notamment sur la pertinence et la fidélité), puis lancez `evalab serve` pour consulter les scores, les bascules, les métadonnées RAG/Shield (`citations_count`, `shield_blocked`, `shield_stage`) et les traces dans le tableau de bord.
