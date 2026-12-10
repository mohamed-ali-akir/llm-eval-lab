# Image du tableau de bord et de la CLI llm-eval-lab (runtime uniquement, sans outils dev).
# Construction : docker build -t llm-eval-lab .
# Démo offline : docker compose run --rm evalab evalab demo
# Lancement    : docker compose up --build

FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8
WORKDIR /app
COPY requirements-runtime.lock pyproject.toml README.md LICENSE ./
RUN pip install --no-cache-dir -r requirements-runtime.lock
COPY src/ src/
RUN pip install --no-cache-dir --no-deps .
COPY evalab.toml ./
COPY datasets/ datasets/
COPY prompts/ prompts/
COPY baselines/ baselines/
COPY cassettes/ cassettes/
COPY --from=web /web/dist web/dist
RUN useradd --create-home --uid 10001 evalab && mkdir -p data && chown -R evalab:evalab /app
USER evalab
EXPOSE 8777
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8777/api/health', timeout=3)"
# 0.0.0.0 dans le conteneur ; publier le port sur 127.0.0.1 côté hôte ou derrière un proxy TLS.
CMD ["evalab", "serve", "--host", "0.0.0.0", "--port", "8777"]
