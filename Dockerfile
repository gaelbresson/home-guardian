# Node.js officiel (LTS) : le paquet « nodejs » de Debian embarque des modules (undici, postcss…)
# aux vulnérabilités critiques que Debian ne corrige pas
FROM node:24-bookworm-slim AS node

FROM python:3.13-slim

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm

# tzdata : horodatage local dans les journaux et les règles horaires
# Claude Code : l'assistant passe par l'abonnement Claude (claude -p), sans clé d'API.
# npm ne sert qu'à l'installer : il est retiré ensuite (et ses vulnérabilités avec lui).
RUN apt-get update \
 && apt-get upgrade -y \
 && apt-get install -y --no-install-recommends tzdata ca-certificates \
 && node /usr/local/lib/node_modules/npm/bin/npm-cli.js install -g --no-audit --no-fund @anthropic-ai/claude-code \
 && node /usr/local/lib/node_modules/npm/bin/npm-cli.js cache clean --force \
 && rm -rf /usr/local/lib/node_modules/npm /root/.npm \
 && claude --version \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HG_DATA=/data \
    CLAUDE_CONFIG_DIR=/data/claude DISABLE_AUTOUPDATER=1
WORKDIR /srv
COPY requirements.txt .
# pip ne sert qu'à l'installation. Il embarque ses propres copies de setuptools, msgpack
# et urllib3, plus anciennes que celles de l'application et signalées comme vulnérables :
# il est retiré de l'image finale.
RUN pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y pip

COPY app ./app

# Utilisateur non root, propriétaire de /data
RUN useradd -u 1000 -m guardian && mkdir -p /data && chown guardian:guardian /data
USER guardian

EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"

# --proxy-headers : l'adresse réelle du visiteur vient du frontal (X-Forwarded-For),
# seul à pouvoir joindre le conteneur (aucun port publié).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
